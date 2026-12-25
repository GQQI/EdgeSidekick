"""Run a plugin tool in a child process."""
from __future__ import annotations

import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from ..services.secret_store import decrypt_secret, encrypt_secret
from ..services.tenant_context import get_user_id, tenant_dir
from .manifest import MANIFEST_FILE, Manifest, ManifestError, load_manifest
from .validation import validate_package

from .store_layout import (
    RUNNER,
    _ENV_PASSTHROUGH,
    InstalledPlugin,
    state_dir_for,
    get_installed,
)
from .store_credentials import (
    credentials_for,
    credential_status,
)

def _child_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _ENV_PASSTHROUGH}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_subprocess(request: dict[str, Any], timeout: float) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [sys.executable, str(RUNNER)],
            input=json.dumps(request, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout + 5,
            cwd=str(request.get("dir") or "."),
            env=_child_env(),
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"插件调用超时（{int(timeout)} 秒）"}
    except OSError as exc:
        return {"ok": False, "error": f"无法启动插件进程：{exc}"}
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            break
        if isinstance(data, dict) and "ok" in data:
            return data
        break
    tail = (proc.stderr or "").strip().splitlines()[-3:]
    return {"ok": False, "error": "插件进程异常退出" + (f"：{' | '.join(tail)}" if tail else "")}


# Replaced in tests to run plugin code in-process with a mock HTTP transport.
executor: Callable[[dict[str, Any], float], dict[str, Any]] = run_subprocess


def _public_executor():
    """Use the facade binding so tests can patch ``store.executor``."""
    from metateam.plugins import store as facade

    return facade.executor


def run_subprocess_stream(
    request: dict[str, Any],
    timeout: float,
    on_event: Optional[Callable[[dict[str, Any]], None]] = None,
    on_start: Optional[Callable[[Callable[[dict[str, Any]], None]], Any]] = None,
) -> dict[str, Any]:
    """Like run_subprocess, but forwards ``ctx.emit`` lines while the tool runs."""
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            [sys.executable, str(RUNNER)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            cwd=str(request.get("dir") or "."),
            env=_child_env(),
            **kwargs,
        )
    except OSError as exc:
        return {"ok": False, "error": f"无法启动插件进程：{exc}"}

    err_tail: list[str] = []

    def drain_err() -> None:
        try:
            for line in proc.stderr or []:
                err_tail.append(line.rstrip())
                if len(err_tail) > 20:
                    del err_tail[:-20]
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=drain_err, daemon=True).start()
    out: queue.Queue[Optional[str]] = queue.Queue()

    def read_out() -> None:
        try:
            for line in proc.stdout or []:
                out.put(line)
        finally:
            out.put(None)

    threading.Thread(target=read_out, daemon=True).start()
    finish: Any = None
    try:
        if proc.stdin is not None:
            proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            if on_start is not None:

                def _write(payload: dict[str, Any]) -> None:
                    if proc.stdin is not None and not proc.stdin.closed:
                        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                        proc.stdin.flush()

                finish = on_start(_write)
    except Exception:  # noqa: BLE001
        pass

    deadline = time.time() + timeout + 5
    final: Optional[dict[str, Any]] = None
    try:
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                proc.kill()
                return {"ok": False, "error": f"插件调用超时（{int(timeout)} 秒）"}
            try:
                line = out.get(timeout=remaining)
            except queue.Empty:
                proc.kill()
                return {"ok": False, "error": f"插件调用超时（{int(timeout)} 秒）"}
            if line is None:
                break
            text = line.strip()
            if not text:
                continue
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            if "event" in data:
                if on_event is not None:
                    event = data.get("event")
                    if isinstance(event, dict):
                        try:
                            on_event(event)
                        except Exception:  # noqa: BLE001
                            pass
                continue
            if "ok" in data:
                final = data
                break
    finally:
        if callable(finish):
            try:
                finish()
            except Exception:  # noqa: BLE001
                pass
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
    if final is not None:
        return final
    tail = [x for x in err_tail[-3:] if x]
    return {"ok": False, "error": "插件进程异常退出" + (f"：{' | '.join(tail)}" if tail else "")}


# Replacement point for tests that drive streaming tools in-process.
stream_executor: Callable[..., dict[str, Any]] = run_subprocess_stream



def _request(plugin: InstalledPlugin, **extra: Any) -> dict[str, Any]:
    return {
        "dir": str(plugin.path),
        "entry": plugin.manifest.entry,
        "id": plugin.id,
        "credentials": credentials_for(plugin),
        "timeout": plugin.manifest.timeout,
        "data_dir": str(state_dir_for(plugin)),
        **extra,
    }


def invoke_tool(
    plugin_id: str,
    tool: str,
    params: dict[str, Any],
    *,
    user_id: Optional[str] = None,
    on_event: Optional[Callable[[dict[str, Any]], None]] = None,
    on_start: Optional[Callable[[Callable[[dict[str, Any]], None]], Any]] = None,
) -> dict[str, Any]:
    plugin = get_installed(plugin_id, user_id)
    spec = next((t for t in plugin.manifest.tools if t.name == tool), None)
    if spec is None:
        return {"ok": False, "error": f"插件「{plugin.manifest.name}」没有工具 {tool}"}
    status = credential_status(plugin)
    if not status["configured"]:
        labels = [plugin.manifest.credential(n).label for n in status["missing"]]  # type: ignore[union-attr]
        return {"ok": False, "error": f"插件「{plugin.manifest.name}」缺少凭据：{'、'.join(labels)}。请在「设置 → 插件」里配置。"}
    request = _request(
        plugin,
        action="invoke",
        tool=tool,
        params=params or {},
        stream=bool(spec.stream),
    )
    if spec.stream:
        return stream_executor(request, plugin.manifest.timeout, on_event, on_start)
    return _public_executor()(request, plugin.manifest.timeout)


def verify_credentials(plugin_id: str, *, user_id: Optional[str] = None) -> dict[str, Any]:
    plugin = get_installed(plugin_id, user_id)
    status = credential_status(plugin)
    if not status["configured"]:
        return {"ok": False, "error": "还有必填凭据没有填写"}
    return _public_executor()(_request(plugin, action="validate"), plugin.manifest.timeout)


def current_user() -> str:
    return get_user_id()

"""Per-workspace LSP server lifecycle.

One server process per (workspace, language, project root). Failures are
remembered briefly so a missing/broken server cannot slow every tool call.
"""

from __future__ import annotations

import atexit
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .client import LspClient, LspUnavailable
from .servers import ServerSpec, kind_for_suffix, lsp_enabled, resolve

_FAILURE_TTL = 60.0


@dataclass
class _Entry:
    key: tuple[str, ...]
    client: LspClient


class LspManager:
    def __init__(self) -> None:
        self._clients: dict[tuple[str, ...], _Entry] = {}
        self._failures: dict[tuple[str, ...], tuple[float, str]] = {}
        self._locks: dict[tuple[str, ...], threading.Lock] = {}
        self._guard = threading.Lock()
        self._cleaner: Optional[threading.Thread] = None

    def client_for(
        self, workspace: Path, path: Path
    ) -> tuple[Optional[LspClient], str]:
        if not lsp_enabled():
            return None, "LSP disabled by SIDEKICK_LSP"
        kind = kind_for_suffix(path.suffix)
        if kind is None:
            return None, f"no language server for {path.suffix or 'files'}"

        spec, reason = resolve(kind, workspace, path)
        if spec is None:
            return None, reason

        key = self._key(workspace, spec)
        now = time.time()
        with self._guard:
            entry = self._clients.get(key)
            if entry is not None and entry.client.healthy():
                entry.client.last_used = now
                return entry.client, ""
            if entry is not None:
                self._clients.pop(key, None)
            failed = self._failures.get(key)
            if failed and (now - failed[0]) <= _FAILURE_TTL:
                return None, failed[1]
            lock = self._locks.setdefault(key, threading.Lock())

        with lock:
            with self._guard:
                entry = self._clients.get(key)
                if entry is not None and entry.client.healthy():
                    entry.client.last_used = time.time()
                    return entry.client, ""
            try:
                client = LspClient(spec)
            except LspUnavailable as exc:
                with self._guard:
                    self._failures[key] = (time.time(), str(exc))
                return None, str(exc)
            except Exception as exc:  # noqa: BLE001
                with self._guard:
                    self._failures[key] = (time.time(), f"LSP start failed: {exc}")
                return None, f"LSP start failed: {exc}"
            with self._guard:
                self._clients[key] = _Entry(key=key, client=client)
                self._failures.pop(key, None)
                self._ensure_cleaner()
            return client, ""

    def existing_client(
        self, workspace: Path, path: Path
    ) -> Optional[LspClient]:
        """Return an already-running server; never starts one.

        Used for cheap post-write diagnostics feedback where a cold server
        start would stall the edit.
        """
        if not lsp_enabled():
            return None
        kind = kind_for_suffix(path.suffix)
        if kind is None:
            return None
        spec, _reason = resolve(kind, workspace, path)
        if spec is None:
            return None
        key = self._key(workspace, spec)
        now = time.time()
        with self._guard:
            entry = self._clients.get(key)
            if entry is not None and entry.client.healthy():
                entry.client.last_used = now
                return entry.client
        return None

    def _key(self, workspace: Path, spec: ServerSpec) -> tuple[str, ...]:
        return (
            os.path.normcase(str(workspace.resolve())),
            spec.kind,
            os.path.normcase(str(spec.root.resolve())),
            *spec.command,
        )

    def close_workspace(self, workspace: Path) -> None:
        prefix = os.path.normcase(str(workspace.resolve()))
        with self._guard:
            keys = [key for key in self._clients if key[0] == prefix]
            entries = [self._clients.pop(key) for key in keys]
            fail_keys = [key for key in self._failures if key[0] == prefix]
            for key in fail_keys:
                self._failures.pop(key, None)
        for entry in entries:
            try:
                entry.client.close()
            except Exception:
                pass

    def shutdown_all(self) -> None:
        with self._guard:
            entries = list(self._clients.values())
            self._clients.clear()
            self._failures.clear()
        for entry in entries:
            try:
                entry.client.close()
            except Exception:
                pass

    def status(self) -> list[dict[str, object]]:
        with self._guard:
            return [
                {
                    "key": list(entry.key),
                    "label": entry.client.server_label(),
                    "healthy": entry.client.healthy(),
                    "last_used": entry.client.last_used,
                }
                for entry in self._clients.values()
            ]

    def _ensure_cleaner(self) -> None:
        if self._cleaner is not None and self._cleaner.is_alive():
            return
        self._cleaner = threading.Thread(
            target=self._cleanup_loop, name="lsp-cleaner", daemon=True
        )
        self._cleaner.start()

    def _cleanup_loop(self) -> None:
        try:
            idle_sec = max(
                60.0, float(os.environ.get("SIDEKICK_LSP_IDLE_SEC", "1800"))
            )
        except ValueError:
            idle_sec = 1800.0
        while True:
            time.sleep(60.0)
            now = time.time()
            with self._guard:
                expired = [
                    key
                    for key, entry in self._clients.items()
                    if now - entry.client.last_used > idle_sec
                ]
                entries = [self._clients.pop(key) for key in expired]
            for entry in entries:
                try:
                    entry.client.close()
                except Exception:
                    pass


MANAGER = LspManager()
atexit.register(MANAGER.shutdown_all)


def client_for(
    workspace: Path, path: Path
) -> tuple[Optional[LspClient], str]:
    return MANAGER.client_for(workspace, path)


def running_client(workspace: Path, path: Path) -> Optional[LspClient]:
    return MANAGER.existing_client(workspace, path)


def shutdown_all() -> None:
    MANAGER.shutdown_all()


def close_workspace(workspace: Path) -> None:
    MANAGER.close_workspace(workspace)


def status() -> list[dict[str, object]]:
    return MANAGER.status()

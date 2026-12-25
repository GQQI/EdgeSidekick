"""A synchronous LSP client: process lifecycle, JSON-RPC, documents, diagnostics.

Tool handlers run on worker threads, so this client uses blocking pipes plus a
reader thread rather than asyncio. Every public method is thread-safe.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .protocol import (
    LspProtocolError,
    MessageReader,
    encode_message,
    path_to_uri,
    uri_to_path,
)
from .servers import ServerSpec, language_id


class LspUnavailable(RuntimeError):
    pass


class LspTimeout(RuntimeError):
    pass


class LspClosed(RuntimeError):
    pass


class LspResponseError(RuntimeError):
    def __init__(self, code: Any, message: str) -> None:
        super().__init__(f"LSP error {code}: {message}")
        self.code = code
        self.message = message


@dataclass
class _Pending:
    event: threading.Event
    result: Any = None
    error: Any = None


def _env_float(name: str, default: float) -> float:
    try:
        return max(1.0, float(os.environ.get(name, "") or default))
    except ValueError:
        return default


class LspClient:
    def __init__(self, spec: ServerSpec) -> None:
        self.spec = spec
        self.capabilities: dict[str, Any] = {}
        self.last_used = time.time()
        self._proc: Optional[subprocess.Popen] = None
        self._reader: Optional[threading.Thread] = None
        self._stderr_reader: Optional[threading.Thread] = None
        self._stderr_tail: deque[str] = deque(maxlen=30)
        self._pending: dict[int, _Pending] = {}
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._next_id = 0
        self._closed = False
        self._closing = False
        self._dead_reason = ""
        self._doc_versions: dict[str, int] = {}
        self._doc_texts: dict[str, str] = {}
        self._diagnostics: dict[str, list[dict[str, Any]]] = {}
        self._diag_events: dict[str, threading.Event] = {}
        self._diag_seq: dict[str, int] = {}
        self._start()

    # -- lifecycle ---------------------------------------------------------

    def _start(self) -> None:
        argv = list(self.spec.command)
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if argv and argv[0].lower().endswith((".cmd", ".bat")):
                argv = ["cmd.exe", "/d", "/s", "/c", *argv]
        try:
            self._proc = subprocess.Popen(
                argv,
                cwd=str(self.spec.root),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise LspUnavailable(
                f"cannot start {self.spec.label}: {exc}"
            ) from exc

        self._reader = threading.Thread(
            target=self._read_loop, name="lsp-reader", daemon=True
        )
        self._reader.start()
        self._stderr_reader = threading.Thread(
            target=self._stderr_loop, name="lsp-stderr", daemon=True
        )
        self._stderr_reader.start()
        try:
            self._initialize()
        except Exception:
            self.close()
            raise

    def _initialize(self) -> None:
        root_uri = path_to_uri(self.spec.root)
        params = {
            "processId": os.getpid(),
            "clientInfo": {"name": "Sidekick", "version": "0.3.1"},
            "rootPath": str(self.spec.root),
            "rootUri": root_uri,
            "workspaceFolders": [
                {"uri": root_uri, "name": self.spec.root.name or "workspace"}
            ],
            "trace": "off",
            "capabilities": {
                "workspace": {
                    "workspaceFolders": True,
                    "configuration": True,
                    "applyEdit": True,
                    "didChangeConfiguration": {"dynamicRegistration": False},
                },
                "textDocument": {
                    "synchronization": {
                        "dynamicRegistration": False,
                        "didSave": True,
                    },
                    "references": {"dynamicRegistration": False},
                    "rename": {
                        "dynamicRegistration": False,
                        "prepareSupport": False,
                    },
                    "definition": {"dynamicRegistration": False},
                    "hover": {
                        "dynamicRegistration": False,
                        "contentFormat": ["markdown", "plaintext"],
                    },
                    "documentSymbol": {
                        "dynamicRegistration": False,
                        "hierarchicalDocumentSymbolSupport": True,
                    },
                    "publishDiagnostics": {
                        "relatedInformation": True,
                        "versionSupport": True,
                    },
                },
                "window": {"workDoneProgress": False},
            },
        }
        timeout = _env_float("SIDEKICK_LSP_INIT_TIMEOUT", 30.0)
        try:
            result = self.request("initialize", params, timeout=timeout)
        except LspTimeout as exc:
            raise LspUnavailable(
                f"{self.spec.label} did not finish initialize in {timeout:.0f}s"
            ) from exc
        except (LspClosed, LspResponseError) as exc:
            raise LspUnavailable(
                f"{self.spec.label} initialize failed: {exc}{self._stderr_hint()}"
            ) from exc
        self.capabilities = dict((result or {}).get("capabilities") or {})
        self.notify("initialized", {})
        try:
            self.notify(
                "workspace/didChangeConfiguration", {"settings": {}}
            )
        except Exception:
            pass

    def close(self) -> None:
        if self._closed or self._closing:
            return
        self._closing = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                self.request("shutdown", None, timeout=2.0)
            except Exception:
                pass
            try:
                self.notify("exit", None)
            except Exception:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._closed = True
        self._fail_pending("language server closed")
        for stream in (
            proc.stdin if proc else None,
            proc.stdout if proc else None,
            proc.stderr if proc else None,
        ):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass

    def healthy(self) -> bool:
        return (
            not self._closed
            and self._proc is not None
            and self._proc.poll() is None
        )

    def failure_reason(self) -> str:
        return self._dead_reason or self._stderr_hint().strip()

    # -- transport ---------------------------------------------------------

    def _write(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise LspClosed("language server is not running")
        data = encode_message(payload)
        with self._write_lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise LspClosed(f"language server pipe closed: {exc}") from exc

    def request(
        self, method: str, params: Any = None, *, timeout: float = 15.0
    ) -> Any:
        with self._pending_lock:
            self._next_id += 1
            request_id = self._next_id
            pending = _Pending(threading.Event())
            self._pending[request_id] = pending
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        try:
            self._write(message)
        except Exception:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise
        if not pending.event.wait(timeout):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            try:
                self.notify("$/cancelRequest", {"id": request_id})
            except Exception:
                pass
            raise LspTimeout(f"{method} timed out after {timeout:.0f}s")
        if pending.error is not None:
            error = pending.error
            raise LspResponseError(
                error.get("code"), str(error.get("message") or "unknown LSP error")
            )
        return pending.result

    def notify(self, method: str, params: Any = None) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._write(message)

    def _read_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        reader = MessageReader(self._proc.stdout)
        try:
            while not self._closed:
                message = reader.read()
                if message is None:
                    break
                self._dispatch(message)
        except (LspProtocolError, OSError, ValueError):
            pass
        finally:
            if not self._closed:
                proc = self._proc
                code = proc.poll() if proc is not None else None
                self._dead_reason = (
                    f"language server exited (code={code}){self._stderr_hint()}"
                )
                self._fail_pending(self._dead_reason)

    def _stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for raw in iter(proc.stderr.readline, b""):
                try:
                    line = raw.decode("utf-8").strip()
                except UnicodeDecodeError:
                    line = raw.decode("mbcs", "replace").strip()
                if line:
                    self._stderr_tail.append(line)
        except OSError:
            pass

    def _stderr_hint(self) -> str:
        if not self._stderr_tail:
            return ""
        tail = " | ".join(list(self._stderr_tail)[-4:])
        return f" [stderr: {tail[:400]}]"

    def _fail_pending(self, reason: str) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        error = {"code": -32000, "message": reason}
        for item in pending:
            item.error = error
            item.event.set()

    def _dispatch(self, message: dict[str, Any]) -> None:
        if "id" in message and ("result" in message or "error" in message):
            with self._pending_lock:
                pending = self._pending.pop(message["id"], None)
            if pending is None:
                return
            pending.result = message.get("result")
            pending.error = message.get("error")
            pending.event.set()
            return

        method = message.get("method")
        if not method:
            return
        if "id" in message:
            self._handle_server_request(message["id"], str(method), message.get("params"))
            return
        if method == "textDocument/publishDiagnostics":
            params = message.get("params") or {}
            uri = str(params.get("uri") or "")
            if uri:
                key = self._diag_key(uri)
                self._diagnostics[key] = list(params.get("diagnostics") or [])
                self._diag_seq[key] = self._diag_seq.get(key, 0) + 1
                self._diag_events.setdefault(key, threading.Event()).set()

    def _diag_key(self, uri: str) -> str:
        # Servers normalize URIs differently (typescript-language-server sends
        # file:///c%3A/... while Path.as_uri() gives file:///C:/...). Key by the
        # decoded path, not by string spelling.
        path = uri_to_path(uri)
        if path is None:
            return uri
        return os.path.normcase(str(path))

    def _handle_server_request(
        self, request_id: Any, method: str, params: Any
    ) -> None:
        try:
            if method == "workspace/configuration":
                items = (params or {}).get("items") or []
                result: Any = [None for _ in items]
            elif method == "workspace/workspaceFolders":
                result = [
                    {
                        "uri": path_to_uri(self.spec.root),
                        "name": self.spec.root.name or "workspace",
                    }
                ]
            elif method == "workspace/applyEdit":
                result = {
                    "applied": False,
                    "failureReason": "Sidekick applies edits through its approval flow",
                }
            elif method in (
                "client/registerCapability",
                "client/unregisterCapability",
                "window/workDoneProgress/create",
                "window/showMessageRequest",
            ):
                result = None
            else:
                result = None
            self._write(
                {"jsonrpc": "2.0", "id": request_id, "result": result}
            )
        except Exception as exc:  # noqa: BLE001
            try:
                self._write(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32603, "message": str(exc)},
                    }
                )
            except Exception:
                pass

    # -- documents ---------------------------------------------------------

    def _uri(self, path: Path) -> str:
        return path_to_uri(path)

    def sync_document(self, path: Path, *, force: bool = False) -> tuple[str, bool]:
        self.last_used = time.time()
        path = path.resolve()
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            raise LspUnavailable(f"cannot read {path}: {exc}") from exc
        return self._sync_text(path, text, force=force)

    def _sync_text(self, path: Path, text: str, *, force: bool = False) -> tuple[str, bool]:
        """Sync an in-memory buffer (unsaved editor text) into the server."""
        self.last_used = time.time()
        path = path.resolve()
        uri = self._uri(path)
        suffix = path.suffix.lower()
        old = self._doc_texts.get(uri)
        version = self._doc_versions.get(uri)
        if version is None:
            self._doc_versions[uri] = 1
            self._doc_texts[uri] = text
            self.notify(
                "textDocument/didOpen",
                {
                    "textDocument": {
                        "uri": uri,
                        "languageId": language_id(suffix),
                        "version": 1,
                        "text": text,
                    }
                },
            )
            return uri, True
        if old == text and not force:
            return uri, False
        version += 1
        self._doc_versions[uri] = version
        self._doc_texts[uri] = text
        self.notify(
            "textDocument/didChange",
            {
                "textDocument": {"uri": uri, "version": version},
                "contentChanges": [{"text": text}],
            },
        )
        return uri, True

    def _sync_for(
        self, path: Path, text: Optional[str], *, force: bool = False
    ) -> tuple[str, bool]:
        if text is None:
            return self.sync_document(path, force=force)
        return self._sync_text(path, text, force=force)

    def completion(
        self,
        path: Path,
        line0: int,
        character: int,
        *,
        text: Optional[str] = None,
        timeout: float = 5.0,
    ) -> Any:
        uri, _ = self._sync_for(path, text)
        return self.request(
            "textDocument/completion",
            {
                "textDocument": {"uri": uri},
                "position": {"line": int(line0), "character": int(character)},
                "context": {"triggerKind": 1},
            },
            timeout=timeout,
        )

    def hover(
        self,
        path: Path,
        line0: int,
        character: int,
        *,
        text: Optional[str] = None,
        timeout: float = 4.0,
    ) -> Any:
        uri, _ = self._sync_for(path, text)
        return self.request(
            "textDocument/hover",
            {
                "textDocument": {"uri": uri},
                "position": {"line": int(line0), "character": int(character)},
            },
            timeout=timeout,
        )

    def definition(
        self,
        path: Path,
        line0: int,
        character: int,
        *,
        text: Optional[str] = None,
        timeout: float = 5.0,
    ) -> Any:
        uri, _ = self._sync_for(path, text)
        return self.request(
            "textDocument/definition",
            {
                "textDocument": {"uri": uri},
                "position": {"line": int(line0), "character": int(character)},
            },
            timeout=timeout,
        )

    def document_symbols(
        self,
        path: Path,
        *,
        text: Optional[str] = None,
        timeout: float = 5.0,
    ) -> Any:
        uri, _ = self._sync_for(path, text)
        return self.request(
            "textDocument/documentSymbol",
            {"textDocument": {"uri": uri}},
            timeout=timeout,
        )

    def code_actions(
        self,
        path: Path,
        line0: int,
        character: int,
        end_line0: int,
        end_character: int,
        *,
        diagnostics: Optional[list[dict[str, Any]]] = None,
        text: Optional[str] = None,
        only: Optional[list[str]] = None,
        timeout: float = 5.0,
    ) -> Any:
        uri, _ = self._sync_for(path, text)
        context: dict[str, Any] = {
            "diagnostics": list(diagnostics or []),
            "triggerKind": 1,
        }
        if only:
            context["only"] = list(only)
        return self.request(
            "textDocument/codeAction",
            {
                "textDocument": {"uri": uri},
                "range": {
                    "start": {"line": int(line0), "character": int(character)},
                    "end": {
                        "line": int(end_line0),
                        "character": int(end_character),
                    },
                },
                "context": context,
            },
            timeout=timeout,
        )

    def formatting(
        self,
        path: Path,
        *,
        text: Optional[str] = None,
        tab_size: int = 2,
        insert_spaces: bool = True,
        timeout: float = 5.0,
    ) -> Any:
        uri, _ = self._sync_for(path, text)
        return self.request(
            "textDocument/formatting",
            {
                "textDocument": {"uri": uri},
                "options": {
                    "tabSize": max(1, min(int(tab_size), 16)),
                    "insertSpaces": bool(insert_spaces),
                },
            },
            timeout=timeout,
        )

    def resolve_code_action(
        self, action: dict[str, Any], *, timeout: float = 5.0
    ) -> Any:
        return self.request("codeAction/resolve", action, timeout=timeout)

    # -- features ----------------------------------------------------------

    def references(
        self, path: Path, line0: int, character: int, *, timeout: float = 15.0
    ) -> list[dict[str, Any]]:
        uri, _ = self.sync_document(path)
        result = self.request(
            "textDocument/references",
            {
                "textDocument": {"uri": uri},
                "position": {"line": int(line0), "character": int(character)},
                "context": {"includeDeclaration": True},
            },
            timeout=timeout,
        )
        return [item for item in (result or []) if isinstance(item, dict)]

    def rename(
        self,
        path: Path,
        line0: int,
        character: int,
        new_name: str,
        *,
        timeout: float = 15.0,
    ) -> Optional[dict[str, Any]]:
        uri, _ = self.sync_document(path)
        result = self.request(
            "textDocument/rename",
            {
                "textDocument": {"uri": uri},
                "position": {"line": int(line0), "character": int(character)},
                "newName": new_name,
            },
            timeout=timeout,
        )
        return result if isinstance(result, dict) else None

    def diagnostics(
        self, path: Path, *, text: Optional[str] = None, timeout: float = 5.0
    ) -> tuple[list[dict[str, Any]], str]:
        """Return (diagnostics, source) where source is push/pull/cache."""
        path = path.resolve()
        uri = self._uri(path)
        key = self._diag_key(uri)
        cached = self._diagnostics.get(key)
        event = self._diag_events.setdefault(key, threading.Event())
        event.clear()
        # An empty cached list is often the server's first "still analyzing"
        # publish. Force a didChange so the next answer reflects the settled
        # analysis instead of returning that transient empty result.
        _, changed = self._sync_for(path, text, force=cached is None or not cached)
        if not changed and cached is not None:
            return cached, "cache"
        if event.wait(timeout):
            items = self._diagnostics.get(key, [])
            if not items:
                # Pyright and tsserver often publish an empty list when
                # analysis starts, then the real diagnostics a moment later.
                # Allow one short settle window before reporting "clean".
                seq = self._diag_seq.get(key, 0)
                event.clear()
                event.wait(min(1.0, timeout))
                if self._diag_seq.get(key, 0) > seq:
                    items = self._diagnostics.get(key, items)
            return items, "push"

        provider = self.capabilities.get("diagnosticProvider")
        if provider:
            try:
                result = self.request(
                    "textDocument/diagnostic",
                    {"textDocument": {"uri": uri}},
                    timeout=max(2.0, timeout),
                )
            except Exception:
                result = None
            if isinstance(result, dict):
                items = result.get("items")
                if isinstance(items, list):
                    self._diagnostics[key] = items
                    return items, "pull"
        return self._diagnostics.get(key, []), "cache" if cached is not None else "none"

    def server_label(self) -> str:
        return self.spec.label

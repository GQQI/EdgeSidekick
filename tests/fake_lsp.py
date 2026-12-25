"""A tiny LSP server used by tests.

Speaks Content-Length framed JSON-RPC over stdio. It is deliberately lexical:
references/rename match the identifier at the requested position across the
workspace. That is enough to test the client plumbing without a real compiler.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

SKIP = {".git", ".venv", "node_modules", "__pycache__", ".sidekick"}
TOKEN = re.compile(r"[A-Za-z_$][\w$]*")


def read_message(stream):
    headers = {}
    while True:
        line = stream.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        key, _, value = line.decode("ascii", "replace").partition(":")
        headers[key.strip().lower()] = value.strip()
    length = int(headers.get("content-length") or 0)
    if length <= 0:
        return None
    return json.loads(stream.read(length).decode("utf-8"))


def write_message(payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii"))
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.flush()


def uri_to_path(uri):
    parsed = urlparse(uri)
    raw = unquote(parsed.path)
    if os.name == "nt" and raw.startswith("/") and len(raw) > 2 and raw[2] == ":":
        raw = raw[1:]
    return Path(raw)


def path_to_uri(path):
    return Path(path).resolve().as_uri()


def token_at(text, line, character):
    lines = text.splitlines()
    if line < 0 or line >= len(lines):
        return ""
    row = lines[line]
    for match in TOKEN.finditer(row):
        start = len(row[: match.start()].encode("utf-16-le")) // 2
        end = start + len(match.group(0).encode("utf-16-le")) // 2
        if start <= character <= end:
            return match.group(0)
    return ""


def find_occurrences(root: Path, name: str):
    out = []
    if not name:
        return out
    pattern = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.suffix.lower() not in {".py", ".pyi", ".ts", ".tsx", ".js", ".jsx"}:
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for line_no, line in enumerate(lines):
                for match in pattern.finditer(line):
                    out.append((path, line_no, match.start(), match.end()))
    return out


def main() -> None:
    root = Path.cwd()
    docs: dict[str, str] = {}
    while True:
        message = read_message(sys.stdin.buffer)
        if message is None:
            return
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") or {}

        if method == "initialize":
            root = uri_to_path(str(params.get("rootUri") or "")) or Path.cwd()
            write_message(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "capabilities": {
                            "textDocumentSync": 1,
                            "referencesProvider": True,
                            "renameProvider": True,
                            "diagnosticProvider": {
                                "interFileDependencies": False,
                                "workspaceDiagnostics": False,
                            },
                        }
                    },
                }
            )
        elif method == "shutdown":
            write_message({"jsonrpc": "2.0", "id": request_id, "result": None})
        elif method == "exit":
            return
        elif method in ("initialized", "workspace/didChangeConfiguration"):
            continue
        elif method == "textDocument/didOpen":
            td = params.get("textDocument") or {}
            docs[str(td.get("uri"))] = str(td.get("text") or "")
            publish_diagnostics(str(td.get("uri")), docs[str(td.get("uri"))])
        elif method == "textDocument/didChange":
            td = params.get("textDocument") or {}
            changes = params.get("contentChanges") or []
            if changes:
                docs[str(td.get("uri"))] = str(changes[-1].get("text") or "")
            publish_diagnostics(
                str(td.get("uri")), docs.get(str(td.get("uri")), "")
            )
        elif method == "textDocument/references":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            pos = params.get("position") or {}
            line0 = int(pos.get("line", 0))
            char = int(pos.get("character", 0))
            name = token_at(docs.get(uri, ""), line0, char)
            locations = [
                {
                    "uri": path_to_uri(path),
                    "range": {
                        "start": {"line": ln, "character": start},
                        "end": {"line": ln, "character": end},
                    },
                }
                for path, ln, start, end in find_occurrences(root, name)
            ]
            write_message(
                {"jsonrpc": "2.0", "id": request_id, "result": locations}
            )
        elif method == "textDocument/rename":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            pos = params.get("position") or {}
            line0 = int(pos.get("line", 0))
            char = int(pos.get("character", 0))
            name = token_at(docs.get(uri, ""), line0, char)
            new_name = str(params.get("newName") or "")
            changes: dict[str, list] = {}
            for path, ln, start, end in find_occurrences(root, name):
                changes.setdefault(path_to_uri(path), []).append(
                    {
                        "range": {
                            "start": {"line": ln, "character": start},
                            "end": {"line": ln, "character": end},
                        },
                        "newText": new_name,
                    }
                )
            write_message(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"changes": changes},
                }
            )
        elif method == "textDocument/diagnostic":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri") or "")
            write_message(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "kind": "full",
                        "items": diagnostics_for(uri, docs.get(uri, "")),
                    },
                }
            )
        elif request_id is not None:
            write_message(
                {"jsonrpc": "2.0", "id": request_id, "result": None}
            )


def diagnostics_for(uri: str, text: str):
    if "BAD" not in text:
        return []
    return [
        {
            "range": {
                "start": {"line": 0, "character": 0},
                "end": {"line": 0, "character": 1},
            },
            "severity": 1,
            "source": "fake-lsp",
            "message": "BAD marker found",
        }
    ]


def publish_diagnostics(uri: str, text: str) -> None:
    write_message(
        {
            "jsonrpc": "2.0",
            "method": "textDocument/publishDiagnostics",
            "params": {"uri": uri, "diagnostics": diagnostics_for(uri, text)},
        }
    )


if __name__ == "__main__":
    main()

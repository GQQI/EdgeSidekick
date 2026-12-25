"""Language-server discovery for Python and TypeScript/JavaScript.

Nothing here downloads binaries. A server is used only when it is already
installed (PATH, workspace node_modules, or an explicit env override). Missing
servers are a normal state: the caller falls back to the SQLite index.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

KIND_PYTHON = "python"
KIND_TYPESCRIPT = "typescript"

_SUFFIX_KIND = {
    ".py": KIND_PYTHON,
    ".pyi": KIND_PYTHON,
    ".ts": KIND_TYPESCRIPT,
    ".tsx": KIND_TYPESCRIPT,
    ".mts": KIND_TYPESCRIPT,
    ".cts": KIND_TYPESCRIPT,
    ".js": KIND_TYPESCRIPT,
    ".jsx": KIND_TYPESCRIPT,
    ".mjs": KIND_TYPESCRIPT,
    ".cjs": KIND_TYPESCRIPT,
}

_LANGUAGE_ID = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "typescriptreact",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascriptreact",
}

_PY_PROJECT_MARKERS = (
    "pyrightconfig.json",
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "requirements.txt",
    "Pipfile",
)
_TS_PROJECT_MARKERS = ("tsconfig.json", "jsconfig.json", "package.json")

_DISCOVERY_TTL = 60.0
_CACHE: dict[tuple[str, str], tuple[float, "ServerSpec | None", str]] = {}


@dataclass(frozen=True)
class ServerSpec:
    kind: str
    command: tuple[str, ...]
    root: Path
    label: str


def lsp_enabled() -> bool:
    value = os.environ.get("SIDEKICK_LSP", "").strip().lower()
    return value not in {"0", "false", "off", "no"}


def kind_for_suffix(suffix: str) -> Optional[str]:
    return _SUFFIX_KIND.get((suffix or "").lower())


def language_id(suffix: str) -> str:
    return _LANGUAGE_ID.get((suffix or "").lower(), "plaintext")


def _parse_command(raw: str) -> Optional[list[str]]:
    value = (raw or "").strip()
    if not value:
        return None
    if value.lower() in {"off", "none", "0", "false"}:
        return []
    if value.startswith("["):
        try:
            data = json.loads(value)
        except json.JSONDecodeError:
            return None
        if isinstance(data, list) and all(isinstance(x, str) for x in data):
            return data
        return None
    try:
        return shlex.split(value, posix=(os.name != "nt"))
    except ValueError:
        return None


def _override(kind: str) -> Optional[list[str]]:
    names = (
        ("SIDEKICK_LSP_PYTHON",)
        if kind == KIND_PYTHON
        else ("SIDEKICK_LSP_TYPESCRIPT", "SIDEKICK_LSP_JAVASCRIPT")
    )
    for name in names:
        raw = os.environ.get(name)
        if raw is not None:
            parsed = _parse_command(raw)
            if parsed is not None:
                return parsed
    return None


def _which(name: str) -> Optional[str]:
    return shutil.which(name)


def _local_bin(workspace: Path, name: str) -> Optional[str]:
    """Search workspace and a few ancestors for node_modules/.bin/<name>."""
    current = workspace.resolve()
    for _ in range(4):
        for suffix in (".cmd", ".exe", ""):
            candidate = current / "node_modules" / ".bin" / f"{name}{suffix}"
            if candidate.is_file():
                return str(candidate)
        if current.parent == current:
            break
        current = current.parent
    return None


def _venv_bin(workspace: Path, name: str) -> Optional[str]:
    for folder in (".venv", "venv", ".env"):
        base = workspace / folder
        for sub in ("Scripts", "bin"):
            for suffix in (".exe", ""):
                candidate = base / sub / f"{name}{suffix}"
                if candidate.is_file():
                    return str(candidate)
    return None


def _runtime_bin(name: str) -> Optional[str]:
    """Console script installed next to the running interpreter.

    The packaged app installs pylsp into ``<payload>/python/Scripts``; a dev
    venv installs it into ``.venv/Scripts``. PATH is irrelevant here.
    """
    seen: set[str] = set()
    roots = [Path(sys.prefix), Path(sys.executable).parent]
    for root in roots:
        for sub in ("Scripts", "bin", ""):
            for suffix in (".exe", ""):
                candidate = (root / sub / f"{name}{suffix}") if sub else (root / f"{name}{suffix}")
                try:
                    key = str(candidate.resolve())
                except OSError:
                    key = str(candidate)
                if key in seen:
                    continue
                seen.add(key)
                if candidate.is_file():
                    return str(candidate)
    return None


def project_root(workspace: Path, path: Path, kind: str) -> Path:
    """Nearest project marker between the file and the workspace root."""
    ws = workspace.resolve()
    markers = _PY_PROJECT_MARKERS if kind == KIND_PYTHON else _TS_PROJECT_MARKERS
    current = path.resolve().parent
    while True:
        if any((current / marker).is_file() for marker in markers):
            return current
        if current == ws or current.parent == current:
            return ws
        if ws not in current.parents and current != ws:
            return ws
        current = current.parent


def _python_spec(workspace: Path, root: Path) -> tuple[Optional[ServerSpec], str]:
    override = _override(KIND_PYTHON)
    if override == []:
        return None, "Python LSP disabled by SIDEKICK_LSP_PYTHON"
    if override:
        return ServerSpec(KIND_PYTHON, tuple(override), root, "python (override)"), ""

    for name, args, label in (
        ("pyright-langserver", ["--stdio"], "pyright"),
        ("basedpyright-langserver", ["--stdio"], "basedpyright"),
    ):
        exe = _which(name) or _venv_bin(workspace, name)
        if exe:
            return ServerSpec(KIND_PYTHON, (exe, *args), root, label), ""

    # pylsp is a weaker but pip-installable LSP server; keep it last.
    exe = (
        _which("pylsp")
        or _venv_bin(workspace, "pylsp")
        or _runtime_bin("pylsp")
    )

    bundled = _bundled_python_spec(root)
    if bundled is not None:
        return bundled, ""
    if exe:
        return ServerSpec(KIND_PYTHON, (exe,), root, "pylsp"), ""

    return None, (
        "no Python language server found (install pyright/basedpyright, or "
        "pylsp via pip)"
    )


def _typescript_spec(
    workspace: Path, root: Path
) -> tuple[Optional[ServerSpec], str]:
    override = _override(KIND_TYPESCRIPT)
    if override == []:
        return None, "TypeScript/JavaScript LSP disabled by SIDEKICK_LSP_TYPESCRIPT"
    if override:
        return ServerSpec(KIND_TYPESCRIPT, tuple(override), root, "typescript (override)"), ""

    exe = (
        _which("typescript-language-server")
        or _local_bin(root, "typescript-language-server")
        or _local_bin(workspace, "typescript-language-server")
    )
    if exe:
        return (
            ServerSpec(KIND_TYPESCRIPT, (exe, "--stdio"), root, "typescript-language-server"),
            "",
        )

    # The npm package may be present without its bin shim on PATH.
    for base in _node_module_roots(root) + _node_module_roots(workspace):
        for rel in (
            Path("typescript-language-server") / "lib" / "cli.mjs",
            Path("typescript-language-server") / "lib" / "cli.js",
        ):
            script = base / rel
            if script.is_file():
                node = _which("node")
                if node:
                    return (
                        ServerSpec(
                            KIND_TYPESCRIPT,
                            (node, str(script), "--stdio"),
                            root,
                            "typescript-language-server (node)",
                        ),
                        "",
                    )

    bundled = _bundled_typescript_spec(root)
    if bundled is not None:
        return bundled, ""

    return None, (
        "typescript-language-server not found (tsserver alone is not an LSP "
        "server); install it with npm"
    )


def _bundled_typescript_spec(root: Path) -> Optional[ServerSpec]:
    """Zero-config fallback bundled in the packaged app.

    Layout: ``<app>/lsp/ts/node_modules/{typescript-language-server,typescript}``
    plus a Node binary (Playwright ships one inside the payload).
    """
    app_root = Path(sys.prefix).resolve().parent
    cli = (
        app_root
        / "lsp"
        / "ts"
        / "node_modules"
        / "typescript-language-server"
        / "lib"
        / "cli.mjs"
    )
    if not cli.is_file():
        return None
    node = _bundled_node(app_root)
    if node is None:
        return None
    return ServerSpec(
        KIND_TYPESCRIPT,
        (str(node), str(cli), "--stdio"),
        root,
        "typescript-language-server (bundled)",
    )


def _bundled_python_spec(root: Path) -> Optional[ServerSpec]:
    """Bundled pyright (type-aware) preferred over the bundled pylsp."""
    app_root = Path(sys.prefix).resolve().parent
    script = (
        app_root
        / "lsp"
        / "py"
        / "node_modules"
        / "pyright"
        / "langserver.index.js"
    )
    if not script.is_file():
        return None
    node = _bundled_node(app_root)
    if node is None:
        return None
    return ServerSpec(
        KIND_PYTHON,
        (str(node), str(script), "--stdio"),
        root,
        "pyright (bundled)",
    )


def _bundled_node(app_root: Path) -> Optional[Path]:
    candidates = [
        app_root / "lsp" / "node.exe",
        app_root / "lsp" / "node",
        app_root / "python" / "Lib" / "site-packages" / "playwright" / "driver" / "node.exe",
        app_root / "python" / "lib" / "site-packages" / "playwright" / "driver" / "node",
    ]
    node = next((p for p in candidates if p.is_file()), None)
    if node is not None:
        return node
    which = _which("node")
    return Path(which) if which else None


def _node_module_roots(workspace: Path) -> list[Path]:
    roots: list[Path] = []
    current = workspace.resolve()
    for _ in range(4):
        roots.append(current / "node_modules")
        if current.parent == current:
            break
        current = current.parent
    return roots


def resolve(
    kind: str, workspace: Path, path: Path
) -> tuple[Optional[ServerSpec], str]:
    """Find a server for this language, cached briefly."""
    ws = workspace.resolve()
    root = project_root(ws, path, kind)
    key = (kind, str(root))
    now = time.time()
    cached = _CACHE.get(key)
    if cached and (now - cached[0]) <= _DISCOVERY_TTL:
        return cached[1], cached[2]

    if kind == KIND_PYTHON:
        spec, reason = _python_spec(ws, root)
    elif kind == KIND_TYPESCRIPT:
        spec, reason = _typescript_spec(ws, root)
    else:
        spec, reason = None, f"unsupported language: {kind}"
    _CACHE[key] = (now, spec, reason)
    return spec, reason


def clear_cache() -> None:
    _CACHE.clear()

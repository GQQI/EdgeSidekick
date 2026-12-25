"""Shared HTTP helpers for API routers."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, NoReturn, Optional

from fastapi import HTTPException, Request

from ..services.local_auth import peer_is_loopback
from ..services.store import STORE, ChatSession


def require_loopback(request: Request) -> None:
    host = request.client.host if request.client else None
    if not peer_is_loopback(host):
        raise HTTPException(403, "loopback only")


def require_session(session_id: str) -> ChatSession:
    sess = STORE.get(session_id)
    if not sess:
        raise HTTPException(404, "session not found")
    return sess


def raise_fs_http(exc: BaseException) -> NoReturn:
    """Map filesystem / path errors to HTTP status codes."""
    from ..services.fs_api import describe_fs_error

    detail = describe_fs_error(exc)
    if isinstance(exc, FileNotFoundError):
        raise HTTPException(404, detail) from exc
    if isinstance(exc, FileExistsError):
        raise HTTPException(409, detail) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(400, detail) from exc
    if isinstance(exc, OSError):
        raise HTTPException(500, detail) from exc
    raise HTTPException(500, detail) from exc


@contextmanager
def workspace_override(workspace: Optional[str]) -> Iterator[None]:
    """Point file/git panel calls at a specific open workspace for one request.

    Several chats may be pinned to different folders at once; the file and
    git side panels pass the workspace of whichever chat is currently
    focused (or being previewed) instead of always using the tenant's single
    "default" workspace.
    """
    raw = (workspace or "").strip()
    if not raw:
        yield
        return
    from ..services.fs_api import bind_active_workspace, reset_active_workspace

    try:
        folder = Path(raw).expanduser().resolve()
    except Exception as exc:
        raise HTTPException(400, f"invalid workspace path: {raw}") from exc
    if not folder.is_dir():
        raise HTTPException(400, f"workspace is not a folder: {folder}")
    token = bind_active_workspace(folder)
    try:
        yield
    finally:
        reset_active_workspace(token)


def call_fs(
    fn,
    *args: Any,
    workspace: Optional[str] = None,
    mutates: bool = False,
    **kwargs: Any,
) -> Any:
    root: Optional[Path] = None
    try:
        with workspace_override(workspace):
            result = fn(*args, **kwargs)
            if mutates:
                try:
                    from ..services import fs_api as _fs_api

                    root = _fs_api.workspace_root()
                except Exception:
                    root = None
    except (FileNotFoundError, FileExistsError, ValueError, OSError) as exc:
        raise_fs_http(exc)
    if mutates and root is not None:
        try:
            from ..services import codebase_memory as cbm

            cbm.invalidate_index(root)
        except Exception:
            pass
    return result


def resolve_panel_workspace(workspace: Optional[str]) -> Path:
    """Absolute root for git panel calls.

    Only an omitted workspace may fall back to the active one. A requested
    path that is not (yet) available — e.g. a container still starting — must
    fail instead of silently reporting another project's files.
    """
    from ..core.config import get_settings

    raw = (workspace or "").strip()
    if not raw:
        return Path(get_settings().workspace)
    try:
        folder = Path(raw).expanduser().resolve()
    except OSError as exc:
        raise HTTPException(400, f"invalid workspace: {raw}") from exc
    if folder.is_dir():
        return folder
    raise HTTPException(400, f"workspace not available: {raw}")


def git_result_or_400(result: str) -> str:
    if str(result).startswith("ERROR"):
        raise HTTPException(400, result)
    return result

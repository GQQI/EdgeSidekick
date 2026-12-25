"""LSP support for Python and TypeScript/JavaScript.

Public surface used by the index and agent tools. Everything degrades to the
SQLite index when no server is installed or the server is unhealthy.
"""

from .manager import (
    client_for,
    close_workspace,
    running_client,
    shutdown_all,
    status as manager_status,
)
from .ops import (
    apply_rename,
    diagnostics_for_path,
    preview_rename,
    public_plan,
    try_references,
)
from .servers import (
    KIND_PYTHON,
    KIND_TYPESCRIPT,
    ServerSpec,
    kind_for_suffix,
    language_id,
    lsp_enabled,
    resolve,
)

__all__ = [
    "KIND_PYTHON",
    "KIND_TYPESCRIPT",
    "ServerSpec",
    "apply_rename",
    "client_for",
    "close_workspace",
    "diagnostics_for_path",
    "kind_for_suffix",
    "language_id",
    "lsp_enabled",
    "manager_status",
    "preview_rename",
    "public_plan",
    "resolve",
    "running_client",
    "shutdown_all",
    "try_references",
]

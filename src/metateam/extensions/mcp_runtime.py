"""Compat shim — implementation lives in metateam.extensions.mcp.mcp_runtime.

Copy every name, including private helpers. ``import *`` would drop them, and
the services shim plus the MCP tests still reach ``_unhealthy_until`` and
``_preflight_server`` through this module.
"""

import metateam.extensions.mcp.mcp_runtime as _impl

_SKIP = {
    "__name__",
    "__package__",
    "__loader__",
    "__spec__",
    "__file__",
    "__cached__",
    "__builtins__",
}
for _k, _v in vars(_impl).items():
    if _k not in _SKIP:
        globals()[_k] = _v
del _SKIP, _k, _v, _impl

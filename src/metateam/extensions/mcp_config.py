"""Compat shim — implementation lives in metateam.extensions.mcp.mcp_config."""
from metateam.extensions.mcp.mcp_config import *  # noqa: F403
# ``import *`` skips private helpers; callers/tests still use these.
from metateam.extensions.mcp.mcp_config import (  # noqa: F401
    _parse,
    _parse_server,
    _reject_private_remote,
)

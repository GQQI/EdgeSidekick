"""Compat shim — implementation lives in metateam.runtime.loop_support.context."""
from metateam.runtime.loop_support.context import *  # noqa: F403
# ``import *`` honours __all__ and therefore skips private helpers.
from metateam.runtime.loop_support.context.compact import (  # noqa: F401
    _build_compaction_message,
    _tool_result_stub,
)

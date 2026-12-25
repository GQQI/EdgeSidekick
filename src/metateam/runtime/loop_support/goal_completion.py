"""Compat shim — implementation lives in metateam.runtime.loop_support.goal."""
from metateam.runtime.loop_support.goal import *  # noqa: F403
# ``import *`` honours __all__ and skips private prompt templates.
from metateam.runtime.loop_support.goal.verdict import _GOAL_STATE_SYSTEM  # noqa: F401

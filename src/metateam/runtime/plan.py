"""Compat shim — implementation lives in metateam.runtime.gates.plan."""
from metateam.runtime.gates.plan import *  # noqa: F403
# ``import *`` honours __all__ and therefore skips private helpers.
from metateam.runtime.gates.plan.prep import _PLAN_SYSTEM  # noqa: F401

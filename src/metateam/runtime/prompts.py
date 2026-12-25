"""Compat shim — implementation lives in metateam.runtime.prompt.prompts."""
from metateam.runtime.prompt.prompts import *  # noqa: F403
# ``import *`` skips names with a leading underscore.
from metateam.runtime.prompt.prompts import _host_environment_block  # noqa: F401

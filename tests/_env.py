"""The toolkit's exempt-paths variable, for tests that set or clear it."""

from __future__ import annotations

import os

# Spelled out rather than imported from the hook package: this module is imported
# at collection time, before any fixture has put the hooks dir on sys.path.
EXEMPT_PATHS_VAR = "NATELANDAU_TOOLKIT_EXEMPT_PATHS"


def exempt_env(*roots: str) -> dict[str, str]:
    """Return env overrides declaring each of `roots` an exempt tree."""
    return {EXEMPT_PATHS_VAR: os.pathsep.join(roots)}

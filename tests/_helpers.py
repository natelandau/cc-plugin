"""Shared scaffolding for the skill script tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parent.parent
WALKTHROUGH_SCRIPTS = REPO_ROOT / "plugins/natelandau-toolkit/skills/walkthrough/scripts"


def load_script_module(script: Path, name: str) -> ModuleType:
    """Import a skill script in-process under `name` so tests can call its functions.

    Registers the module in sys.modules before exec, because dataclasses look up
    their own module there to resolve string annotations.
    """
    spec = importlib.util.spec_from_file_location(name, script)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

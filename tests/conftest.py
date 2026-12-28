"""Shared pytest fixtures for hook tests."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from tests._helpers import EXEMPT_PATHS_VAR

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.fixture(scope="session")
def empty_home(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Provide a home directory holding no toolkit config.

    Hook subprocesses resolve `~/.claude/natelandau-toolkit.toml`, so without
    pointing HOME here a developer's own global config would decide the profile,
    the disabled hooks, and the exempt paths for every subprocess test.
    """
    return str(tmp_path_factory.mktemp("empty_home"))


@pytest.fixture(autouse=True)
def _isolate_user_config(monkeypatch: pytest.MonkeyPatch, empty_home: str) -> None:
    """Keep a developer's config and exempt paths out of hooks that inherit the env."""
    monkeypatch.setenv("HOME", empty_home)
    monkeypatch.delenv(EXEMPT_PATHS_VAR, raising=False)


@pytest.fixture(scope="session")
def hooks_dir() -> Path:
    """Resolve the plugin's hooks directory."""
    return Path(__file__).resolve().parent.parent / "plugins" / "natelandau-toolkit" / "hooks"


@pytest.fixture
def run_pretooluse(
    hooks_dir: Path, tmp_path: Path
) -> Callable[[dict[str, Any]], subprocess.CompletedProcess[str]]:
    """Return a callable that pipes a payload through the PreToolUse dispatcher.

    Shared by every suite that drives the full dispatcher (protect_secrets,
    protect_system, use_uv, enforce_commit_message). Runs the subprocess in an
    empty directory and clears CLAUDE_PROJECT_DIR so a developer's project
    config cannot perturb the rule under test.
    """
    hook = hooks_dir / "pretooluse.py"

    def _run(payload: dict[str, Any]) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env.pop("CLAUDE_PROJECT_DIR", None)
        # Point the session-keyed state bridge at a per-test tmp dir so hooks
        # that debounce via lib.state never read/write the shared system temp
        # bridge, keeping the subprocess suite isolated and rerunnable.
        env["NATELANDAU_TOOLKIT_STATE_DIR"] = str(tmp_path / "state")
        return subprocess.run(
            [str(hook)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            cwd=str(tmp_path),
            env=env,
        )

    return _run

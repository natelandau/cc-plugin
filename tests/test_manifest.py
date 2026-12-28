"""Manifest and component-wiring validation.

Catches install-time failures: a catalog entry with no plugin, versions that
diverge, unresolved shared files and dependencies, and components missing
required frontmatter. Skill scripts have their own test modules.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CATALOG = REPO_ROOT / ".claude-plugin" / "marketplace.json"
# Documented in CLAUDE.md: transfer-context.md predates the frontmatter
# convention and works via filename fallback. New commands must include it.
COMMANDS_WITHOUT_FRONTMATTER = frozenset({"transfer-context.md"})

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_SHARED_REF_RE = re.compile(r"`\.\./shared/([\w.-]+)`")


def _catalog_entries() -> list[dict]:
    return json.loads(CATALOG.read_text(encoding="utf-8")).get("plugins", [])


def _plugin_roots() -> list[Path]:
    """Return every plugin directory the marketplace catalog ships."""
    return [(REPO_ROOT / entry["source"]).resolve() for entry in _catalog_entries()]


def _plugin_glob(pattern: str) -> list[Path]:
    return sorted(path for root in _plugin_roots() for path in root.glob(pattern))


def _parse_frontmatter(text: str) -> dict[str, str] | None:
    """Extract top-level key/value pairs from a YAML frontmatter block.

    Intentionally minimal: handles the flat `key: value` shape every component
    in this plugin uses, plus indented continuation lines (the `documentation-writer`
    skill folds its description across two lines). Avoids a PyYAML dep so the
    test suite free of parsing libraries.
    """
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return None
    fields: dict[str, str] = {}
    current_key: str | None = None
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        # Indented continuation appends to the previous key's value.
        if line[:1].isspace() and current_key is not None:
            fields[current_key] = f"{fields[current_key]} {line.strip()}"
            continue
        if ":" in line:
            key, _, value = line.partition(":")
            current_key = key.strip()
            fields[current_key] = value.strip()
    return fields


def _skill_files() -> list[Path]:
    return _plugin_glob("skills/*/SKILL.md")


def _skill_scripts() -> list[Path]:
    return _plugin_glob("skills/*/scripts/*.py")


def _command_files() -> list[Path]:
    return _plugin_glob("commands/*.md")


def _agent_files() -> list[Path]:
    return _plugin_glob("agents/*.md")


def _manifest(plugin_root: Path) -> dict:
    return json.loads((plugin_root / ".claude-plugin" / "plugin.json").read_text())


@pytest.mark.parametrize("plugin_root", _plugin_roots(), ids=lambda p: p.name)
def test_plugin_manifest_has_required_fields(plugin_root: Path) -> None:
    """Verify each plugin.json has a prefixed name matching its directory and a description."""
    # Given a plugin manifest
    data = _manifest(plugin_root)

    # Then required top-level fields are present and the name matches the directory
    assert data.get("name") == plugin_root.name, (
        f"{plugin_root}: plugin.json name {data.get('name')!r} != directory {plugin_root.name!r}"
    )
    # And the name carries the prefix, since it namespaces every component and an
    # unprefixed name can clash with a same-named plugin from another marketplace
    assert plugin_root.name.startswith("natelandau-"), (
        f"{plugin_root}: plugin name {plugin_root.name!r} must start with 'natelandau-'"
    )
    assert "description" in data, f"{plugin_root}: plugin.json missing 'description'"


def test_plugin_versions_match() -> None:
    """Verify every plugin carries the same version, since one release bumps them all."""
    # Given each plugin's declared version
    versions = {root.name: _manifest(root).get("version") for root in _plugin_roots()}

    # Then they are all identical
    assert len(set(versions.values())) == 1, f"plugin versions diverge: {versions}"


@pytest.mark.parametrize("plugin_root", _plugin_roots(), ids=lambda p: p.name)
def test_plugin_dependencies_resolve(plugin_root: Path) -> None:
    """Verify each declared dependency names a plugin in this marketplace."""
    # Given the plugin names the marketplace ships
    shipped = {entry["name"] for entry in _catalog_entries()}

    # Then every bare-name dependency is one of them
    for dep in _manifest(plugin_root).get("dependencies", []):
        name = dep if isinstance(dep, str) else dep["name"]
        assert name in shipped, f"{plugin_root.name} depends on {name!r}, not in marketplace.json"


@pytest.mark.parametrize("skill_path", _skill_files(), ids=lambda p: p.parent.name)
def test_skill_shared_refs_resolve(skill_path: Path) -> None:
    """Verify every ../shared/ file a skill or its references reads exists in its own plugin."""
    # Given the shared files the skill and its reference files tell Claude to read
    docs = [skill_path, *sorted(skill_path.parent.glob("references/**/*.md"))]
    refs = [ref for doc in docs for ref in _SHARED_REF_RE.findall(doc.read_text())]

    # Then each one sits in the sibling shared directory, not in another plugin
    for ref in refs:
        target = skill_path.parent.parent / "shared" / ref
        assert target.is_file(), f"{skill_path}: reads ../shared/{ref}, missing at {target}"


@pytest.mark.parametrize("skill_path", _skill_files(), ids=lambda p: p.parent.name)
def test_skill_has_required_frontmatter(skill_path: Path) -> None:
    """Verify every SKILL.md declares name and description in frontmatter."""
    # Given a skill entry file
    fields = _parse_frontmatter(skill_path.read_text())

    # Then frontmatter parses with both required fields
    assert fields is not None, f"{skill_path}: missing YAML frontmatter"
    assert "name" in fields, f"{skill_path}: frontmatter missing 'name'"
    assert "description" in fields, f"{skill_path}: frontmatter missing 'description'"


@pytest.mark.parametrize("skill_path", _skill_files(), ids=lambda p: p.parent.name)
def test_skill_name_matches_directory(skill_path: Path) -> None:
    """Verify SKILL.md frontmatter 'name' equals the containing directory."""
    # Given a skill entry file
    fields = _parse_frontmatter(skill_path.read_text())
    assert fields is not None  # covered by the frontmatter test

    # Then frontmatter name aligns with the on-disk slug used by the router
    assert fields.get("name") == skill_path.parent.name, (
        f"{skill_path}: frontmatter name {fields.get('name')!r} "
        f"!= directory {skill_path.parent.name!r}"
    )


@pytest.mark.parametrize(
    "script", _skill_scripts(), ids=lambda p: f"{p.parent.parent.name}/{p.name}"
)
def test_skill_script_is_runnable_pep723(script: Path) -> None:
    """Verify every skill script is an executable PEP 723 script.

    Skill scripts must have the executable bit set and include both the uv
    shebang and PEP 723 metadata block so they can be invoked as standalone
    executables when agents run them.
    """
    # Given a skill script
    text = script.read_text()

    # When checked for PEP 723 compliance
    # Then it has the correct uv shebang
    assert text.startswith("#!/usr/bin/env -S uv run --script\n"), (
        f"{script}: script must start with PEP 723 uv shebang"
    )
    # And the PEP 723 metadata block is present
    assert "# /// script" in text, f"{script}: script missing PEP 723 metadata block"
    # And the executable bit is set
    assert os.access(script, os.X_OK), f"{script}: script must have executable bit set"


def test_skill_scripts_are_discovered() -> None:
    """Verify that skill scripts are discoverable by the parametrized test.

    If the glob returns empty, the parametrized test silently runs zero cases,
    hiding breakage. Fail explicitly here so a missing scripts directory or
    moved scripts fail loudly at commit time.
    """
    # Given the skill scripts discovery function
    scripts = _skill_scripts()

    # Then at least one script exists
    assert scripts, "no skill scripts found in plugins/*/skills/*/scripts/*.py"


@pytest.mark.parametrize("command_path", _command_files(), ids=lambda p: p.name)
def test_command_has_frontmatter(command_path: Path) -> None:
    """Verify every commands/*.md declares description frontmatter."""
    # Given a command file (with documented exemptions skipped)
    if command_path.name in COMMANDS_WITHOUT_FRONTMATTER:
        pytest.skip(f"{command_path.name}: documented frontmatter exemption")

    # When the frontmatter is parsed
    fields = _parse_frontmatter(command_path.read_text())

    # Then it exists and contains a description
    assert fields is not None, f"{command_path}: missing YAML frontmatter"
    assert "description" in fields, f"{command_path}: frontmatter missing 'description'"


@pytest.mark.parametrize("agent_path", _agent_files(), ids=lambda p: p.stem)
def test_agent_has_required_frontmatter(agent_path: Path) -> None:
    """Verify every agents/*.md declares name and description in frontmatter."""
    # Given a subagent definition
    fields = _parse_frontmatter(agent_path.read_text())

    # Then frontmatter parses with both required fields
    assert fields is not None, f"{agent_path}: missing YAML frontmatter"
    assert "name" in fields, f"{agent_path}: frontmatter missing 'name'"
    assert "description" in fields, f"{agent_path}: frontmatter missing 'description'"


@pytest.mark.parametrize("agent_path", _agent_files(), ids=lambda p: p.stem)
def test_agent_name_matches_filename(agent_path: Path) -> None:
    """Verify agents/*.md frontmatter 'name' equals the file stem used to dispatch it."""
    # Given a subagent definition
    fields = _parse_frontmatter(agent_path.read_text())
    assert fields is not None  # covered by the frontmatter test

    # Then frontmatter name aligns with the on-disk slug
    assert fields.get("name") == agent_path.stem, (
        f"{agent_path}: frontmatter name {fields.get('name')!r} != file stem {agent_path.stem!r}"
    )


def test_marketplace_sources_exist() -> None:
    """Verify every marketplace entry points at a plugin directory that exists.

    An entry outliving its plugin directory installs as a broken plugin for
    anyone who adds the marketplace, and nothing else in the suite reads this
    file.
    """
    # Given the marketplace catalog
    entries = _catalog_entries()
    assert entries, "marketplace.json lists no plugins"

    # Then every listed source resolves to a real directory
    for entry in entries:
        source = REPO_ROOT / entry["source"]
        assert source.is_dir(), (
            f"marketplace entry {entry['name']!r} points at {entry['source']}, "
            f"which is not a directory"
        )

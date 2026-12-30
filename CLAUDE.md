# CLAUDE.md

Marketplace of plugins under `plugins/`: `natelandau-toolkit` (general skills, shared
agents), `natelandau-git`, and one `natelandau-[stack]` per stack.
Prefix every plugin name with `natelandau-`, because the manifest name is the namespace
for its components. Add each plugin's `plugin.json` to commitizen `version_files`,
because all plugins share one version.

[CONTRIBUTING.md](CONTRIBUTING.md) covers the layout and step-by-step recipes for adding a
component or plugin.

## Gates

```bash
uv run duty lint     # ruff, format check, ty, vulture, typos, yamllint, plugin validate, prek
uv run duty test     # full suite; extra args go to pytest
uv run ruff format . # apply formatting (duty format only checks)
```

`ty` is the sole typechecker; ignore Pyright. Tests cover the manifests,
frontmatter, and skill scripts, not the instructions in a skill. Run the gates before
committing a change to any of those.

- Run checks only through these duties, never the bare tool (`pytest`, `ruff check`).
  Each gate runs through gate-cache, and a direct run skips its shared pass records.
  The one exception: `uv run ruff format .` to apply formatting, which no duty does.
- Run `gate-cache --skill` before adding or changing a gate in `duties.py`. A scoped
  gate (`PY_GATE_PATHS`, `TEST_GATE_PATHS`) must list every tracked file it reads.

## Skills and agents

- Before writing or changing a skill, agent, or manifest, fetch the current
  page (plugins-reference, skills, sub-agents) from
  <https://code.claude.com/docs/llms.txt> instead of working from memory.
- Write every slash command as a skill, not in `commands/`.
- Write or revise a skill, agent, or CLAUDE.md with the
  `natelandau-toolkit:prompt-writer` skill.
- A skill's entry file is `skills/<name>/SKILL.md`; its folder name must match its
  `name` field, and its description starts "Use when ...".
- Skills reference bundled scripts through `${CLAUDE_SKILL_DIR}`, not
  `CLAUDE_PLUGIN_ROOT`. Each script is executable, stdlib only, and starts with the
  `uv run --script` shebang and a PEP 723 block.
- Every model-invocable skill costs context in every session with its
  plugin. Run-on-request skills get `disable-model-invocation: true`; agent
  descriptions stay one line naming who dispatches them.
- A skill reads `../shared/` only within its own plugin. A cross-plugin agent is
  named with its prefix (`natelandau-toolkit:test-runner`) and its plugin is listed
  in `dependencies`.
- A rule that must hold every time belongs in a permission rule or git hook, not skill
  prose.

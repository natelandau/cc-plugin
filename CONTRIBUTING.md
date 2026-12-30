# Contributing to natelandau-cc-plugin

This guide tells you how to develop the plugins in this repository. To install or use them, see the [README](README.md).

The repository is a Claude Code marketplace that ships several plugins from `plugins/`. The core plugin, `natelandau-toolkit`, holds the general skills, and the subagents that other plugins share. The `natelandau-git` plugin holds the branch workflows. Each stack plugin (`natelandau-htmx`, `natelandau-flask`, `natelandau-tortoise`, `natelandau-nclutils`, `natelandau-zensical`) holds the skill for one stack, so that a repository installs only the stacks it uses.

## Contents

- [Dev environment setup](#dev-environment-setup)
- [Running the gates](#running-the-gates)
- [Repository layout](#repository-layout)
- [Adding skills and agents](#adding-skills-and-agents)
- [Commit conventions](#commit-conventions)

---

## Dev environment setup

The linters and tests run through [uv](https://docs.astral.sh/uv/). On the first run, uv downloads the Python version that they need (3.14 or later). `duty lint` also needs the `claude` command from [Claude Code](https://code.claude.com), for plugin validation.

Clone the repository, install the development dependencies, and install the git hooks:

```bash
git clone https://github.com/natelandau/cc-plugin.git
cd cc-plugin
uv sync
uv run prek install
```

### Read the current Claude Code docs

Before you write or change a skill, agent, or manifest, read the page for it in the Claude Code documentation. Field names and behavior change between releases. The index lists every page:

```
https://code.claude.com/docs/llms.txt
```

The pages you need most are plugins-reference, skills, and sub-agents.

---

## Running the gates

The gates are [duty](https://pawamoy.github.io/duty/) tasks in `duties.py`. CI and the git hooks run the same tasks, except plugin validation, which only `duty lint` runs. Run the gates before every commit:

```bash
# All linters: ruff, format check, ty, vulture, typos, yamllint, plugin validation, and the
# other prek hooks
uv run duty lint

# Full test suite with coverage
uv run duty test

# Extra arguments go to pytest
uv run duty test tests/test_manifest.py
```

Each linter also runs on its own, for example `uv run duty ty` or `uv run duty ruff`. `duty format` only checks formatting. To apply it, run `uv run ruff format .`. `duty validate` runs `claude plugin validate --strict` on the marketplace and each plugin. CI skips it, because `claude` is not installed there.

Each gate runs through [gate-cache](https://github.com/natelandau/gate-cache). When a gate passes, gate-cache records the content of the files that the gate reads. The next run skips the gate and exits at once, unless one of those files changed. The file lists are `PY_GATE_PATHS` and `TEST_GATE_PATHS` in `duties.py`, and the `paths` in its `validate` duty. For example, a change to Markdown only does not run ruff, format, ty, or vulture again. When you add a gate or change what a gate reads, list every tracked file that it reads. Your terminal, agents, and the git hooks share these records, so a gate that passed before a commit does not run again in the commit hook. A filtered `duty test` run is never cached. CI sets `CI=true`, which turns the cache off. To run a gate without the cache, set `GATE_CACHE_DISABLE=1`.

Pyright is not a project tool. `ty` is the sole typechecker; don't act on Pyright diagnostics.

The tests cover two things: the manifests and frontmatter of every plugin, and the scripts of the `/walkthrough` skill. They do not test the instructions in a skill or agent.

---

## Repository layout

The marketplace catalog is at the root. Each plugin is in `plugins/<name>/`.

```
.claude-plugin/marketplace.json               Marketplace catalog, one entry per plugin

plugins/natelandau-toolkit/                   Core plugin
  .claude-plugin/plugin.json                  Plugin manifest (name, version, description)
  skills/<name>/SKILL.md                      Skill entry files
  skills/<name>/references/                   Detail that a skill reads when it needs it
  skills/<name>/scripts/                      Scripts that a skill runs
  skills/shared/*.md                          Procedure shared by this plugin's skills
  agents/<name>.md                            Subagent definitions

plugins/natelandau-git/                       Branch workflows; depends on the core plugin
  .claude-plugin/plugin.json
  skills/<name>/SKILL.md
  skills/shared/*.md
  agents/<name>.md

plugins/natelandau-<stack>/                   One stack plugin each: htmx, flask, tortoise,
  .claude-plugin/plugin.json                  nclutils, zensical
  skills/<name>/SKILL.md

tests/                                        Manifest tests and skill script tests
```

---

## Adding skills and agents

Skills and subagents are content files. A slash command is also a skill, so do not add files to `commands/`. Put each one in the plugin whose users need it:

- A component for every project goes in `natelandau-toolkit`, or in `natelandau-git` if it is a branch workflow.
- A component for one stack goes in that stack's plugin, or in a new plugin (see [New plugin](#new-plugin)).

Every skill that Claude can start on its own puts its description into the context of every session that has its plugin installed. If a skill runs only when the user asks for it, set `disable-model-invocation: true` in its frontmatter. To show the arguments that the skill accepts, set `argument-hint`, and use `$ARGUMENTS` in the body for the text that the user types. Keep subagent descriptions to one line that names who dispatches the subagent, because subagents have no equivalent setting.

### New skill

Write the skill with the `prompt-writer` skill inside Claude Code. It keeps the text short for the agent that reads it and gives the required "Use when ..." description. Save the result to `plugins/<plugin>/skills/<name>/SKILL.md`. Optional supplementary content goes under `skills/<name>/references/`. Shared procedure goes in `skills/shared/*.md` of the same plugin, linked by relative path. A skill cannot read files from another plugin's directory, and the manifest test fails if a `../shared/` file is missing from the skill's own plugin.

A skill cannot enforce a rule, because Claude can ignore an instruction. If a rule must always hold, use a Claude Code permission rule or a git hook.

A skill can include scripts in `skills/<name>/scripts/`. Refer to them through `${CLAUDE_SKILL_DIR}`, because the plugin directory moves on install. Each script starts with the `#!/usr/bin/env -S uv run --script` line and a `# /// script` metadata block, and is executable. Add tests for a script in `tests/`.

### New agent

Create `agents/<name>.md`. The `name` frontmatter field must match the file stem exactly, because the manifest test validates it. Add a `tools` allowlist for read-only agents. Reach for a subagent only for verbose, self-contained, summarizable work where keeping output out of the orchestrator's context is the point, such as `test-runner` or `doc-drift-reviewer`. Dispatch via the `Agent` tool with `subagent_type: <name>`. A component in another plugin names the subagent with its plugin prefix, for example `natelandau-toolkit:test-runner`, and its plugin declares a dependency on the plugin that ships the subagent.

### New plugin

A plugin is the unit that a user turns on per repository, so add one for a stack that only some repositories use.

1. Create `plugins/natelandau-<name>/.claude-plugin/plugin.json` with `name`, `version`, `description`, and `author`. The `name` must match the directory and start with `natelandau-`, because the name is the namespace of every component and a same-named plugin from another marketplace clashes with it. Copy the version from `plugins/natelandau-toolkit/.claude-plugin/plugin.json`, because all plugins share one version.
2. If the plugin uses a skill or subagent from another plugin, list that plugin in `dependencies`, for example `"dependencies": ["natelandau-toolkit"]`.
3. Add an entry with `name`, `source`, and `description` to `.claude-plugin/marketplace.json`.
4. Add the manifest path to `version_files` under `[tool.commitizen]` in `pyproject.toml`, so that a release bumps it with the others.
5. Add the plugin to the plugin table in the README, with its install scope.
6. Run `uv run duty test`. The manifest tests read `marketplace.json`, so they cover the new plugin with no test changes.

---

## Commit conventions

Every commit message and pull request title in this repository must follow conventional-commit format. The `committed` git hook checks each message when you commit, and checks every commit on the branch again when you push. Its rules are in `committed.toml`. A squash merge turns the title of a pull request, and the text above its first heading, into the commit message. The `pr-linter` workflow applies the same rules to both, and also refuses a title that is longer than 60 characters or starts its subject with an uppercase letter.

The required format is:

```
<type>(<scope>): <subject>
```

Rules for the subject line:

- 60 characters maximum, with the type and scope.
- Imperative, present tense: "add" not "added" or "adds".
- First letter lowercase.
- No trailing period.
- No `wip` or `fixup!` marker. The check refuses these markers when you push, not when you commit.

Body lines are also 60 characters maximum. `committed` does not count the last word of a line, in the subject or the body. A long URL on its own line passes, but a subject that is one word too long also passes. Before you commit, count the characters in the subject.

Valid types:

| Type       | When to use                                                      |
| ---------- | ---------------------------------------------------------------- |
| `build`    | Changes to the build system or external dependencies             |
| `ci`       | CI configuration changes                                          |
| `docs`     | Documentation changes only                                        |
| `feat`     | A new feature                                                     |
| `fix`      | A bug fix                                                         |
| `perf`     | A change that improves performance                               |
| `refactor` | A change that neither fixes a bug nor adds a feature             |
| `style`    | Whitespace, formatting, or missing semicolons (no logic changes) |
| `test`     | Adding or correcting tests                                        |

The scope is the plugin, skill, or area affected, for example `toolkit`, `squash`, or `ci`.

Examples:

```
feat(pull-request): support GitLab merge requests
fix(squash): keep a worktree that has open changes
docs(contributing): describe how to add a plugin
test(walkthrough): cover clips without an audio track
```

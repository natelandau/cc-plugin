# natelandau-cc-plugin

A personal [Claude Code](https://code.claude.com) plugin marketplace. Its skills teach Claude repeatable workflows for git, refactoring, documentation, and specific frameworks.

> [!WARNING]
> This is a personal toolkit, built for one developer's machine and habits. It is opinionated about tools (uv, ruff, conventional commits) and workflows. It changes when those habits change, often without notice and without backward compatibility. Install it to study or fork it, not as a stable dependency. Pin to a tag if you need a fixed version.

## What is in the marketplace

A marketplace is a catalog that Claude Code installs plugins from. This marketplace holds seven plugins. Each plugin is a bundle of components:

- Skills are instruction files that Claude reads when it does a matching task, or when you type the skill's slash command.
- Subagents are helpers that a skill starts to do one part of its job in a separate context.

Two plugins are for every project. The other five each cover one stack. Every skill that Claude can start on its own adds its description to the context of each session. For this reason, we recommend that you install a stack plugin only in the repositories that use that stack. You can install any plugin at any scope.

| Plugin                | Recommended scope | Contents                                                                                      |
| --------------------- | ----------------- | --------------------------------------------------------------------------------------------- |
| `natelandau-toolkit`  | User          | Skills for docs, agent prompts, refactoring, project review, change explainers, UI walkthroughs, and charts. |
| `natelandau-git`      | User          | Skills for pull requests, squash and fast-forward merges, commit regrouping, and CI failures. |
| `natelandau-htmx`     | Local         | A skill for htmx.                                                                             |
| `natelandau-flask`    | Local         | A skill for Flask 3 applications.                                                             |
| `natelandau-tortoise` | Local         | A skill for Tortoise ORM v1.                                                                  |
| `natelandau-nclutils` | Local         | A skill for Python projects that depend on the `nclutils` package.                            |
| `natelandau-zensical` | Local         | A skill for documentation sites built with Zensical.                                          |

The `natelandau-git` and `natelandau-zensical` plugins depend on `natelandau-toolkit`. If `natelandau-toolkit` is not installed, Claude Code installs it with them.

## Requirements

- Claude Code.
- `git`, for the skills in the `natelandau-git` plugin.
- The command-line tool of your git host, for `/pull-request`, `/cleanup-branch`, and `/gha`: `gh` for GitHub, `tea` for Gitea and Forgejo, or `glab` for GitLab. The `/gha` skill uses `gh` only.
- [uv](https://docs.astral.sh/uv/), for the scripts of the `/walkthrough` skill. On the first run, uv downloads the Python version that the scripts need.

## Install

The install scope controls where a plugin is active. User scope enables a plugin in every project. Local scope enables it for you in one repository only, and records it in that repository's `.claude/settings.local.json`. The steps below use the recommended scope for each plugin. To use a different scope, change or remove the `--scope` flag.

The commands below run in a shell. To run one from inside Claude Code, type `!` before it, for example `! claude plugin install natelandau-git@natelandau-cc-plugin`. If you install a plugin from an open session, run `/reload-plugins` after.

1. Add the marketplace from GitHub:

    ```shell
    claude plugin marketplace add natelandau/cc-plugin
    ```

2. Install the two plugins for every project at user scope:

    ```shell
    claude plugin install natelandau-toolkit@natelandau-cc-plugin
    claude plugin install natelandau-git@natelandau-cc-plugin
    ```

3. Install the stack plugins that you use. For local scope, go to the directory of each repository that uses the stack, and run the line for that stack there. To enable a stack plugin in every project, remove `--scope local`.

    ```shell
    claude plugin install natelandau-htmx@natelandau-cc-plugin --scope local      # htmx
    claude plugin install natelandau-flask@natelandau-cc-plugin --scope local     # Flask
    claude plugin install natelandau-tortoise@natelandau-cc-plugin --scope local  # Tortoise ORM
    claude plugin install natelandau-nclutils@natelandau-cc-plugin --scope local  # nclutils package
    claude plugin install natelandau-zensical@natelandau-cc-plugin --scope local  # Zensical docs
    ```

4. Run `/plugin` in Claude Code and open the **Installed** tab. Make sure that each plugin shows the scope that you chose.

> **Note:** Project scope (`--scope project`) records the plugin in the committed `.claude/settings.json` and enables it for every collaborator. A collaborator who has not added this marketplace then gets a "not installed" error from Claude Code.

### Update

An update does not install plugins that are new to the marketplace. After you update, install each plugin from the steps above that `/plugin` does not show as installed.

```shell
claude plugin marketplace update natelandau-cc-plugin
claude plugin update natelandau-toolkit@natelandau-cc-plugin
claude plugin update natelandau-git@natelandau-cc-plugin
```

Each local-scope install keeps its own version, and the commands above do not update it. To update a local-scope plugin, go to the directory of each repository where you installed it, and run the command for that plugin there. For example, to update the htmx plugin:

```shell
claude plugin update natelandau-htmx@natelandau-cc-plugin --scope local
```

### Uninstall

Remove each plugin, then remove the marketplace. Remove a local-scope plugin from inside the repository where you installed it.

```shell
claude plugin uninstall natelandau-git@natelandau-cc-plugin
claude plugin uninstall natelandau-toolkit@natelandau-cc-plugin
claude plugin marketplace remove natelandau-cc-plugin
```

## Skills

A skill is a set of instructions that Claude reads before it does a task. Each skill in this marketplace starts in one of two ways:

- Auto: Claude starts the skill when your request matches the skill's description. You can also start it with its slash command.
- Manual: the skill starts only when you type its slash command. Its description does not use context until you run it.

The slash command includes the plugin name, for example `/natelandau-toolkit:refactor` or `/natelandau-git:pull-request`. The tables below show the short name.

### natelandau-toolkit

| Skill              | Starts | What it does                                                                                                                                                    |
| ------------------ | ------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `safe-refactoring` | Auto   | Keeps a refactor behavior-preserving, in any language.                                                                                                          |
| `technical-writer` | Auto   | Writes and reviews user-facing docs, such as READMEs, changelogs, and guides. Applies ASD-STE100 Simplified Technical English.                                  |
| `prompt-writer`    | Auto   | Writes and reviews text that agents read, such as skills, subagents, CLAUDE.md, and prompts. Keeps the text short.                                              |
| `/refactor`        | Manual | Reviews code for refactor opportunities with several subagents, rejects weak findings, and applies the safe ones with `--fix`. Use `--quick` for a single pass. |
| `/organize`        | Manual | Reviews the project's file and module structure and writes a prioritized reorganization plan. It does not move files.                                           |
| `/explain-diff`    | Manual | Explains a diff, branch, or PR as concepts and features, in an HTML page.                                                                                       |
| `/walkthrough`     | Manual | Captures screenshots and clips of a web, iOS, macOS, or Android UI, in a local HTML page.                                                                       |
| `/tufte-viz`       | Manual | Designs or critiques a data visualization with Edward Tufte's principles.                                                                                       |

### natelandau-git

The git skills work on your local repository. Only `/pull-request` pushes a branch, and `/cleanup-branch` deletes the remote branch only if you agree. The finishing steps of `/pull-request`, `/squash`, and `/fast-forward` run your linters and tests, and examine the docs for statements that the branch made incorrect.

| Skill              | Starts | What it does                                                                                                                             |
| ------------------ | ------ | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `/pull-request`    | Auto   | Commits open work, runs linters and tests, pushes the branch, and opens a PR. The PR title and first paragraph become the squash commit. |
| `/squash`          | Auto   | Merges a finished branch into `main` as one commit, then deletes the branch. You cannot undo this.                                       |
| `/fast-forward`    | Auto   | Regroups a finished branch into a few commits, fast-forwards local `main` to them, then deletes the branch. You cannot undo this.        |
| `/cleanup-branch`  | Auto   | After a PR merges on the remote, removes the local worktree and branch and updates `main`. Asks before it deletes unmerged work.         |
| `/regroup-commits` | Manual | Regroups the branch's commits into fewer reviewable commits. The resulting code does not change.                                         |
| `/gha`             | Manual | Finds the root cause of a GitHub Actions failure.                                                                                        |

These skills write commit messages to your own commit conventions. To enforce a format, add a commit message linter such as [committed](https://github.com/crate-ci/committed) to your repository's git hooks.

### Stack plugins

Each stack skill starts automatically wherever its plugin is enabled.

| Plugin                | Skill               | Covers                                                                                       |
| --------------------- | ------------------- | -------------------------------------------------------------------------------------------- |
| `natelandau-htmx`     | `htmx-expert`       | htmx attributes, HTML fragment responses, swaps, and hypermedia patterns.                    |
| `natelandau-flask`    | `flask-development` | Flask 3 applications with the application factory pattern and blueprints.                    |
| `natelandau-tortoise` | `tortoise-orm`      | Tortoise ORM v1 models, queries, relations, and migrations.                                  |
| `natelandau-nclutils` | `nclutils`          | Python code in projects that depend on the `nclutils` package.                               |
| `natelandau-zensical` | `zensical`          | Documentation sites built with Zensical: config, authoring extensions, plugins, search, blog, publishing. |

### Enable and disable skills

The skills in a plugin are enabled when you install the plugin. Claude Code's `skillOverrides` setting does not apply to plugin skills, so use one of these methods:

- To disable every skill in a plugin, run `/plugin disable` and select the plugin.
- To stop Claude from running one skill, add a deny rule for it to `permissions.deny` in your Claude Code settings:

    ```json
    {
      "permissions": {
        "deny": ["Skill(natelandau-toolkit:safe-refactoring)"]
      }
    }
    ```

- To keep a stack skill out of a repository, do not install its plugin there.

### Subagents

The skills start these subagents for part of their work. Each subagent runs in its own context and returns a short summary. You do not use them directly.

| Subagent             | Plugin               | Job                                                                       |
| -------------------- | -------------------- | ------------------------------------------------------------------------- |
| `test-runner`        | `natelandau-toolkit` | Runs the project's quality gates, or only the ones its caller names, and returns a pass or fail summary. |
| `review-finder`      | `natelandau-toolkit` | Examines code from one angle for `/refactor` and `/organize`.             |
| `review-verifier`    | `natelandau-toolkit` | Accepts or rejects each finding from `review-finder`, with a reason.      |
| `doc-drift-reviewer` | `natelandau-git`     | Finds docs that a branch made incorrect or incomplete.                    |

## Contributing

This is a personal project, but the internals are documented for anyone who forks it. See [CONTRIBUTING.md](CONTRIBUTING.md) for the repository layout, the checks, and how to add a component.

## License

Released under the [MIT License](LICENSE).

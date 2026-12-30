## v1.1.0 (2026-12-30)

### Feat

- **nclutils**: update skill to nclutils v5.0.0

### Refactor

- **toolkit**: make refactor and organize skills (#33)

## v1.0.0 (2026-12-30)

### BREAKING CHANGE

- the toolkit no longer blocks or approves
any tool call, and ignores natelandau-toolkit.toml. Use
permission rules to protect files and commands, and a commit
message linter such as committed to enforce a format.
- nothing in the toolkit now blocks edits,
commits, or merges on main, or destructive git commands. Use
permission rules or your git host's branch protection
instead. The [hooks.branch-protection] settings are ignored.

### Feat

- **toolkit**: remove all hooks (#31)
- **hooks**: remove the branch-protection hook (#30)

### Fix

- **hooks**: stop flagging text given to notes commands (#29)
- **branch-protection**: explain unresolved write targets (#28)

## v0.30.1 (2026-12-04)

### Fix

- **hooks**: judge sed, loop, and glob writes by target (#27)

## v0.30.0 (2026-12-03)

### Feat

- **toolkit**: add a setting for commands that read heredocs as data

### Fix

- **protect-secrets**: stop false blocks on unrelated text (#26)

## v0.29.1 (2026-11-22)

### Refactor

- tighten agent-facing text across all plugins

## v0.29.0 (2026-11-20)

### Feat

- **toolkit**: add a prompt-writer skill for agent-read text (#25)

## v0.28.4 (2026-11-18)

## v0.28.3 (2026-11-18)

### Fix

- **git**: check the local trunk before landing or opening a PR

### Refactor

- **toolkit**: tighten skill, command, and agent prose
- **git**: tighten branch workflow skill prose

## v0.28.2 (2026-11-13)

### Fix

- **git**: apply repo documentation rules before the default doc bar

## v0.28.1 (2026-10-26)

### Fix

- **git**: skip gates the agent just ran on unchanged files

## v0.28.0 (2026-10-26)

### Feat

- **plugins**: rename web-ui to htmx and drop the daisyui skill

## v0.27.1 (2026-10-26)

### Fix

- **plugins**: move tufte-viz into core as a user-only skill

## v0.27.0 (2026-10-26)

### Feat

- **plugins**: split into core, git, and per-stack plugins (#24)

## v0.26.1 (2026-10-25)

### Fix

- **cleanup-branch**: fast-forward the trunk despite local changes

## v0.26.0 (2026-10-25)

### Feat

- **branch-protection**: make protected branches configurable
- **cleanup-branch**: ask only about branches not confirmed merged
- **commit-message**: make commit and pr rules configurable (#23)

### Fix

- **branch-protection**: see past global git flags

### Refactor

- **hooks**: remove unused transcript helpers
- **skills**: write generated output to the user cache dir

## v0.25.3 (2026-10-15)

### Refactor

- **skills**: rename the pr skill to pull-request

## v0.25.2 (2026-10-12)

### Perf

- **skills**: avoid repeating the gate on an unchanged tree

## v0.25.1 (2026-10-06)

### Fix

- **skills**: summarize the work in commit subjects, not its results

## v0.25.0 (2026-10-05)

### Feat

- **walkthrough**: add a skill that shows the UI an agent built (#20)

### Fix

- **branch-protection**: judge each command by what it really writes (#21)

## v0.24.0 (2026-10-02)

### Feat

- **protect-remote**: let trusted hosts skip the remote prompt
- **skills**: add /cleanup-branch to tidy up after a merged PR

### Fix

- **branch-protection**: allow inline python -c and heredocs on main
- **skills**: stop /pr from reopening a branch whose PR already merged
- **hooks**: allow commit messages and PR text that name secret files (#19)

### Refactor

- **skills**: rename /cleanup-branch to /regroup-commits

## v0.23.0 (2026-09-30)

### Feat

- **skills**: write commit subjects as changelog headlines

## v0.22.0 (2026-09-15)

### Feat

- **skills**: let /pr, /squash, and /fast-forward trigger from plain requests

### Refactor

- **skills**: simplify the prose of every skill, agent, and command

## v0.21.3 (2026-09-04)

### Fix

- **use-uv**: only nudge for tools the project venv provides
- **branch-protection**: block inline interpreter programs on trunk (#18)

## v0.21.2 (2026-09-01)

### Fix

- **lint**: fix ty module resolution under ty 0.0.72+

## v0.21.1 (2026-09-01)

### Fix

- **toolkit**: resolve a command's own shell variables before matching (#17)

## v0.21.0 (2026-08-19)

### BREAKING CHANGE

- natelandau-recall is no longer published by the natelandau-cc-plugin marketplace. An existing install keeps working until it is uninstalled, but receives no further updates from here.

### Feat

- **recall**: remove the natelandau-recall plugin
- **toolkit**: exempt chosen directory trees from the branch guards
- **skills**: replace documentation-writer with technical-writer

## v0.20.0 (2026-07-28)

### Feat

- **confirm-recursive-rm**: prompt for recursive deletes by target

### Fix

- **skills**: improve PR bodies
- **protect-system**: catch a fatal rm target anywhere in the command
- **hooks**: stop a line break from hiding a destructive command

## v0.19.0 (2026-07-24)

### Feat

- **pr**: write PR title and description as the squash commit message
- **prune-comments**: add history rule and explicit scope support
- **toolkit**: prompt before commands that touch remote hosts
- **prune-comments**: add on-demand inline comment cleanup skil

## v0.18.0 (2026-07-08)

### Feat

- **explain-diff**: add skill for cross-cutting change explanations

## v0.17.1 (2026-07-08)

### Perf

- **recall**: cut recall-review and recall-backlog token cost

## v0.17.0 (2026-07-08)

### Feat

- **recall-review**: recommend promoting learnings to CLAUDE.md
- **zensical**: add Zensical documentation authoring skill
- **recall**: save the memory sweep's session for usage auditing

### Fix

- **branch-protection**: allow git restore --staged (unstage only)

## v0.16.0 (2026-06-29)

### Feat

- **branch-protection**: respect quoting and catch more writes

### Fix

- **recall**: stop the sweep from writing an unused MEMORY.md index
- **skills**: rename recall --fix flag to --clean

### Refactor

- **recall**: delete completed backlog items instead of marking them done

## v0.15.0 (2026-06-28)

### Feat

- **recall**: route misfiled deferred work from learnings to backlog

## v0.14.2 (2026-06-28)

### Fix

- ignore an ambient GIT_DIR when resolving git repos (#15)
- **hooks**: key branch protection off the target, not the cwd (#14)
- **hooks**: key branch protection off the target file's branch

### Refactor

- **recall**: slim session-start backlog to a triage pointer

## v0.14.1 (2026-06-27)

### Fix

- **build**: track recall plugin version with commitizen

## v0.14.0 (2026-06-27)

### Feat

- **recall**: backfill project memory from past session transcripts (#13)
- **recall**: hand off working context to the next session
- **recall**: add memory reviewer agents and backlog triage skill
- **recall**: capture fewer, higher-value project memories

### Refactor

- **hooks**: remove the stop-phrase guard Stop hook
- **recall**: drop architecture.md memory tier

## v0.13.0 (2026-06-27)

### Feat

- **recall**: add the natelandau-recall project-memory plugin (#12)
- **hooks**: exempt gitignored Bash writes on protected branches
- **hooks**: show each uv nudge once per session

### Fix

- **hooks**: close secret, branch-protection, and config bypasses (#10)

### Refactor

- **hooks**: make only stage dispatchers executable scripts
- **hooks**: simplify secret and system protection rule config
- **hooks**: consolidate shared logic into lib helpers (#9)
- **hooks**: one dispatcher per stage with per-stage plugin dirs (#8)

## v0.12.0 (2026-06-23)

### Feat

- **hooks**: catch deferred work before Claude ends a turn

## v0.11.0 (2026-06-22)

### Feat

- **skills**: add /fast-forward to land branches on the local trunk

### Fix

- **hooks**: block merge commits on protected branches

## v0.10.0 (2026-06-22)

### Feat

- **pr**: support any forge CLI (gh, tea, glab), not just gh
- **hooks**: let projects add their own rules to the safety hooks

## v0.9.0 (2026-06-21)

### Feat

- **skills**: add /cleanup-branch and run heavy steps via subagents
- **pr**: consolidate sprawling branches before opening a PR
- **hooks**: match rules against multiple tool inputs
- **pr**: use a repo's pull-request template when opening a PR

## v0.8.1 (2026-06-20)

### Fix

- **skills**: share branch-finishing prep between /pr and /squash
- **commands**: show plain-language confidence labels in review reports

### Refactor

- **squash**: land /squash without a commit-message approval pause

## v0.8.0 (2026-06-19)

### Feat

- **commands**: add /organize for project navigability review

## v0.7.0 (2026-06-19)

### Feat

- **commands**: add /refactor for safe refactoring in any language
- **skills**: add web accessibility (WCAG 2.2) skill
- **hooks**: protect linter and formatter configs from being weakened
- **hooks**: allow edits to gitignored files on protected branches
- **hooks**: route PreToolUse hooks through a configurable dispatcher (#7)

### Fix

- **hooks**: harden input handling against malformed payloads

## v0.6.1 (2026-06-19)

### Fix

- **skills**: add documentation review to pr and squash skills

## v0.6.0 (2026-06-16)

### Feat

- **skills**: add /pr command to open a pull request for a branch
- **skills**: add /squash command to land a branch as one commit

## v0.5.2 (2026-06-15)

### Fix

- **hooks**: fire stop-phrase guard on split messages and real dodges

## v0.5.1 (2026-06-14)

### Fix

- **skills**: allow model invocation

## v0.5.0 (2026-06-02)

### Feat

- **hooks**: enforce commit format on gh pr titles
- **skills**: add tufte visualization skill

## v0.4.1 (2026-05-12)

### Fix

- **skills**: update nclutils skill to v3.4.0
- **skills**: update nclutils skill

## v0.4.0 (2026-05-11)

### Feat

- **skill**: add nclutils skill
- **hooks**: add protect_system for destructive commands (#5)

### Refactor

- **hooks**: externalize rule data to sibling TOML files (#6)

## v0.3.1 (2026-05-10)

### Fix

- **skills**: remove skills that should be rules

## v0.3.0 (2026-05-10)

### Feat

- **skills**: remove beanie-odm
- **skills**: require manual invocation for niche skills

## v0.2.0 (2026-05-09)

### Feat

- **hooks**: enforce conventional commit format (#4)
- **hooks**: add protect_secrets, drop require_pr_checks
- distribute as marketplace (#2)
- add initial plugin scope

### Fix

- **tests**: isolate repos fixture from inherited GIT_* env vars
- **commands**: use argument-hint in create-prd frontmatter

# Regrouping a branch's history: shared procedure

Repackage a feature branch's commits into fewer, logically grouped, reviewable commits.
Files on disk end up byte-for-byte identical; only commit boundaries change.

The caller passes:

- `<base>`: the commit to regroup on. `<base>..HEAD` is repackaged; `<base>` is
  untouched.
- `<original-tip>`: a ref or SHA at the pre-rewrite tip, used to prove the tree is
  unchanged.

Do every step in order, then return to the caller.

Commit messages follow the commit conventions in your instructions and the repo's
tooling (committed, commitlint, commitizen, CONTRIBUTING). Step 3's `--no-verify`
commits skip the repo's commit-msg hook, so check every message after Step 2 and before
Step 3's reset. Write each one to a temp file outside the repo, because a file inside it
fails Step 4's status check. Then, for each file:

- Measure the line lengths with a command, even when a hook runs: `committed` ignores
  the last word of a line.
- Hook installed by prek or pre-commit: also run
  `prek run --stage commit-msg --commit-msg-filename <file>`, or
  `pre-commit run --hook-stage commit-msg --commit-msg-filename <file>`. After the
  reset, both refuse to run if the branch changed `.pre-commit-config.yaml`.

## Step 1: Decide whether regrouping helps

```bash
git log --oneline <base>..HEAD
```

No commit-count threshold; judge the log. If it already reads as a small set of
coherent commits, report that and return without rewriting. Regroup a sprawl: many tiny
edits, `wip` or `fixup` commits, back-and-forth corrections.

Also regroup a clean log that has:

- A message that breaks the commit conventions.
- A standalone doc commit documenting code changed on this branch. Step 2 folds it into
  that code's commit.

## Step 2: Decide the logical groups

Groups come from the diff, not the existing commit boundaries:

```bash
git diff <base>..HEAD
```

- One area or concern per commit.
- Docs ride with the code they document. A README, CHANGELOG, guide, or inline-doc
  change explaining code in this branch goes in that code's commit. Docs get their own
  commit only when they stand alone.
- Reading order: groundwork first (refactor, new helper, schema change), then the work
  built on it.
- Each message names what the commit does, to the conventions above.

Aim for a handful of commits split by area. If one file spans every concern, don't
force a split. Fewer honest commits beat many contrived ones.

## Step 3: Rebuild the history

Interactive rebase is unavailable, so soft-reset and re-commit by group. A soft reset
moves the branch ref and leaves tree and index untouched: nothing replays, no conflict
is possible. The only risk is a wrong grouping, which Step 4 catches.

```bash
git reset --soft <base>   # uncommit the branch's commits; tree untouched
git restore --staged .    # unstage so each group commits on its own

# per group, in reading order:
git add <paths for group>
git commit --no-verify -F <file>   # message already checked
```

`--no-verify` because each group is a deliberately incomplete slice (a helper without
its caller, code without its test): a lint or test hook fails on it and strands the
branch midway, and a formatter breaks Step 4's byte-identical check. Step 5 runs the
gate once on the finished tree.

Limits on `--no-verify`:

- Never `git rebase --no-verify`.
- Never on a whole-tree commit (a prep commit, a fix commit after Step 5).

## Step 4: Check the tree is unchanged

```bash
git diff <original-tip> HEAD --stat   # must be empty
git status --porcelain                # must be empty
```

Both empty: continue. Either non-empty means a group missed content, or files changed
during the rewrite. Roll back the commits and keep the files on disk:

```bash
git reset <original-tip>   # never --hard: it discards uncommitted work
git status --porcelain     # empty: the branch is exactly as it was
```

Report that the rewrite rolled back.

- Empty: before any retry, re-read the diff and fix the grouping.
- Not empty: the listed files hold work that `<original-tip>` lacks. Stop, list them,
  and let the user decide.

## Step 5: Run the full gate unless it just passed

Step 3 skipped per-commit hooks, so the finished tree needs one green lint and test
run. Skip a gate that already passed this conversation with no file changed since.
Dispatch `natelandau-toolkit:test-runner` for the gates that have not passed and tell
it which. If it is unavailable, discover the lint and test gates (prefer what CI runs)
and run them directly.

- Green: return to the caller.
- Red: never amend the group commits. Step 4 proved the tree is what the branch already
  had, so the failure predates the rewrite. Stop, report the failures, state that the
  regrouped history is sound, and let the caller or user decide: fix forward, or reset
  to `<original-tip>`.

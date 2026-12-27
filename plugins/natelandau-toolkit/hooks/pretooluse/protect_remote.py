"""PreToolUse hook: put a human in the loop for remote-host commands.

The goal is preventing destructive actions ON remote machines, not remote
access itself. A hook cannot judge whether an arbitrary remote command is
destructive (the payload is a quoted argument buried in ssh flags), so every
command that reaches a remote host routes to the interactive permission
prompt (`permissionDecision: "ask"`) and the user decides per invocation:

- ssh sessions and remote command execution.
- scp / sftp transfers (either direction).
- rsync with a remote endpoint (host:path, rsync://, or -e/--rsh); local
  rsync never prompts.
- ansible remote execution (ansible, ansible-playbook, ansible-console,
  ansible-pull), including `uv run` / `uvx` wrapped forms.

Deliberately not matched: local-only companions (ssh-keygen, ssh-add,
ssh-agent, ansible-vault, ansible-galaxy, ansible-doc, ansible-inventory,
ansible-config, ansible-lint) and ssh-copy-id (requires an interactive
password, so it cannot run unattended).

Under `permission_mode == "bypassPermissions"` a hook ask is not documented
to prompt, so the ask Decision also carries advisory `context` telling the
model destructive operations on remote hosts are forbidden: prompt if asks
are honored, run-with-warning if not. protect_system's exit-2 blocks fire in
every mode and win over an ask, so catastrophic substrings inside a remote
command (`ssh host 'rm -rf ~'`) stay hard-blocked.

Hosts listed in `trusted_remote_hosts` in the GLOBAL config run without a
prompt. Trust applies only when every clause that reaches a host is an ssh,
autossh, sftp, scp, or rsync launch `lib.remote_hosts` can read, every host
it names is trusted, and no ssh command run there reaches another host. It
never waives ansible (its hosts live in an inventory), a project rule, or a
block. The project config cannot set the list; see `lib.config`.

Built-in rules skip the heredoc text and arguments of a command in the global
`heredoc_data_commands` setting, and a commit or PR message read from a heredoc
on stdin, as in `git commit -F -` (see `lib.bash.drop_data_text`). Text that
`cat` or `tee` writes to a file is still matched, because a later command can
run that file without naming it. Project rules match the whole command.

Rule data lives in `protect_remote.rules.toml` next to this file; the
script loads it on every invocation. Edit that file to add, remove, or tune
a rule (per-rule `action` may be "ask" or "block").
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lib import bash, remote_hosts, rules
from lib.io import Decision

if TYPE_CHECKING:
    from lib.config import Config

ID = "protect-remote"
RULES_FILE = Path(__file__).parent / "protect_remote.rules.toml"
REMOTE_FIELDS = rules.BLOCK_RULE_FIELDS
OPTIONAL_FIELDS = frozenset({"action"})
# Built-in rules whose every match is a launch `lib.remote_hosts` can read the
# host out of, so a trusted host may waive them. ansible-remote is absent: its
# hosts come from an inventory, not the command line.
HOST_RULE_IDS = frozenset({"rsync-remote", "ssh-exec", "scp", "sftp"})

# Advisory fed to the model when bypassPermissions suppresses the prompt.
_BYPASS_CONTEXT = (
    "[protect-remote] Remote-host command with permission bypass active. "
    "If no permission prompt appeared, run it only if it is non-destructive "
    "on the remote host."
)


def evaluate(event: dict[str, Any], cfg: Config) -> Decision | None:
    """Return an ask (or block) Decision for a remote-host command, else None.

    Matches the shell text of the command against the built-in `[[rule]]` list,
    and the whole command against any additive per-project rules. Block-action
    rules are matched ahead of ask-action rules so a project
    `action = "block"` rule outranks a built-in ask for the same command,
    mirroring the dispatcher's deny-beats-ask precedence; all built-ins are
    asks, so this can only harden, never soften. An `action = "ask"` match
    routes to the permission prompt; under bypassPermissions the ask also
    carries the advisory context fallback. An `action = "block"` match
    (available to per-project rules) hard-blocks.
    """
    if event.get("tool_name") != "Bash":
        return None
    command: str = (event.get("tool_input") or {}).get("command", "")
    if not command:
        return None
    builtin_rules = rules.load_rules(
        RULES_FILE, "rule", required=REMOTE_FIELDS, optional=OPTIONAL_FIELDS
    )
    project_rules = rules.load_project_rules(
        RULES_FILE.name,
        "rule",
        required=REMOTE_FIELDS,
        optional=OPTIONAL_FIELDS,
        project_dir=cfg.project_dir,
    )
    sinks = bash.resolve_data_sinks(cfg.heredoc_data_commands)
    shell_text = bash.drop_data_text(command, extra_sinks=sinks, keep_copied=True)

    # Deny beats ask: check every block-action rule before any ask, so a
    # project hard-block is not shadowed by an earlier built-in ask.
    matched = _first_with_action(
        builtin_rules, action="block", text=shell_text
    ) or _first_with_action(project_rules, action="block", text=command)
    if matched is not None:
        return Decision.blocked(ID, f"'{matched.id}': {matched.reason}")
    project_match = _first_with_action(project_rules, action="ask", text=command)
    matched = _first_with_action(builtin_rules, action="ask", text=shell_text) or project_match
    trusted = remote_hosts.resolve(cfg.trusted_remote_hosts)
    ask_rules = tuple(rule for rule in (*builtin_rules, *project_rules) if rule.action == "ask")
    waivable = tuple(rule for rule in builtin_rules if rule.id in HOST_RULE_IDS)
    # A project rule can match text absent from `shell_text`, so the trust
    # check would not see it.
    if matched is None or (
        trusted
        and project_match is None
        and _reaches_only_trusted(shell_text, ask_rules, waivable=waivable, trusted=trusted)
    ):
        return None
    decision = Decision.ask_user(ID, f"'{matched.id}': {matched.reason}")
    if event.get("permission_mode") == "bypassPermissions":
        return replace(decision, context=_BYPASS_CONTEXT)
    return decision


def _first_with_action(
    candidates: tuple[rules.Rule, ...], *, action: str, text: str
) -> rules.Rule | None:
    """Return the first rule with `action` that matches the command text, else None."""
    return rules.first_match(
        tuple(rule for rule in candidates if rule.action == action),
        text=text,
        fields={"tool_name": "Bash", "command": text},
    )


def _reaches_only_trusted(
    command: str,
    ask_rules: tuple[rules.Rule, ...],
    *,
    waivable: tuple[rules.Rule, ...],
    trusted: remote_hosts.TrustedHosts,
) -> bool:
    """Return whether every remote launch in `command` reaches only trusted hosts.

    Judged clause by clause with the command's own literal assignments
    replayed, so `H=nas; ssh $H` reads as ssh to nas. A clause any non-host
    rule matches, or whose launch cannot be read, fails the whole command.
    `waivable` holds the built-in host rules, compared by value so that a
    project rule that reuses a built-in id is never waived.
    """
    if remote_hosts.REFUSED_ENV.search(command):
        return False
    seen_remote = False
    for clause in bash.resolve_assignments(command, include_pipes=True):
        fields = {"tool_name": "Bash", "command": clause}
        hits = [r for r in ask_rules if rules.rule_matches(r, text=clause, fields=fields)]
        if not hits:
            continue
        seen_remote = True
        if not all(rule in waivable for rule in hits):
            return False
        call = remote_hosts.parse_clause(clause)
        if call is None or not all(trusted.trusts(host) for host in call.hosts):
            return False
        hop_fields = {"tool_name": "Bash", "command": call.remote_command}
        if call.remote_command and rules.first_match(
            ask_rules, text=call.remote_command, fields=hop_fields
        ):
            return False
    # A rule that matched the whole command but no single clause spans a
    # clause boundary, so no one clause's hosts account for it.
    return seen_remote

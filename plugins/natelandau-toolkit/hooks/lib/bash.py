"""Shared Bash command-string tokenization for the Bash-matching hooks.

Several PreToolUse hooks need to split a command into independently-checkable
clauses before applying their rules. They previously each carried their own
split regex, which let the notion of a "clause" drift between hooks. This
module is the single seam, parameterized for the three operator sets the
hooks actually need: statements, statements plus pipes and background jobs,
and pipeline stages.

Splitting is quote-aware: a `&&`, `;`, `|`, or redirect `>` that lives inside
single or double quotes (an `awk 'c>=2'` program, an `echo "a && b"` literal)
is data, not shell syntax, so it must not split a clause or read as a redirect.
`mask_quoted` neutralizes those quoted spans while preserving every byte offset,
so the split regexes match only real operators yet the parts stay verbatim.

Alongside splitting, the module resolves the directory a clause acts on --
tracking a leading `cd <dir>` and a git clause's `-C <path>` -- so a hook can
judge each clause against the directory it actually touches instead of wherever
the shell happened to sit.

A hook also sees the command before the shell has expanded anything, so a path
routed through a variable (`S=/tmp/work; rm -rf "$S/out"`) reads as an opaque
token to every path-matching rule. `resolve_assignments` replays the plain
literal assignments a command makes to itself, so those rules judge the path
that will actually be touched.

Prose is the opposite problem: a commit message or PR body that mentions a
file reads, to a path-matching rule, like a command that touches it.
`scrub_message_args` removes that inert text so only executable shell remains.
"""

from __future__ import annotations

import re
import shlex
import sys
from dataclasses import dataclass
from functools import cache, partial
from itertools import accumulate
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from lib.paths import expand_user

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

# Sequence operators that end one statement and begin the next. A bare newline
# is one of them, so the lines of a multi-line script are separate clauses; a
# `\`-continued or quoted newline is already filler by then and never splits.
# Wrapped in surrounding whitespace so each split part arrives trimmed at the
# boundary. The lookbehind keeps the scan linear: without it, every offset inside
# a long run of spaces rescans the rest of the run.
_SEQUENCE_SPLIT = re.compile(r"(?:(?<!\s)\s+)?(?:&&|\|\||;|\n)\s*")

# Sequence operators plus a single pipe and a background `&`, so each pipeline
# stage and backgrounded command is its own clause.
_PIPELINE_SPLIT = re.compile(r"&&|\|\||[;|&\n]")

# Sequence operators, a pipe (`|` or `|&`), and a control `&` that backgrounds a
# command. The `&` of a redirect (`2>&1`, `>&2`, `&>file`) is not a separator:
# splitting there would cut a command's later flags (`curl url 2>&1 -o out`)
# away from its name. Nor is the `|` of a `>|` redirect.
_STAGE_SPLIT = re.compile(r"&&|\|\||\|&|[;\n]|(?<!>)\||(?<![<>&])&(?![>&])")

# A backslash before a newline continues the same command; the shell removes
# both before parsing. Only a *bare* newline separates statements.
_LINE_CONTINUATION = re.compile(r"\\\r?\n")

# Replaces every quoted or escaped character in mask_quoted's output. A letter
# (never a shell metacharacter or whitespace) so a masked span reads as inert
# word text: operator/redirect scans skip it while token boundaries are kept.
_MASK_FILL = "x"


def join_continuations(command: str) -> str:
    r"""Fold `\`-continued lines into one, the way the shell does before parsing.

    Call this on a command string before matching it, so a rule that scans
    within a single statement is not defeated by splitting the command across
    lines (`git push \<newline>--force`, `rm -rf \<newline>/etc`). Without
    it, every such pattern silently stops at the newline.

    A backslash-newline inside single quotes is literal rather than a
    continuation, so folding it is technically wrong there. It is folded
    anyway: the error direction is a guard matching text it otherwise would
    not, which fails safe, and the alternative is quote-tracking every rule.
    """
    return _LINE_CONTINUATION.sub(" ", command)


def mask_quoted(command: str) -> str:
    """Return command with quoted and escaped spans overwritten by a neutral filler.

    Single-quoted, double-quoted, and backslash-escaped characters are each
    replaced one-for-one with a filler letter, preserving the string's length
    and every byte offset. Scan this masked view for shell operators or
    redirects so a metacharacter that is really quoted data (`awk 'c>=2'`,
    `echo "a && b"`, `grep 'a>b'`) is never mistaken for syntax. Because offsets
    map 1:1 back to `command`, a match found on the masked view can be sliced
    straight out of the original string.

    Args:
        command: The Bash command string to mask.
    """
    return _mask_quoted_from(command, quote="")[0]


def _mask_quoted_from(command: str, quote: str) -> tuple[str, str]:
    """Mask `command` as `mask_quoted` does, starting inside `quote` if it is set.

    Return the masked text and the quote still open at its end, so a caller
    walking a command line by line carries quote state across the newlines.
    """
    out = list(command)
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if quote:
            out[i] = _MASK_FILL
            # Inside double quotes a backslash escapes the next char, so an
            # escaped quote does not close the string. Single quotes have no
            # escape mechanism, so only honor it inside double quotes.
            if quote == '"' and ch == "\\" and i + 1 < n:
                out[i + 1] = _MASK_FILL
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            # An unquoted backslash escapes the next char, making it literal.
            out[i] = _MASK_FILL
            out[i + 1] = _MASK_FILL
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            out[i] = _MASK_FILL
            i += 1
            continue
        i += 1
    return "".join(out), quote


# Suppression-context stack frames: True suppresses `>`/`<` (arithmetic or test),
# False scans them (command substitution / subshell). Innermost frame wins.
_Context = list[bool]

# Words after which the next word is a command: compound-command keywords and
# the pipeline prefixes `time` and `!`. A `[[` after one is the test keyword,
# not a literal argument; control operators are handled by the char check.
_COMMAND_POSITION_WORDS = frozenset(
    {"if", "then", "elif", "else", "while", "until", "do", "time", "!"}
)


def is_command_prefix(word: str) -> bool:
    """Return whether `word` precedes a clause's command rather than being it.

    Call it while walking to a clause's real command name: an environment
    assignment (`FOO=1`) or a compound-command keyword (`do`, `then`, `!`)
    is skipped, so `for x in a; do rm x` reads as `rm`.
    """
    return word in _COMMAND_POSITION_WORDS or _ENV_ASSIGN_WORD.match(word) is not None


def _at_command_position(masked: str, i: int) -> bool:
    """Return whether index `i` in `masked` starts a shell command.

    `[[` is the test keyword only in command position -- the start of the string,
    just after a control operator (`; & | ( { newline`), or after a reserved word
    like `if`/`while`. As a plain argument (`echo [[`) it is an ordinary word, and
    opening a test context there would mask a real redirect that follows it.
    """
    j = i - 1
    while j >= 0 and masked[j] in " \t":
        j -= 1
    if j < 0 or masked[j] in ";&|(){\n":
        return True
    k = j
    while k >= 0 and masked[k] not in " \t;&|(){\n":
        k -= 1
    return masked[k + 1 : j + 1] in _COMMAND_POSITION_WORDS


def _open_context_token(masked: str, i: int, stack: _Context) -> int:
    """Advance `stack` past a multi-char context token at `i`; return its width, else 0.

    `$((` and `((` open arithmetic (two parens -> two suppress frames, closed by
    the two `)` of `))`); a bare `((` is arithmetic only at top level or already
    inside arithmetic, else it is two subshells. `$(` opens a scanned command
    substitution. `[[`/`]]` open and close a test, but `[[` opens one only as a
    command-position keyword (so `echo [[ > f` keeps its real redirect visible).
    A return of 0 means `masked[i]` is a plain character.
    """
    if masked.startswith("$((", i):
        stack.extend((True, True))
        return 3
    two = masked[i : i + 2]
    if two == "((" and (not stack or stack[-1]):
        stack.extend((True, True))
        return 2
    if two == "$(":
        stack.append(False)
        return 2
    if (
        two == "[["
        and (i + 2 >= len(masked) or masked[i + 2] in " \t")
        and _at_command_position(masked, i)
    ):
        stack.append(True)
        return 2
    if two == "]]":
        if stack:
            stack.pop()
        return 2
    return 0


def mask_comparisons(masked: str) -> str:
    """Blank `>`/`<` that are comparison operators, not redirects.

    Inside an arithmetic `(( ))` / `$(( ))` or a `[[ ]]` test, `>` and `<`
    compare values; they never redirect. Pass an already quote-masked string
    (see `mask_quoted`) and they are overwritten with filler so a redirect scan
    skips them, fixing false positives like `[[ 5 > 3 ]]` and `(( a > b ))`.

    Crucially, command substitutions `$( )`, backtick substitutions, and plain
    subshells `( )` are SCAN regions, not suppressed: their bodies execute, so a
    `>` inside one is a real redirect and is left intact. Suppression follows the
    innermost context, so a `$( cat x > f )` nested inside `(( ))` still exposes
    its redirect -- a write can never be hidden by wrapping it in arithmetic.

    Args:
        masked: A command string already run through `mask_quoted`, so quoted
            parens and operators are filler and only real syntax is scanned.
    """
    out = list(masked)
    stack: _Context = []
    i = 0
    n = len(masked)
    while i < n:
        width = _open_context_token(masked, i, stack)
        if width:
            i += width
            continue
        ch = masked[i]
        if ch == "`":
            # Backtick command substitution toggles a scan context.
            if stack and stack[-1] is False:
                stack.pop()
            else:
                stack.append(False)
        elif ch == "(":
            # A lone paren is arithmetic grouping inside arithmetic, else a subshell.
            stack.append(bool(stack) and stack[-1])
        elif ch == ")" and stack:
            stack.pop()
        elif ch in "<>" and stack and stack[-1]:
            out[i] = _MASK_FILL
        i += 1
    return "".join(out)


# A pipe at the end of a line, with any comment or blank lines after it: the
# pipeline continues on the next line, so that newline ends no statement.
_PIPE_LINE_BREAK = re.compile(r"(?<!\|)\|&?(?:[ \t]*(?:#[^\n]*)?\n)+")


def _split_with_separators(
    command: str,
    pattern: re.Pattern[str],
    *,
    top_level_only: bool = False,
    keep_pipelines: bool = False,
) -> list[tuple[str, str]]:
    """Split `command` on `pattern`, pairing each clause with the operator ahead of it.

    The separator is what `split_clauses` throws away, and it is needed for two
    things: it is the only evidence of whether a clause is certain to run (a
    clause after `;` always executes, one after `&&` or `||` may not), and it
    is what rejoins the clauses into the original string. It is returned
    verbatim, surrounding whitespace included, so a caller that rebuilds the
    command changes nothing but the clauses themselves; strip it before
    comparing it to an operator. The first clause carries an empty separator.
    Operator positions are found on the quote-masked view so a metacharacter
    inside quotes never splits, while the clauses are sliced verbatim out of
    the original string. `keep_pipelines` stops a newline that follows a pipe
    from splitting.
    """
    # Blanking substitutions first keeps an operator inside `$( )`, backticks,
    # or `<( )` from splitting, and keeps a quote inside a heredoc there from
    # unbalancing the quote mask.
    masked = mask_quoted(blank_substitutions(command) if top_level_only else command)
    if keep_pipelines:
        masked = _PIPE_LINE_BREAK.sub(lambda m: _MASK_FILL * len(m.group()), masked)
    parts: list[tuple[str, str]] = []
    last = 0
    separator = ""
    for m in pattern.finditer(masked):
        parts.append((separator, command[last : m.start()]))
        separator = m.group()
        last = m.end()
    parts.append((separator, command[last:]))
    return parts


def split_clauses(command: str, *, include_pipes: bool = False) -> list[str]:
    """Split a Bash command into independently-checkable clauses.

    Use to apply a per-command rule to each part of a compound command in
    isolation, so an operator chain cannot smuggle a clause past a check.

    By default splits on the sequence operators `&&`, `||`, `;` (where one
    statement ends and the next begins). With `include_pipes=True` it also
    splits on a single `|` and a background `&`, so each pipeline stage and
    backgrounded command becomes its own clause -- needed when the leading
    executable of every stage matters, not just every statement.

    Splitting is quote-aware: an operator inside single or double quotes is
    data, not syntax, so it never splits (an `awk '... || ...'` program stays
    one clause). Split *points* are found on a quote-masked view, but the parts
    are sliced verbatim from the original (callers strip as needed); an
    operator-only or empty segment yields an empty-string clause, matching the
    `re.split` the masked scan mirrors.

    Args:
        command: The Bash command string to split.
        include_pipes: Also split on a single `|` and a background `&`, not
            just the sequence operators. Defaults to False.
    """
    pattern = _PIPELINE_SPLIT if include_pipes else _SEQUENCE_SPLIT
    return [clause for _, clause in _split_with_separators(command, pattern)]


# Statement separators: `&&`, `||`, `;`, a newline, and a control `&` that
# backgrounds the statement before it. The `&` of `2>&1`, `>&2`, `&>`, and `|&`
# is not one. The lookbehind keeps the scan linear, as in _SEQUENCE_SPLIT.
_STATEMENT_SPLIT = re.compile(r"(?:(?<!\s)\s+)?(?:&&|\|\||;|\n|(?<![<>&|])&(?![>&]))\s*")


def split_statements(command: str, *, join_pipelines: bool = False) -> list[tuple[str, str]]:
    """Split a Bash command into statements, each paired with the operator after it.

    Use to walk a command statement by statement when each statement's
    substitutions are judged on their own: a newline or `;` inside
    `MSG=$(cat <<'EOF' ...)` stays in its statement, so the substitution
    arrives whole. Splits on `&&`, `||`, `;`, newlines, and a control `&`.
    The operator after a statement is stripped of whitespace, and is empty for
    the last one; `&` there means the statement runs in the background, in a
    subshell of its own.

    Args:
        command: The Bash command string to split.
        join_pipelines: Keep a pipeline that breaks its line after `|` as one
            statement. A comment that ends in `|` also joins the next line, so
            leave it off when tracking `cd` from statement to statement.
            Defaults to False.
    """
    parts = _split_with_separators(
        command, _STATEMENT_SPLIT, top_level_only=True, keep_pipelines=join_pipelines
    )
    return [
        (clause, parts[i + 1][0].strip() if i + 1 < len(parts) else "")
        for i, (_, clause) in enumerate(parts)
    ]


def split_stages(command: str, *, top_level_only: bool = True) -> list[str]:
    """Split a Bash command into its pipeline stages across every statement.

    Use when a rule pairs a command name with one of its flags (`sed ... -i`),
    so the flag is read only from the stage that runs that command and a
    `grep -i` later in the pipeline is never credited to the `sed`. A `|&`
    pipe and a control `&` split, but unlike `split_clauses(include_pipes=True)`
    the `&` of a redirect (`2>&1`, `>&2`, `&>file`) does not, so it keeps a
    stage whole. Splitting is quote-aware, as in `split_clauses`.

    By default an operator inside a command or process substitution does not
    split, so in `git push o $(git branch | head -1) --force` the `--force`
    stays in the `git push` stage. Pass `top_level_only=False` to also split
    inside substitutions, which puts each nested command at the head of a
    stage of its own.

    Args:
        command: The Bash command string to split.
        top_level_only: Split only at operators outside every substitution.
            Defaults to True.
    """
    return [
        stage
        for _, stage in _split_with_separators(command, _STAGE_SPLIT, top_level_only=top_level_only)
    ]


# A shell variable reference, braced or bare. Positional and special parameters
# (`$1`, `$@`, `$?`) are deliberately unmatched: only a name a plain assignment
# could have set is ever resolvable.
_VAR_REF = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")

# The `NAME=` head of an assignment clause, with the optional `export` prefix.
_ASSIGNMENT_HEAD = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=")

# Separators after which a clause is certain to run. Behind `&&`, `||`, `|` or
# `&` a clause is conditional or concurrent, so an assignment there cannot be
# trusted: if it never runs the variable is empty, and a later command expands
# to a different target than the recorded value predicts.
_UNCONDITIONAL_SEPARATORS = frozenset({"", ";"})

# Separators that put the clause *before* them in a subshell: a pipeline stage
# and a backgrounded command each get their own shell, so a binding either one
# makes never reaches the clauses that follow (`S=/tmp/w & rm -rf $S/out`
# deletes `/out`, not `/tmp/w/out`). Only the pipeline split emits these.
_SUBSHELL_SEPARATORS = frozenset({"|", "&"})

# Characters substitution may add across the whole command. Resolution is
# iterative, so a chain of doubling assignments (`A=ab; B=$A$A; C=$B$B; ...`)
# grows exponentially and a few hundred bytes of command would otherwise take
# minutes. Past the budget every remaining reference is left as written, which
# is the verdict a caller reaches with no resolution at all.
_MAX_EXPANSION_CHARS = 64 * 1024

# Any `NAME=` or `NAME+=` in a clause, wherever it sits. A clause can rebind a
# name in a shape `_ASSIGNMENT_HEAD` does not read as an assignment -- an append
# (`S+=/x`), a keyword-prefixed or block-wrapped one (`local S=/x`, `{ S=/x; }`,
# `then S=/x`) -- and a binding that survived one of those would substitute a
# value the shell has already replaced. Over-matching is harmless: a name this
# finds is only ever forgotten.
#
# The name must start at a word boundary. Without the lookbehind the scan is
# quadratic -- every offset inside a long unbroken word (a base64 blob in an
# `echo`) restarts a greedy run to the end of it looking for an `=` that is not
# there -- so a command of a few tens of kB stalls the hook for tens of seconds.
_REBOUND_NAME = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\+?=")

# Builtins and keywords that write a name without an `=` beside it: a loop
# variable, `getopts`, `let`, and arithmetic (`(( S = 1 ))`). Their operands
# are not worth parsing precisely, so any name in such a clause is forgotten.
_NAME_WRITING_BUILTIN = re.compile(
    r"(?:^|[\s;&|(){])(?:unset|read|mapfile|readarray|getopts|for|select|let)(?![\w-])|\(\("
)
# `printf -v NAME` and `wait -p NAME` write a name only with that flag, so
# printing a variable does not forget it. Two separate searches keep the scan
# linear; a lookahead from each `printf` to its flag is quadratic on long lines.
_FLAG_WRITING_BUILTIN = re.compile(r"(?:^|[\s;&|(){])(?:printf|wait)(?![\w-])")
# The flag may sit in a cluster (`wait -np NAME`).
_NAME_WRITING_FLAG = re.compile(r"\s-[A-Za-z]*[vp]")

# Code the hook cannot read: an `eval` string, a sourced file, or a call to a
# function the command defines. Any of them may rebind any name, so the walk
# forgets every binding at an `eval`/`source`/`.`, and records none once a
# function is defined.
_CODE_RUNNING_BUILTIN = re.compile(r"(?:^|[\s;&|(){])(?:(?:eval|source)(?![\w-])|\.\s)")
_FUNCTION_DEFINITION = re.compile(
    r"(?:^|[\s;&|(){])(?:function\s+[^\s(){}]+|[A-Za-z_][\w.:-]*\s*\(\s*\))"
)

# Compound commands whose body may run zero or many times, or in a subshell,
# so an assignment inside one tells nothing about the value after it. Each
# closer maps to the openers it ends.
_COMPOUND_OPENERS = frozenset({"if", "while", "until", "for", "select", "case"})
_COMPOUND_CLOSERS: dict[str, frozenset[str]] = {
    "fi": frozenset({"if"}),
    "done": frozenset({"while", "until", "for", "select"}),
    "esac": frozenset({"case"}),
}
_COMPOUND_TOKEN = re.compile(r"[()]|[|&]+|[^\s()|&]+")

_BARE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# A value that is itself the home directory, in a spelling a rule can read.
# `$HOME` is otherwise rejected for carrying a `$`, which would hide the one
# variable whose deletion is catastrophic behind an alias (`H=$HOME; rm -rf
# "$H"`). Substituting it forward keeps the reference a rule already matches.
_HOME_ROOTED = re.compile(r"""(?:~|\$\{?HOME\}?)(?:/[^\s$`;&|<>()'"]*)?""")


def _expand_refs(text: str, values: dict[str, str]) -> str:
    """Substitute `$NAME`/`${NAME}` in `text` from `values`, leaving unknowns as written.

    Quote-aware in the one direction that matters: inside single quotes a `$` is
    literal, so a reference there is left alone rather than resolved to a path
    the shell would never reach. An unknown name is also left as written, which
    keeps it unresolvable to every caller downstream.
    """
    out: list[str] = []
    i = 0
    n = len(text)
    quote = ""
    while i < n:
        ch = text[i]
        if quote == "'":
            out.append(ch)
            if ch == "'":
                quote = ""
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            # Outside single quotes a backslash escapes the next character, so
            # `\$S` is a literal dollar sign and not a reference.
            out.append(text[i : i + 2])
            i += 2
            continue
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        if ch == "$":
            m = _VAR_REF.match(text, i)
            if m and (name := m.group(1) or m.group(2)) in values:
                out.append(values[name])
                i = m.end()
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _literal_word(text: str) -> str | None:
    """Return `text` as one unquoted shell word, or None when it is not literally one.

    None means "do not record this value": the text is several words (an
    environment prefix like `FOO=bar cmd arg`), is unparsable, or carries shell
    syntax this module cannot evaluate or safely substitute (`$(mktemp -d)`, a
    backtick, an unresolved name, an operator). An empty string is a real value
    -- `S=` sets S to empty.
    """
    try:
        words = shlex.split(text)
    except ValueError:
        return None
    if len(words) > 1:
        return None
    word = words[0] if words else ""
    if _HOME_ROOTED.fullmatch(word):
        return word
    # A value is substituted into a later clause that is then re-tokenized, so
    # one carrying shell syntax would be re-read as syntax rather than as the
    # path it stands for.
    return None if any(char in word for char in "$`;&|<>()\n'\"") else word


def _rebound_names(clause: str) -> set[str]:
    """Return every name `clause` might bind, in any spelling this pass cannot evaluate.

    Scanned on the quote-masked view so an `=` inside a quoted argument
    (`git commit -m 'a=b'`) is data, not an assignment.
    """
    masked = mask_quoted(clause)
    names = {m.group(1) for m in _REBOUND_NAME.finditer(masked)}
    if _NAME_WRITING_BUILTIN.search(masked) or (
        _FLAG_WRITING_BUILTIN.search(masked) and _NAME_WRITING_FLAG.search(masked)
    ):
        names.update(m.group() for m in _BARE_NAME.finditer(masked))
    return names


def _track_compound_commands(clause: str, open_commands: list[str]) -> None:
    """Push the compound commands `clause` opens onto `open_commands`; pop those it closes.

    Call it once per clause, in order, so an assignment is recorded only when
    no `if`/loop/`case` body or subshell is open around it. A keyword counts
    only at command position, so `echo done` closes nothing, and the
    parentheses of a `case` pattern open no subshell.
    """
    at_command = True
    for word in _COMPOUND_TOKEN.findall(mask_quoted(blank_substitutions(clause))):
        top = open_commands[-1] if open_commands else ""
        if word in ("(", ")"):
            if top != "case":
                if word == "(":
                    open_commands.append(word)
                elif top == "(":
                    open_commands.pop()
            at_command = word == "("
        elif word[0] in "|&":
            at_command = True
        elif at_command and word in _COMPOUND_OPENERS:
            open_commands.append(word)
            at_command = word in ("if", "while", "until")
        elif at_command and word in _COMPOUND_CLOSERS:
            if top in _COMPOUND_CLOSERS[word]:
                open_commands.pop()
            at_command = False
        else:
            at_command = word == "{" or is_command_prefix(word)


def binds_name(command: str, name: str) -> bool:
    """Return whether `command` anywhere binds the shell variable `name`.

    A rule that trusts a reference by its spelling rather than by its value
    (`$TMPDIR/...` as a temp path) must stop trusting it once the command
    rebinds the name, since every later reference then means something else.

    Asked one clause at a time. A clause running `unset`/`read` gives up on
    naming its operands and counts every word in it as bound, so scanning the
    whole command at once would let an `unset` in one clause claim a name that
    only ever appears in another.
    """
    return any(
        name in _rebound_names(clause) for clause in split_clauses(command, include_pipes=True)
    )


def _resolved_parts(command: str, pattern: re.Pattern[str]) -> list[tuple[str, str]]:
    """Split `command` on `pattern`, replaying the literal assignments it makes to itself.

    The shared walk behind `resolve_assignments` and `resolve_command`: it
    carries the value map forward across clauses and returns each clause with
    its references substituted, still paired with its verbatim separator.

    A binding is carried forward only when the clause that makes it is both
    certain to run (the separator ahead of it) and running in this shell rather
    than a subshell (the separator behind it), and only while the command's
    total expansion stays inside `_MAX_EXPANSION_CHARS`.
    """
    values: dict[str, str] = {}
    parts: list[tuple[str, str]] = []
    split = _split_with_separators(command, pattern)
    budget = _MAX_EXPANSION_CHARS
    open_commands: list[str] = []
    function_defined = False
    for position, (separator, clause) in enumerate(split):
        expanded = _expand_refs(clause, values) if values else clause
        budget -= len(expanded) - len(clause)
        if budget < 0:
            values.clear()
            expanded = clause
        parts.append((separator, expanded))
        trailing = split[position + 1][0].strip() if position + 1 < len(split) else ""
        nested = bool(open_commands)
        _track_compound_commands(expanded, open_commands)
        masked = mask_quoted(expanded)
        function_defined = function_defined or _FUNCTION_DEFINITION.search(masked) is not None
        recorded: tuple[str, str] | None = None
        if (
            not nested
            and not function_defined
            and (m := _ASSIGNMENT_HEAD.match(expanded))
            and separator.strip() in _UNCONDITIONAL_SEPARATORS
            and trailing not in _SUBSHELL_SEPARATORS
        ):
            value = _literal_word(expanded[m.end() :])
            if value is not None:
                recorded = (m.group(1), value)
        # Forget first, then record: every other spelling of a binding drops the
        # name, so only the value this pass evaluated itself survives the clause.
        if function_defined or _CODE_RUNNING_BUILTIN.search(masked):
            values.clear()
        elif values:
            for name in _rebound_names(expanded):
                values.pop(name, None)
        if recorded:
            values[recorded[0]] = recorded[1]
    return parts


def resolve_assignments(command: str, *, include_pipes: bool = False) -> list[str]:
    """Split `command` into clauses, resolving variables assigned earlier in it.

    Same clauses as `split_clauses`, except that a `$NAME` a preceding clause
    set to a literal value is replaced by that value. A hook sees the command
    before the shell expands anything, so an otherwise inert detour through a
    variable (`S=/tmp/work; rm -rf "$S/out"`) hides the real target from every
    path-matching rule.

    Resolution is deliberately narrow, and every case it declines to resolve
    leaves the reference as written, which reads as an unknown path to the
    caller:

    - Only a clause that is nothing but `NAME=<single literal word>` records a
      value. A value carrying a command substitution, a backtick, or a name
      this pass could not itself resolve records nothing.
    - Only an unconditionally reached assignment (start of the command, or
      after `;` or a newline) is trusted. One behind `&&`/`||` may never run,
      and one followed by `|` or `&` runs in a subshell whose binding the rest
      of the command never sees.
    - A clause that binds a name in any other way *forgets* whatever that name
      held -- an unrecordable value, an append (`S+=/x`), a keyword-prefixed or
      block-wrapped assignment (`local S=/x`), an `unset`/`read`. A stale
      binding can never outlive the clause that replaced it.
    - An assignment inside an `if`/loop/`case` body or a subshell records
      nothing, since it may not run or may not reach the rest of the command.
      An `eval` or `source` forgets every binding, and once the command
      defines a function nothing more is recorded.

    Args:
        command: The Bash command string to split and resolve.
        include_pipes: Also split on a single `|` and a background `&`, as in
            `split_clauses`. Defaults to False.
    """
    pattern = _PIPELINE_SPLIT if include_pipes else _SEQUENCE_SPLIT
    return [clause for _, clause in _resolved_parts(command, pattern)]


def resolve_command(command: str) -> str:
    """Return `command` with its own literal assignments replayed, otherwise verbatim.

    The whole-command counterpart to `resolve_assignments`, for a rule that
    matches across clause boundaries (a remote script piped into a shell) and
    so cannot be handed one clause at a time. Only the resolved references
    differ from the input; every operator, quote and run of whitespace is
    preserved, so a pattern written against real command text still matches.
    """
    if "=" not in command:
        return command  # nothing can be bound, so nothing can be resolved
    return "".join(
        separator + clause for separator, clause in _resolved_parts(command, _SEQUENCE_SPLIT)
    )


# Pulls the `-C <path>` target out of a git clause, so an op is judged against
# the repo it names rather than the shell's cwd. Tolerates the leading
# per-invocation `-c <key=val>` options that may precede `-C`.
_GIT_C_DIR_RE = re.compile(r"\bgit\s+(?:-c\s+\S+\s+)*-C\s+(\S+)")

# A leading `cd <dir>` clause, so an effective cwd can be tracked across
# `cd <dir> && ...`.
_CD_RE = re.compile(r"^\s*cd\s+(\S+)")


def strip_quotes(token: str) -> str:
    """Strip surrounding single/double quotes from a path token captured from a command.

    Command-extracted paths (`git -C '/repo'`, `rm "/repo/f"`) keep their shell
    quotes; without stripping them a path lookup would miss and the caller's
    guard would not see the real target. Paths containing spaces are not
    recovered (the capture regexes stop at the first space); those are a known gap.
    """
    return token.strip("'\"")


def resolve_against(path: str, cwd: str) -> str:
    """Resolve a command-extracted `path` to an absolute string against `cwd` (absolute as-is).

    A leading `~` is expanded first: the hook sees the command before the shell
    has done it, so `~/repo` joined onto `cwd` would name a directory that does
    not exist and every branch or containment lookup on it would come back
    empty.
    """
    expanded = expand_user(strip_quotes(path))
    if expanded.is_absolute():
        return str(expanded)
    return str(Path(cwd) / expanded) if cwd else str(expanded)


def cd_target(clause: str, cwd: str) -> str | None:
    """Return the dir a leading `cd <dir>` clause moves to (resolved against cwd), or None."""
    m = _CD_RE.match(clause)
    return resolve_against(m.group(1), cwd) if m else None


def git_clause_dir(clause: str, cwd: str) -> str:
    """Return the repo dir a git clause operates on, honoring `git -C <path>`.

    Falls back to `cwd` when no `-C` is present, so the op is judged against the
    repo it actually touches rather than wherever git was invoked from.
    """
    m = _GIT_C_DIR_RE.search(clause)
    return resolve_against(m.group(1), cwd) if m else cwd


# A `git commit`/`git tag` or `gh pr|issue|release` clause: commands whose
# flags carry prose (a commit message, a PR title or body) rather than paths.
# Leading `VAR=val` assignments and git's `-c`/`-C` options are allowed.
_MESSAGE_CMD_RE = re.compile(
    r"\s*(?:\w+=\S*\s+)*"
    r"(?:(?P<git>git(?:\s+-[cC]\s+\S+)*\s+(?:commit|tag))|gh\s+(?:pr|issue|release))\b"
)

# A flag value: a `"$(cat <<'TAG' ... TAG)"` heredoc (tried first, because its
# body may hold quotes that would end a plain double-quoted match early), a
# double-quoted string, or a single-quoted string.
_MESSAGE_VALUE = (
    r"(?P<val>"
    r"\"\$\(\s*cat\s*<<-?[ \t]*(?P<hq>['\"\\]?)(?P<tag>\w+)['\"]?[ \t]*\n"
    r"(?P<hbody>.*?)\n[ \t]*(?P=tag)[ \t]*\n?\s*\)\""
    r"|\"(?P<dq>(?:\\.|[^\"\\])*)\""
    r"|'[^']*'"
    r")"
)
_MESSAGE_VALUE_RE = re.compile(_MESSAGE_VALUE, re.DOTALL)

# `-[a-zA-Z]*m` covers bundled short flags (`-am`); the empty `\s*` covers a
# value glued to its flag (`-m"msg"`).
_GIT_MESSAGE_ARG_RE = re.compile(
    r"(?<!\S)(?:-[a-zA-Z]*m|--message)(?:=|\s*)" + _MESSAGE_VALUE, re.DOTALL
)
_GH_MESSAGE_ARG_RE = re.compile(
    r"(?<!\S)(?:-[tb]|--(?:title|body|subject|notes))(?:=|\s*)" + _MESSAGE_VALUE, re.DOTALL
)

# A heredoc operator; the lookarounds exclude a `<<<` here-string.
_HEREDOC_OP_RE = re.compile(r"(?<!<)<<(?P<dash>-?)(?!<)[ \t]*(?P<q>['\"\\]?)(?P<tag>\w+)['\"]?")

# Any heredoc operator, even one whose delimiter _HEREDOC_OP_RE cannot read.
_HEREDOC_MARK_RE = re.compile(r"(?<!<)<<(?!<)")

# Command substitution, the only way text in a message can run a command.
_SUBSTITUTION_RE = re.compile(r"\$\(|`")

_MESSAGE_CLAUSE_SPLIT = re.compile(r"&&|\|\||[;|&\n]")
# The start of a comment, on a quote-masked view. A comment's apostrophes and
# trailing backslash mean nothing to the shell.
_COMMENT_RE = re.compile(r"(?:^|[\s;&|()])#")
# A backtick opens a substitution whose command consumes a heredoc on its own.
_LINE_CLAUSE_SPLIT = re.compile(r"&&|\|\||[;|&(`]")

# Unquoted syntax that runs a nested command inside a message clause.
_NESTED_COMMAND_RE = re.compile(r"\$\(|[<>]\(|`")


def _heredoc_is_inert(quoted_tag: str, body: str) -> bool:
    """Return whether a heredoc body is plain text the shell never executes.

    A quoted delimiter disables expansion entirely; an unquoted one still runs
    any `$(...)` or backtick substitution in the body.
    """
    return bool(quoted_tag) or not _SUBSTITUTION_RE.search(body)


def _blank_message_heredocs(command: str) -> str:
    """Return `command` with each `"$(cat <<TAG ... TAG)"` value overwritten by spaces.

    Newlines are kept so the result splits into the same lines as `command`.
    The body of such a value is not shell-quoted, so its apostrophes would
    otherwise flip the quote state of every line after it.
    """
    out = command
    for m in _MESSAGE_VALUE_RE.finditer(command):
        if m.group("tag") is not None:
            blank = re.sub(r"[^\n]", " ", m.group(0))
            out = out[: m.start()] + blank + out[m.end() :]
    return out


class _Heredoc(NamedTuple):
    """One heredoc as `_rewrite_heredocs` sees it.

    The opening line is the whole logical line: earlier lines that a trailing
    backslash or an open quote joins to it come first. `consumer` is that raw
    line from the command that reads the heredoc onward; `masked_line` is all
    of it, quote-masked; `op_end` is where the heredoc operator ends in it; `rest` is the command
    text after the delimiter line. `in_subshell` is whether a `(` or backtick
    is still open at the operator; `in_compound` is whether a `{`, `do`,
    `then`, or `case` comes before it.
    """

    consumer: str
    masked_line: str
    head_separator: str
    op_end: int
    quoted_tag: str
    body: str
    rest: str
    in_subshell: bool
    in_compound: bool


def _scrub_stdin_heredocs(command: str) -> str:
    """Drop inert heredoc bodies fed to a git/gh message command's stdin.

    Handles `git commit -F - <<'EOF'` and `gh pr create --body-file - <<'EOF'`.
    """
    return _rewrite_heredocs(
        command,
        lambda h: (
            []
            if _MESSAGE_CMD_RE.match(h.consumer) and _heredoc_is_inert(h.quoted_tag, h.body)
            else None
        ),
    )


# Commands that read a heredoc as data: they copy it, or run it as a program in
# a language other than shell. Any other consumer may run its stdin as shell
# (`sh`, `su`, `sudo -s`, `script`, `exec 3<<`, `$SHELL`), so its body is kept
# and judged.
_COPY_SINKS = frozenset({"cat", "tee"})
_INTERPRETER_SINKS = frozenset({"node", "ruby", "perl"})
# Words whose real executable is the next non-flag word (`sudo rm`, `nice sh`).
COMMAND_LAUNCHERS = frozenset(
    {"sudo", "doas", "env", "command", "builtin", "exec", "nice", "nohup", "time"}
)
# Commands that run their stdin, or a command they are given, as shell. A
# configured data sink naming one is dropped, so no setting can waive the
# judging of a heredoc that runs. Launchers that take an operand before the
# command (`timeout 5 bash`) belong here too, though not in COMMAND_LAUNCHERS.
_SHELL_RUNNERS = COMMAND_LAUNCHERS | {
    "sh", "bash", "rbash", "zsh", "dash", "ash", "ksh", "mksh", "oksh", "yash",
    "posh", "fish", "csh", "tcsh", "nu", "pwsh", "elvish", "xonsh", "busybox",
    "su", "runuser", "pkexec", "sg", "newgrp", "eval", "xargs", "parallel",
    "script", "ssh", "at", "batch", "crontab", "timeout", "stdbuf", "setsid",
    "chroot", "flock", "caffeinate", "arch", "ionice", "chrt", "taskset",
    "unbuffer", "watch", "nsenter", "unshare", "systemd-run", "sandbox-exec",
}  # fmt: skip
# Commands that only filter or copy their input. `awk` and `sed` are absent
# because their programs can run a line of input as a command.
_TEXT_FILTERS = _COPY_SINKS | {
    "head", "tail", "grep", "egrep", "fgrep", "rg", "sort", "uniq", "wc", "cut", "tr",
    "jq", "yq", "less", "more", "column", "fold", "fmt", "nl", "tac", "rev",
}  # fmt: skip
# A version suffix on a shell's name (`bash5.2`, `zsh-5.9`). The lookbehind keeps
# the scan linear on a long run of digits.
_VERSION_SUFFIX_RE = re.compile(r"(?<![\d.])-?[\d.]+$")
_PYTHON_RE = re.compile(r"^python\d*(?:\.\d+)?$")
# Launchers allowed in front of a data sink, when given no flags of their own.
_SINK_LAUNCHERS = frozenset({"sudo", "env"})
# Syntax after a heredoc operator that sends the body, or the command's output,
# somewhere other than a plain sink: a pipe, a list, a background job, a
# subshell, or a substitution.
_SINK_TAIL_FORBIDDEN = re.compile(r"[|;&()`]")
_FD_DUP_RE = re.compile(r"\d*[<>]&\d*-?|&>>?")
_COMPOUND_OPEN_RE = re.compile(r"(?<!\S)(?:\{|do|then|case)(?!\S)")
# The close of a compound command whose output is piped or redirected, which
# sends on what a `cat` inside it prints (`done | sh`, `} > s.sh`).
_COMPOUND_OUTPUT_RE = re.compile(
    r"(?:^|;)[ \t]*(?:\}|done|fi|esac)(?![\w-])[^;&|>\n]*(?:\|(?!\|)|&?>)", re.MULTILINE
)
# The close of a subshell whose output is piped or redirected (`(a; b) | sh`).
_SUBSHELL_OUTPUT_RE = re.compile(r"\)[^;&|>\n)]*(?:\|(?!\|)|&?>)")
# An `exec` that redirects the output of every later command.
_EXEC_REDIRECT_RE = re.compile(r"(?:^|[\s;&|(){])exec\s+\d*&?>")
# A redirect that sends output to no file.
_DISCARDING_REDIRECT_RE = re.compile(r"&?>>?[ \t]*/dev/null(?![\w./-])|>&\d")
_LOOP_RE = re.compile(r"(?:^|[\s;&|(){])(?:for|while|until|select)\s")
# A `${ cmd; }` or `${| cmd; }` substitution, which `_substitution_spans` does not read.
_BRACE_SUBSTITUTION_RE = re.compile(r"\$\{(?:[\s|]|$)")


def _sink_head_index(words: Sequence[str]) -> int | None:
    """Return the index of the command name in `words`, past env assignments and a bare launcher."""
    i = 0
    while i < len(words) and is_command_prefix(words[i]):
        i += 1
    if i < len(words) and words[i] in _SINK_LAUNCHERS:
        i += 1
        if i < len(words) and words[i].startswith("-"):
            return None
    if i + 1 < len(words) and words[i] == "uv" and words[i + 1] == "run":
        i += 2
    return i if i < len(words) else None


def _sink_head(consumer_masked: str) -> str:
    """Return the command name of a clause, or an empty string when it names none."""
    words = consumer_masked.split()
    index = _sink_head_index(words)
    return "" if index is None else words[index]


@dataclass(frozen=True, slots=True)
class DataSinks:
    """Configured commands whose heredoc and arguments are data, from `resolve_data_sinks`.

    Each entry is a bare command name, matched against a bare command word, or
    an absolute path, matched exactly. So a `notes` entry never covers a
    `./notes` or `/tmp/notes` script that happens to share the name.
    """

    commands: frozenset[str] = frozenset()


def resolve_data_sinks(configured: Sequence[str]) -> DataSinks:
    """Return the usable `heredoc_data_commands` entries, warning about each one dropped.

    Resolve once per hook run and pass the result to `drop_data_heredocs` or
    `drop_data_text`. An entry is dropped when it cannot name one command
    (empty, holding a space, a relative path, a `..` segment) or names a shell
    or launcher, because listing a command that runs its input would let every heredoc it reads
    write unjudged.

    Args:
        configured: The raw `heredoc_data_commands` entries from the config.

    Returns:
        DataSinks: The entries kept.
    """
    return _resolve_data_sinks(tuple(configured))


# Cached so that two hooks in one dispatcher run print each warning once.
@cache
def _resolve_data_sinks(configured: tuple[str, ...]) -> DataSinks:
    """Return the usable entries of `configured`, as `resolve_data_sinks` describes."""
    kept: set[str] = set()
    for raw in configured:
        entry = raw.strip()
        name = entry.rsplit("/", 1)[-1]
        if (
            not name
            or any(c.isspace() for c in entry)
            or ("/" in entry and not entry.startswith("/"))
            or ".." in entry.split("/")
        ):
            reason = "expected one command name or an absolute path"
        elif _runs_shell(name):
            reason = "it names a shell or launcher, which runs its input as commands"
        else:
            kept.add(entry)
            continue
        print(  # noqa: T201
            f"natelandau-toolkit: ignoring heredoc_data_commands entry {raw!r}: {reason}",
            file=sys.stderr,
        )
    return DataSinks(frozenset(kept))


# An output redirect operator (`>`, `2>>`, `>|`, `>&`, `&>`, `<>`) and its target,
# on a quote-masked view. The target may be glued on or a separate word.
_OUTPUT_REDIRECT_RE = re.compile(r"(?:<>|&>>?|>>?[|&]?)\s*(?P<target>[^\s<>|;&()]+)")
_FD_TARGET_RE = re.compile(r"\d+-?|-")


def _redirect_targets(text: str) -> list[str]:
    """Return the files that the output redirects in `text` write, as written."""
    masked = mask_quoted(blank_substitutions(text))
    return [
        text[m.start("target") : m.end("target")]
        for m in _OUTPUT_REDIRECT_RE.finditer(masked)
        if not _FD_TARGET_RE.fullmatch(m.group("target"))
    ]


_ENV_ASSIGN_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _enclosing_output_may_run(h: _Heredoc) -> bool:
    """Return whether a construct opened on another line can pass on the consumer's output."""
    return h.in_subshell or (h.in_compound and _COMPOUND_OUTPUT_RE.search(h.rest) is not None)


def _output_may_run(h: _Heredoc) -> bool:
    """Return whether the heredoc's own line can pass its consumer's output to a command."""
    if h.head_separator in ("(", "`"):
        return True
    tail = _FD_DUP_RE.sub(" ", h.masked_line[h.op_end :])
    return _SINK_TAIL_FORBIDDEN.search(tail) is not None


def _runs_shell(command_word: str) -> bool:
    """Return whether a command, by name or path, runs its input or arguments as shell."""
    name = command_word.rsplit("/", 1)[-1]
    return _VERSION_SUFFIX_RE.sub("", name) in _SHELL_RUNNERS


# A redirect operator glued to the front of a word, with the descriptor it copies.
_GLUED_REDIRECT_RE = re.compile(r"^\d*[<>|&]+(?:\d+$)?")


def _names_written_file(written: Sequence[str], *, rest: str) -> bool:
    """Return whether `rest` mentions one of the `written` files, by name."""
    for word in written:
        path = strip_quotes(_GLUED_REDIRECT_RE.sub("", word))
        if path == "/dev/null":
            continue
        name = Path(path).name
        # The substring test skips a regex compile and scan for most names.
        if name and name in rest and re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", rest):
            return True
    return False


def _is_interpreter(head: str) -> bool:
    """Return whether a command name is a non-shell interpreter that runs its stdin."""
    return head in _INTERPRETER_SINKS or _PYTHON_RE.match(head) is not None


def _consumer_word(h: _Heredoc) -> str:
    """Return the command word that reads a heredoc, as written."""
    return _sink_head(h.masked_line[len(h.masked_line) - len(h.consumer) :])


def _is_data_heredoc(
    h: _Heredoc, *, extra_sinks: DataSinks, keep_runnable: bool, keep_copied: bool
) -> bool:
    """Return whether the shell hands this heredoc's body to a command that reads it as data."""
    if _MESSAGE_CMD_RE.match(h.consumer):
        return True
    # Kept text holding an apostrophe unbalances the quote mask of everything
    # after it, so only a caller that asks keeps a body for its surroundings.
    if _output_may_run(h) or (keep_runnable and _enclosing_output_may_run(h)):
        return False
    command_word = _consumer_word(h)
    head = command_word.rsplit("/", 1)[-1]
    runs_program = _is_interpreter(head)
    # Listing an interpreter as a data sink must not hide the program it runs.
    if runs_program and keep_runnable:
        return False
    if keep_copied and head in _COPY_SINKS:
        return False
    builtin_sink = head in _COPY_SINKS or runs_program
    if not builtin_sink and command_word not in extra_sinks.commands:
        return False
    # A file the heredoc writes and a later line runs (`bash /tmp/s.sh`) makes
    # the body a script, so any later mention of a written name keeps it. A
    # configured CLI's arguments are subcommands and options, not files, so
    # only its redirects count as files it writes.
    args = h.consumer.split()[1:]
    written = _redirect_targets(h.consumer)
    if builtin_sink:
        written.extend(w for w in args if "<<" not in w and not w.startswith("-"))
    return not _names_written_file(written, rest=h.rest)


def substitution_bodies(command: str, *, quotes_are_literal: bool = False) -> list[str]:
    """Return the body of each top-level command or process substitution in `command`.

    Use to judge the commands a substitution runs: `$( )` and backticks run in
    unquoted text and inside double quotes, `<( )` and `>( )` in unquoted text,
    and nothing runs inside single quotes. A nested substitution stays inside
    its parent's body, for the caller to recurse into. An unclosed
    substitution takes the rest of the command, so text cannot hide past it.

    Args:
        command: The Bash command string to scan.
        quotes_are_literal: Treat quote characters as plain text, as the shell
            does in an unquoted heredoc body. Defaults to False.
    """
    return [
        command[body_start:body_end]
        for _, body_start, body_end, _ in _substitution_spans(
            command, quotes_are_literal=quotes_are_literal
        )
    ]


def blank_substitutions(command: str) -> str:
    """Return `command` with each top-level substitution, delimiters included, overwritten.

    Use to read the words of a statement itself, so the spaces and newlines
    inside `MSG=$(cat <<'EOF' ...)` do not split it into words. Offsets are
    kept.

    Args:
        command: The Bash command string to blank.
    """
    out = list(command)
    for start, _, _, end in _substitution_spans(command, quotes_are_literal=False):
        out[start:end] = _MASK_FILL * (end - start)
    return "".join(out)


def _substitution_spans(
    command: str, *, quotes_are_literal: bool
) -> list[tuple[int, int, int, int]]:
    """Return `(start, body_start, body_end, end)` for each top-level substitution."""
    spans: list[tuple[int, int, int, int]] = []
    in_double = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'" and not in_double and not quotes_are_literal:
            close = command.find("'", i + 1)
            i = n if close < 0 else close + 1
            continue
        if ch == '"' and not quotes_are_literal:
            in_double = not in_double
            i += 1
            continue
        if ch == "`":
            close = _closing_backtick(command, i + 1)
            spans.append((i, i + 1, close, min(close + 1, n)))
            i = close + 1
            continue
        if command.startswith("$((", i):
            i += 3
            continue
        if command.startswith("$(", i) or (not in_double and command.startswith(("<(", ">("), i)):
            close = _closing_paren(command, i + 2)
            spans.append((i, i + 2, close, min(close + 1, n)))
            i = close + 1
            continue
        i += 1
    return spans


def _closing_backtick(command: str, start: int) -> int:
    """Return the index of the unescaped backtick that closes one opened before `start`."""
    i = start
    while i < len(command):
        if command[i] == "\\":
            i += 2
            continue
        if command[i] == "`":
            return i
        i += 1
    return len(command)


def _closing_paren(command: str, start: int) -> int:
    """Return the index of the `)` that closes a `(` opened just before `start`.

    Skips quoted text, escapes, and heredoc bodies, whose quotes and parens are
    data. Returns `len(command)` when nothing closes it.
    """
    depth = 1
    i = start
    n = len(command)
    while i < n:
        ch = command[i]
        if ch == "\\":
            i += 2
            continue
        if ch in "'\"":
            close = command.find(ch, i + 1) if ch == "'" else _closing_double(command, i + 1)
            i = n if close < 0 else close + 1
            continue
        if command.startswith("<<", i) and not command.startswith("<<<", i):
            op = _HEREDOC_OP_RE.match(command, i)
            if op is not None:
                i = _after_heredoc(command, op)
                continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _closing_double(command: str, start: int) -> int:
    """Return the index of the `"` that closes a double quote opened before `start`, or -1."""
    i = start
    while i < len(command):
        if command[i] == "\\":
            i += 2
            continue
        if command[i] == '"':
            return i
        i += 1
    return -1


def _after_heredoc(command: str, op: re.Match[str]) -> int:
    """Return the index just past the delimiter line of the heredoc `op` opens."""
    line_end = command.find("\n", op.end())
    if line_end < 0:
        return len(command)
    tag = op.group("tag")
    pos = line_end + 1
    while pos <= len(command):
        nxt = command.find("\n", pos)
        line = command[pos : len(command) if nxt < 0 else nxt]
        if (line.lstrip("\t") if op.group("dash") else line) == tag:
            return len(command) if nxt < 0 else nxt
        if nxt < 0:
            break
        pos = nxt + 1
    return len(command)


def drop_data_heredocs(
    command: str,
    *,
    extra_sinks: DataSinks | None = None,
    keep_runnable: bool = False,
    keep_copied: bool = False,
) -> str:
    """Return `command` with each heredoc body that the shell treats as data removed.

    Use before reading a command line by line for commands, so the text of a
    file written with `cat > notes.md <<'EOF'` is not mistaken for commands
    to run. A body is dropped only when its consumer is a known data sink: a
    single `cat` or `tee` stage (optionally after a bare `sudo` or `env`), a
    non-shell interpreter (`python3 -`, `node`), a command in `extra_sinks`,
    or a commit or PR message command, with no pipe, list, or substitution
    after the heredoc operator, and no later mention of a file it writes.
    Every other body stays. When an unquoted tag
    lets a data body run `$(...)` or backtick substitutions, only their bodies
    stay, each as its own line. The line that opens the heredoc, with its
    redirects, always stays, and so does the delimiter line.

    Args:
        command: The Bash command string to scrub.
        extra_sinks: Further commands whose heredoc is data, such as a CLI
            that reads a note body from stdin, from `resolve_data_sinks`.
            Defaults to none.
        keep_runnable: Also keep a body that a non-shell interpreter runs, or
            that sits in a subshell, substitution, or piped or redirected block
            opened on another line. For rules that match unanchored text and so
            tolerate a kept apostrophe. Defaults to False.
        keep_copied: Also keep a body that `cat` or `tee` copies, because a
            later command can run the file without naming it (`make`, `npm run`).
            Defaults to False.
    """
    sinks = extra_sinks or DataSinks()
    return _rewrite_heredocs(
        command,
        partial(
            _data_heredoc_commands,
            extra_sinks=sinks,
            keep_runnable=keep_runnable,
            keep_copied=keep_copied,
        ),
    )


def heredoc_inputs(command: str, *, extra_sinks: DataSinks | None = None) -> list[str]:
    """Return each heredoc that a command acts on, as its opening line and body together.

    Use to match a command with the input it reads (`xargs rm <<'EOF'`), which
    splitting into statements separates. Text that `cat` or `tee` only copies
    to a file or the terminal is left out, and so is text with no live
    substitution that a command in `extra_sinks` reads.

    Args:
        command: The Bash command string to scan.
        extra_sinks: Further commands whose heredoc is data, from
            `resolve_data_sinks`. An interpreter named there is still
            reported. Defaults to none.
    """
    sinks = extra_sinks or DataSinks()
    inputs: list[str] = []

    def collect(h: _Heredoc) -> None:
        command_word = _consumer_word(h)
        head = command_word.rsplit("/", 1)[-1]
        is_data = head in _COPY_SINKS or (
            command_word in sinks.commands
            and not _is_interpreter(head)
            and _heredoc_is_inert(h.quoted_tag, h.body)
        )
        if not is_data or _output_may_run(h) or _enclosing_output_may_run(h):
            inputs.append(f"{h.consumer}\n{h.body}")

    _rewrite_heredocs(command, collect)
    return inputs


def drop_data_text(command: str, *, extra_sinks: DataSinks, keep_copied: bool = False) -> str:
    """Return `command` without the heredoc text and arguments that are only data.

    Use before matching unanchored rules against a command, so prose handed to
    a notes CLI (`notes add --title "fix ssh docs"`) is not mistaken for a
    command that runs. Heredocs are dropped as `drop_data_heredocs` does with
    `keep_runnable`. The arguments of each command in `extra_sinks` are dropped
    too, except redirects, live substitutions, and everything after a bare
    `--`, which often introduces a command to run. Arguments stay when the
    command is an interpreter, its pipeline feeds anything but a text filter, or
    another statement names a file its pipeline writes. All arguments stay when
    a compound command, subshell, or `exec` pipes or redirects its output, the
    command defines a function, or the quotes cannot be paired reliably.

    Args:
        command: The Bash command string to scrub.
        extra_sinks: Commands whose heredoc and arguments are data, from
            `resolve_data_sinks`.
        keep_copied: Keep a heredoc that `cat` or `tee` copies, as
            `drop_data_heredocs` does. Defaults to False.
    """
    text = drop_data_heredocs(
        command, extra_sinks=extra_sinks, keep_runnable=True, keep_copied=keep_copied
    )
    # The substring test skips the scan for the many commands that name no sink.
    if not any(name in text for name in extra_sinks.commands) or not _quotes_are_reliable(text):
        return text
    # An escaped backslash before a newline masks only itself, so it is not folded.
    masked = mask_quoted(text)
    text = _LINE_CONTINUATION.sub(lambda m: m.group() if masked[m.end() - 1] == "\n" else "", text)
    masked = _DISCARDING_REDIRECT_RE.sub(" ", mask_quoted(blank_substitutions(text)))
    if any(
        pattern.search(masked)
        for pattern in (
            _COMPOUND_OUTPUT_RE,
            _SUBSHELL_OUTPUT_RE,
            _EXEC_REDIRECT_RE,
            _FUNCTION_DEFINITION,
        )
    ):
        return text
    # In a loop, an earlier statement runs again after a later one writes a file.
    in_loop = _LOOP_RE.search(masked) is not None
    out: list[str] = []
    end = 0
    for separator, pipeline in _split_with_separators(
        text, _STATEMENT_SPLIT, top_level_only=True, keep_pipelines=True
    ):
        start = end + len(separator)
        end = start + len(pipeline)
        out.append(separator)
        stages = _split_with_separators(pipeline, _STAGE_SPLIT, top_level_only=True)
        written = [path for _, stage in stages for path in _written_files(stage)]
        if (
            ">(" in mask_quoted(pipeline)
            or any(_may_run_input(stage, extra_sinks=extra_sinks) for _, stage in stages[1:])
            or _names_written_file(written, rest=text[end:])
            or (in_loop and _names_written_file(written, rest=text[:start]))
        ):
            out.append(pipeline)
            continue
        out.extend(
            stage_separator + _drop_data_arguments(stage, extra_sinks=extra_sinks)
            for stage_separator, stage in stages
        )
    return "".join(out)


def _quotes_are_reliable(command: str) -> bool:
    """Return whether `mask_quoted` can tell the quoted text in `command` from the rest.

    A comment, `$'...'`, or a heredoc body still in place can hold an
    apostrophe that opens no quote, which swaps quoted and unquoted text for
    the rest of the command.
    """
    masked, open_quote = _mask_quoted_from(command, quote="")
    if open_quote or "$'" in command or _COMMENT_RE.search(masked):
        return False
    bodies: list[str] = []
    _rewrite_heredocs(command, lambda h: bodies.append(h.body))
    return bodies.count("") == len(_HEREDOC_MARK_RE.findall(command))


def _masked_words(stage: str) -> list[re.Match[str]]:
    """Return the shell words of `stage`, matched on its quote-masked view."""
    return list(re.finditer(r"\S+", mask_quoted(blank_substitutions(stage))))


def _may_run_input(stage: str, *, extra_sinks: DataSinks) -> bool:
    """Return whether a pipeline stage may run its input as code.

    Only a known text filter or a command in `extra_sinks` is trusted, so a
    shell in any spelling (`sudo -u root sh`, `$SHELL`, `(sh)`) counts.
    """
    words = _masked_words(stage)
    if not words:
        return False
    index = _sink_head_index([word.group() for word in words])
    if index is None or any(word.group() in _COMMAND_POSITION_WORDS for word in words[:index]):
        return True
    head = stage[words[index].start() : words[index].end()]
    return head not in _TEXT_FILTERS and (
        head not in extra_sinks.commands or _is_interpreter(head.rsplit("/", 1)[-1])
    )


def _written_files(stage: str) -> list[str]:
    """Return the files a pipeline stage writes through a redirect or as `tee`."""
    files = _redirect_targets(stage)
    words = _masked_words(stage)
    index = _sink_head_index([word.group() for word in words])
    if index is not None and words[index].group().rsplit("/", 1)[-1] == "tee":
        files.extend(stage[word.start() : word.end()] for word in words[index + 1 :])
    return files


def _drop_data_arguments(stage: str, *, extra_sinks: DataSinks) -> str:
    """Return one pipeline stage without its data arguments, if `extra_sinks` lists its command."""
    words = _masked_words(stage)
    index = _sink_head_index([word.group() for word in words])
    if index is None:
        return stage
    head = words[index]
    if head.group() not in extra_sinks.commands or _is_interpreter(head.group().rsplit("/", 1)[-1]):
        return stage
    out = [stage[: head.end()]]
    last = head.end()
    is_redirect_target = False
    for word in words[index + 1 :]:
        raw = stage[word.start() : word.end()]
        if strip_quotes(raw) == "--" or _BRACE_SUBSTITUTION_RE.search(raw):
            break
        out.append(stage[last : word.start()])
        last = word.end()
        # `$((` can open a subshell in a substitution as well as arithmetic.
        if is_redirect_target or "$((" in raw or re.search(r"[<>]", word.group()):
            out.append(raw)
            is_redirect_target = word.group().endswith(("<", ">", "|", "&"))
            continue
        paren = re.search(r"[()]", word.group())
        argument = raw[: paren.start()] if paren else raw
        out.extend(
            argument[start:end]
            for start, _, _, end in _substitution_spans(argument, quotes_are_literal=False)
        )
        # A paren closes a subshell or a `case` pattern, so what follows it is
        # no argument of this command.
        if paren:
            last = word.start() + paren.start()
            break
        is_redirect_target = False
    out.append(stage[last:])
    return "".join(out)


def _data_heredoc_commands(
    h: _Heredoc, *, extra_sinks: DataSinks, keep_runnable: bool, keep_copied: bool
) -> list[str] | None:
    """Return the lines of a data heredoc body that still run, or None to keep the body.

    A data body runs nothing, except the substitutions of an unquoted tag,
    which run when the shell expands the body.
    """
    if not _is_data_heredoc(
        h, extra_sinks=extra_sinks, keep_runnable=keep_runnable, keep_copied=keep_copied
    ):
        return None
    if h.quoted_tag:
        return []
    return [
        line
        for body in substitution_bodies(h.body, quotes_are_literal=True)
        for line in body.split("\n")
    ]


class _EarlierLines:
    """The lines that a trailing backslash or an open quote joins to the next line."""

    def __init__(self) -> None:
        self._raw: list[str] = []
        self._masked: list[str] = []

    def carry(self, line: str, *, masked: str, quote: str) -> None:
        """Keep `line` when the next line continues it, else forget every line kept."""
        if _COMMENT_RE.search(masked) or not (quote or masked.endswith("\\")):
            self.take()
        elif quote:
            self._raw.append(line + "\n")
            self._masked.append(masked + _MASK_FILL)
        else:
            self._raw.append(line[:-1] + " ")
            self._masked.append(masked[:-1] + " ")

    def take(self) -> tuple[str, str]:
        """Return the raw and masked text kept so far, and forget it."""
        kept = "".join(self._raw), "".join(self._masked)
        self._raw.clear()
        self._masked.clear()
        return kept


def _rewrite_heredocs(command: str, rewrite: Callable[[_Heredoc], list[str] | None]) -> str:
    """Replace each heredoc body for which `rewrite` returns lines; keep it on None.

    Walks the command line by line, carrying quote state across newlines and
    skipping every heredoc body, because a body is not shell-quoted: an
    apostrophe in it (`don't`) would otherwise open a quote that swallows the
    rest of the command. A heredoc operator seen only inside a quote, a second
    operator on one line, or an operator on a line that a trailing backslash
    continues means the walk can no longer tell body from shell, so nothing
    after it is rewritten.
    """
    if "<<" not in command:
        return command
    lines = command.split("\n")
    # Slicing by offset, because joining the remaining lines for each heredoc is slow.
    line_starts = list(accumulate((len(line) + 1 for line in lines), initial=0))
    view = _blank_message_heredocs(command).split("\n")
    out: list[str] = []
    quote = ""
    unsure = False
    open_parens = 0
    in_backticks = False
    in_compound = False
    earlier = _EarlierLines()
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        masked, quote = _mask_quoted_from(view[i], quote=quote)
        i += 1
        if unsure:
            continue
        ops = list(_HEREDOC_OP_RE.finditer(masked))
        hidden = any(
            view[i - 1][raw.start()] == "<" and masked[raw.start()] != "<"
            for raw in _HEREDOC_OP_RE.finditer(line)
        )
        if hidden or len(ops) > 1 or (ops and masked.endswith("\\")):
            unsure = True
            continue
        # Judge the heredoc by what is open at its operator, then count the rest
        # of the line for the lines that follow.
        head = masked[: ops[0].start()] if ops else masked
        tail = masked[len(head) :]
        open_parens = max(0, open_parens + head.count("(") - head.count(")"))
        in_backticks ^= head.count("`") % 2 == 1
        in_compound = in_compound or _COMPOUND_OPEN_RE.search(head) is not None
        in_subshell = open_parens > 0 or in_backticks
        open_parens = max(0, open_parens + tail.count("(") - tail.count(")"))
        in_backticks ^= tail.count("`") % 2 == 1
        # Re-match on the raw line: masking hides the delimiter's own quotes.
        op = _HEREDOC_OP_RE.match(line, ops[0].start()) if ops else None
        if op is None:
            earlier.carry(line, masked=masked, quote=quote)
            continue
        earlier_raw, earlier_masked = earlier.take()
        tag = op.group("tag")
        end = next(
            (
                j
                for j in range(i, len(lines))
                if (lines[j].lstrip("\t") if op.group("dash") else lines[j]) == tag
            ),
            None,
        )
        if end is None:
            continue
        separators = list(_LINE_CLAUSE_SPLIT.finditer(earlier_masked + head))
        consumer_start = separators[-1].end() if separators else 0
        replacement = rewrite(
            _Heredoc(
                consumer=(earlier_raw + line)[consumer_start:],
                masked_line=earlier_masked + masked,
                head_separator=separators[-1].group() if separators else "",
                op_end=len(earlier_masked) + op.end(),
                quoted_tag=op.group("q"),
                body="\n".join(lines[i:end]),
                rest=command[line_starts[end + 1] :],
                in_subshell=in_subshell,
                in_compound=in_compound,
            )
        )
        if replacement is None:
            out.extend(lines[i : end + 1])
        else:
            out.extend([*replacement, lines[end]])
        i = end + 1
    return "\n".join(out)


def _inert_value(m: re.Match[str]) -> bool:
    """Return whether a matched message value is literal text, with no substitution to run."""
    if m.group("tag") is not None:
        # The shell ends the heredoc at the first delimiter line; a later one
        # the regex matched up to leaves real commands inside the span.
        tag = m.group("tag")
        if any(ln.strip(" \t") == tag for ln in m.group("hbody").split("\n")):
            return False
        return _heredoc_is_inert(m.group("hq"), m.group("hbody"))
    if m.group("dq") is not None:
        return not _SUBSTITUTION_RE.search(m.group("dq"))
    return True


def scrub_message_args(command: str) -> str:
    """Return `command` with the prose of commit messages and PR/issue text removed.

    Use before matching a command against file-access rules, so a commit
    message or PR body that merely names a file is not mistaken for a command
    that touches it. Removes the values of `git commit`/`git tag`
    `-m`/`--message` and of `gh pr|issue|release` `--title`/`--body`/
    `--subject`/`--notes`, including the `"$(cat <<'EOF' ... EOF)"` form, plus
    a heredoc fed to such a command's stdin. A value holding a live `$(...)`
    or backtick substitution is kept, because the shell runs it.

    Args:
        command: The Bash command string to scrub.
    """
    command = _scrub_stdin_heredocs(command)
    # Blank message heredocs before quote masking: quotes inside their body
    # would otherwise unbalance the masked view and end the clause early.
    pre = command
    for m in _MESSAGE_VALUE_RE.finditer(command):
        if m.group("tag") is not None:
            pre = pre[: m.start()] + _MASK_FILL * (m.end() - m.start()) + pre[m.end() :]
    masked = mask_quoted(pre)

    seps = list(_MESSAGE_CLAUSE_SPLIT.finditer(masked))
    starts = [0, *(s.end() for s in seps)]
    ends = [*(s.start() for s in seps), len(command)]
    spans: list[tuple[int, int]] = []
    for start, end in zip(starts, ends, strict=True):
        clause = command[start:end]
        head = _MESSAGE_CMD_RE.match(clause)
        # A nested command (`$(...)`, backticks) can itself take a message-shaped
        # flag (`bash -cm '...'`) whose value is code, not prose.
        if head is None or _NESTED_COMMAND_RE.search(masked, start, end):
            continue
        arg_re = _GIT_MESSAGE_ARG_RE if head.group("git") else _GH_MESSAGE_ARG_RE
        for m in arg_re.finditer(clause):
            # A flag-shaped string inside another quoted value is data, not a flag.
            if masked[start + m.start()] != "-" or not _inert_value(m):
                continue
            spans.append((start + m.start("val"), start + m.end("val")))

    for val_start, val_end in reversed(spans):
        command = command[:val_start] + "''" + command[val_end:]
    return command

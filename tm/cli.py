"""tm command-line entry point: one-shot, dry-run, explain, and REPL."""

from __future__ import annotations

import argparse
import datetime
import os
import subprocess
import sys

from . import executor, tmux
from .models import Intent
from .parser import VERBS, parse

HISTORY = os.path.expanduser("~/.tm_history")
FAILLOG = os.path.expanduser("~/.tm_failures.log")


def _log_failure(kind: str, text: str, detail: str) -> None:
    """Append a failed command to FAILLOG for later review (never raises)."""
    try:
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        with open(FAILLOG, "a", encoding="utf-8") as f:
            f.write(f"{ts}\t{kind}\t{text!r}\t{detail.strip()}\n")
    except OSError:
        pass

HELP = """\
tm - natural-language interface for tmux

USAGE
  tm "move window 2 to monitor"      run a command (asks to confirm first)
  tm -y "split vertically"           run without confirming
  tm --dry-run "split vertically"    show the tmux command, don't run it
  tm --explain "attach dev"          show the parsed intent + command
  tm                                  interactive REPL (confirms each command)
  tm -y                               interactive REPL, no confirmations
  tm --completion bash|zsh|fish       print a shell completion script
  tm --failures                       show commands that failed to parse/run

EXAMPLES
  tm "move window 2 from dev to monitor"
  tm "move current window to logs"
  tm "split vertically"          (side-by-side, tmux -h)
  tm "split horizontally"        (stacked,      tmux -v)
  tm "rename session backend"
  tm "rename pane 2 to shell"    (sets the pane title)
  tm "rename all panes as Pane-{n}"          (batch, every pane)
  tm "rename panes 1=edit 2=logs 3=shell"    (batch, explicit map)
  tm "new session api"
  tm "kill session old"          (flagged destructive)
  tm "swap windows 2 and 5"
  tm "create monitoring session with four panes"

Every command is echoed and confirmed before running; pass -y to skip.
Commands that fail to parse or run are logged to ~/.tm_failures.log.

FLAGS
  --dry-run    print the command instead of executing
  --explain    print the detected intent and the command
  -y, --yes    run without the confirmation prompt
  --failures   show the failure log (~/.tm_failures.log)
  -h, --help   this help
"""


# --------------------------------------------------------------------------
# Execution
# --------------------------------------------------------------------------

def _confirm(prompt: str) -> bool:
    # Prompt on stderr (not input()'s stdout) so it orders after the `$` echo.
    try:
        sys.stderr.write(f"{prompt} (y/N) ")
        sys.stderr.flush()
        ans = input().strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return ans in ("y", "yes")


def _execute(cmds: list[list[str]]) -> tuple[int, str]:
    """Run each tmux command. Returns (exit_code, combined_stderr).

    stdout stays attached to the terminal (so list-sessions etc. still print);
    only stderr is captured, both to echo and to log on failure.
    """
    rc, errs = 0, []
    for cmd in cmds:
        r = subprocess.run(["tmux", *cmd], text=True, stderr=subprocess.PIPE)
        if r.stderr:
            sys.stderr.write(r.stderr)
        if r.returncode != 0:
            rc = r.returncode
            errs.append(r.stderr.strip() or f"exit {r.returncode}")
    return rc, "; ".join(errs)


def run_text(
    text: str,
    *,
    dry_run: bool = False,
    explain: bool = False,
    assume_yes: bool = False,
    quiet: bool = False,
) -> int:
    """Parse, resolve, and (unless dry-run) execute one command. Returns exit code."""
    intent = parse(text)

    if intent.action == "clarify":
        print(f"? {intent.clarify}", file=sys.stderr)
        _log_failure("clarify", text, intent.clarify or "")
        return 2

    intent = tmux.resolve(intent)

    try:
        cmds = executor.build(intent)
    except executor.ExecutorError as e:
        print(f"? {e}", file=sys.stderr)
        _log_failure("build-error", text, str(e))
        return 2

    rendered = executor.render(intent)

    # --explain and --dry-run both describe without executing (safety first).
    if explain:
        print("Detected intent:")
        print("  " + intent.summary().replace("\n", "\n  "))
        print("Generated command:")
        print("  " + rendered.replace("\n", "\n  "))
        return 0

    if dry_run:
        print(rendered)
        return 0

    # Always show what will run...
    if not quiet:
        for line in rendered.splitlines():
            print(f"$ {line}", file=sys.stderr)

    # ...and confirm every command unless -y. Destructive ones say so.
    if not assume_yes:
        prompt = "Run this? (destructive)" if intent.needs_confirm else "Run this?"
        if not _confirm(prompt):
            print("aborted", file=sys.stderr)
            return 1

    rc, err = _execute(cmds)
    if rc != 0:
        _log_failure("exec-error", text, err)
    if not quiet:
        print("✔ executed" if rc == 0 else "✗ tmux returned an error", file=sys.stderr)
    return rc


# --------------------------------------------------------------------------
# REPL
# --------------------------------------------------------------------------

def _repl(assume_yes: bool = False) -> int:
    try:
        import readline  # noqa: F401  (enables history + arrow keys)
        try:
            readline.read_history_file(HISTORY)
        except FileNotFoundError:
            pass
        readline.set_completer(_completer)
        readline.parse_and_bind("tab: complete")
    except ImportError:
        readline = None  # type: ignore[assignment]

    mode = "no-confirm" if assume_yes else "confirms each command"
    print(f"tm interactive mode ({mode}) - type 'help' or 'quit'.")
    while True:
        try:
            line = input("tm> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line in ("quit", "exit", "q"):
            break
        if line in ("help", "?"):
            print(HELP)
            continue
        run_text(line, assume_yes=assume_yes)

    if "readline" in sys.modules and sys.modules["readline"]:
        try:
            sys.modules["readline"].write_history_file(HISTORY)
        except OSError:
            pass
    return 0


_COMPLETE_WORDS = sorted(set(VERBS) | {"window", "pane", "session", "to", "from"})


def _completer(text: str, state: int):
    matches = [w for w in _COMPLETE_WORDS if w.startswith(text)] + tmux.list_sessions()
    matches = [m for m in matches if m.startswith(text)]
    return matches[state] if state < len(matches) else None


# --------------------------------------------------------------------------
# Shell completion scripts
# --------------------------------------------------------------------------

_COMPLETIONS = {
    "bash": """\
# tm bash completion - add to ~/.bashrc:  source <(tm --completion bash)
_tm_complete() {
    local cur="${COMP_WORDS[COMP_CWORD]}"
    local words="move send kill close attach new create rename split swap join \
break resize list next previous first last goto switch reload window pane session \
to from vertically horizontally"
    COMPREPLY=( $(compgen -W "$words" -- "$cur") )
}
complete -F _tm_complete tm
""",
    "zsh": """\
# tm zsh completion - add to ~/.zshrc:  source <(tm --completion zsh)
_tm() {
    local words
    words=(move send kill close attach new create rename split swap join break \
resize list next previous first last goto switch reload window pane session)
    compadd -a words
}
compdef _tm tm
""",
    "fish": """\
# tm fish completion - save to ~/.config/fish/completions/tm.fish
complete -c tm -f -a "move send kill close attach new create rename split swap \
join break resize list next previous first last goto switch reload"
""",
}


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="tm", add_help=False,
        description="Natural-language interface for tmux.",
    )
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--explain", action="store_true")
    ap.add_argument("-y", "--yes", action="store_true")
    ap.add_argument("--completion", choices=("bash", "zsh", "fish"))
    ap.add_argument("--failures", action="store_true",
                    help="show the log of commands that failed to parse or run")
    ap.add_argument("-h", "--help", action="store_true")
    ap.add_argument("words", nargs="*")
    args = ap.parse_args(argv)

    if args.help:
        print(HELP)
        return 0

    if args.completion:
        print(_COMPLETIONS[args.completion], end="")
        return 0

    if args.failures:
        if os.path.exists(FAILLOG):
            with open(FAILLOG, encoding="utf-8") as f:
                sys.stdout.write(f.read())
        else:
            print(f"No failures logged yet ({FAILLOG})")
        return 0

    text = " ".join(args.words).strip()
    if not text or text in ("help", "?"):
        if not text:
            return _repl(assume_yes=args.yes)
        print(HELP)
        return 0

    return run_text(
        text, dry_run=args.dry_run, explain=args.explain, assume_yes=args.yes
    )


if __name__ == "__main__":
    raise SystemExit(main())

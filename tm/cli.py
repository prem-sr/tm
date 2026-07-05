"""tm command-line entry point: one-shot, dry-run, explain, and REPL."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from . import executor, tmux
from .models import Intent
from .parser import VERBS, parse

HISTORY = os.path.expanduser("~/.tm_history")

HELP = """\
tm - natural-language interface for tmux

USAGE
  tm "move window 2 to monitor"      run a natural-language command
  tm --dry-run "split vertically"    show the tmux command, don't run it
  tm --explain "attach dev"          show the parsed intent + command
  tm                                  start the interactive REPL
  tm --completion bash|zsh|fish       print a shell completion script

EXAMPLES
  tm "move window 2 from dev to monitor"
  tm "move current window to logs"
  tm "split vertically"          (side-by-side, tmux -h)
  tm "split horizontally"        (stacked,      tmux -v)
  tm "rename session backend"
  tm "new session api"
  tm "kill session old"          (asks to confirm)
  tm "swap windows 2 and 5"
  tm "create monitoring session with four panes"

FLAGS
  --dry-run   print the command instead of executing
  --explain   print the detected intent and the command
  -y, --yes   skip confirmation for kill-* actions
  -h, --help  this help
"""


# --------------------------------------------------------------------------
# Execution
# --------------------------------------------------------------------------

def _confirm(prompt: str) -> bool:
    try:
        ans = input(f"{prompt} (y/N) ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return ans in ("y", "yes")


def _execute(cmds: list[list[str]]) -> int:
    rc = 0
    for cmd in cmds:
        r = subprocess.run(["tmux", *cmd], text=True)
        if r.returncode != 0:
            rc = r.returncode
    return rc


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
        return 2

    intent = tmux.resolve(intent)

    try:
        cmds = executor.build(intent)
    except executor.ExecutorError as e:
        print(f"? {e}", file=sys.stderr)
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

    if intent.needs_confirm and not assume_yes:
        label = intent.session or intent.window or intent.pane or "target"
        noun = intent.action.split("-")[1]
        if not _confirm(f"Kill {noun} {label}?"):
            print("aborted", file=sys.stderr)
            return 1

    if not quiet:  # log what we're about to run, so it's never a black box
        for line in rendered.splitlines():
            print(f"$ {line}", file=sys.stderr)
    rc = _execute(cmds)
    if not quiet:
        print("✔ executed" if rc == 0 else "✗ tmux returned an error", file=sys.stderr)
    return rc


# --------------------------------------------------------------------------
# REPL
# --------------------------------------------------------------------------

def _repl() -> int:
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

    print("tm interactive mode - type 'help' or 'quit'.")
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
        run_text(line)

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
    ap.add_argument("-h", "--help", action="store_true")
    ap.add_argument("words", nargs="*")
    args = ap.parse_args(argv)

    if args.help:
        print(HELP)
        return 0

    if args.completion:
        print(_COMPLETIONS[args.completion], end="")
        return 0

    text = " ".join(args.words).strip()
    if not text or text in ("help", "?"):
        if not text:
            return _repl()
        print(HELP)
        return 0

    return run_text(
        text, dry_run=args.dry_run, explain=args.explain, assume_yes=args.yes
    )


if __name__ == "__main__":
    raise SystemExit(main())

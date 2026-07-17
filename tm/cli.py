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


def query_llm_fallback(text: str) -> list[Intent] | None:
    import json
    import urllib.request
    from .models import Intent

    system_prompt = (
        "Output ONLY JSON. Schema is a JSON array of up to 3 objects representing tmux actions.\n"
        "Allowed action mappings (natural language -> tmux action):\n"
        "- \"new/create/start session\" -> action: \"new-session\" (name: session name)\n"
        "- \"kill/delete/stop/destroy/close session\" -> action: \"kill-session\" (session: name)\n"
        "- \"rename session\" -> action: \"rename-session\" (session: old, name: new)\n"
        "- \"attach/resume session\" -> action: \"attach-session\" (session: name)\n"
        "- \"switch/goto session\" -> action: \"switch-client\" (session: name)\n"
        "- \"list sessions/windows/panes\" -> action: \"list-sessions\"/\"list-windows\"/\"list-panes\"\n"
        "- \"new/create window\" -> action: \"new-window\" (name: window name, count: number)\n"
        "- \"move window\" -> action: \"move-window\" (window: index, target_session: name)\n"
        "- \"swap window\" -> action: \"swap-window\" (window: src, target_window: dst)\n"
        "- \"rename window\" -> action: \"rename-window\" (window: index, name: new)\n"
        "- \"kill/delete/close window\" -> action: \"kill-window\" (window: index)\n"
        "- \"select/goto window\" -> action: \"select-window\" (window: index/name)\n"
        "- \"link window\" -> action: \"link-window\" (window: src, target_window: dst)\n"
        "- \"split/divide/pane\" -> action: \"split-window\" (direction: \"h\"/\"v\")\n"
        "- \"join/merge/convert pane/window\" -> action: \"join-pane\" (pane: src, target_window: dst)\n"
        "- \"break/extract pane\" -> action: \"break-pane\" (pane: index)\n"
        "- \"swap pane\" -> action: \"swap-pane\" (pane: src, target_pane: dst)\n"
        "- \"resize/wider/taller pane\" -> action: \"resize-pane\" (direction: \"L\"/\"R\"/\"U\"/\"D\", count: amount)\n"
        "- \"rename/title pane\" -> action: \"rename-pane\" (pane: index, name: new)\n"
        "- \"select/focus/goto pane\" -> action: \"select-pane\" (pane: index/direction)\n"
        "- \"kill/delete/close pane\" -> action: \"kill-pane\" (pane: index)\n"
        "- \"layout/tiled/even-horizontal\" -> action: \"select-layout\" (layout: name)\n"
        "- \"source/load config/file\" -> action: \"source-file\" (text: filepath)\n"
        "- \"show/display message\" -> action: \"display-message\" (text: msg)\n"
        "- \"capture pane\" -> action: \"capture-pane\" (pane: index)\n"
        "- \"save buffer/history\" -> action: \"save-buffer\" (text: filepath)\n\n"
        "Examples:\n"
        "Input: \"run session dev\"\n"
        "Output: [{\"action\": \"new-session\", \"name\": \"dev\"}]\n\n"
        "Input: \"open 2 new sessions named code and logs\"\n"
        "Output: [{\"action\": \"new-session\", \"name\": \"code\"}, {\"action\": \"new-session\", \"name\": \"logs\"}]\n\n"
        "Input: \"move window 1 to monitor and convert window 2 and 3 into single window and kill window 4\"\n"
        "Output: [{\"action\": \"move-window\", \"window\": \"1\", \"target_session\": \"monitor\"}, {\"action\": \"join-pane\", \"pane\": \"2\", \"target_window\": \"3\"}, {\"action\": \"kill-window\", \"window\": \"4\"}]"
    )

    url = "http://127.0.0.1:8088/v1/chat/completions"
    payload = {
        "model": "qwen2.5-0.5b",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Command: \"{text}\""}
        ],
        "temperature": 0.0,
        "response_format": {"type": "json_object"}
    }

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=60) as response:
            res_data = json.loads(response.read().decode("utf-8"))
            content = res_data["choices"][0]["message"]["content"].strip()
            
            # Strip markdown code blocks if the LLM output wrapped it
            if content.startswith("```"):
                lines = content.splitlines()
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                content = "\n".join(lines).strip()
                
            parsed_json = json.loads(content)
            if not isinstance(parsed_json, list):
                if isinstance(parsed_json, dict):
                    parsed_json = [parsed_json]
                else:
                    return None
            
            # Enforce max 3 limit
            parsed_json = parsed_json[:3]
            
            def to_str(val) -> str | None:
                return str(val) if val is not None else None

            intents = []
            for item in parsed_json:
                action = item.get("action")
                if not action or action == "clarify":
                    continue

                count_val = item.get("count")
                if count_val is not None:
                    try:
                        count_val = int(count_val)
                    except (ValueError, TypeError):
                        count_val = None

                intents.append(Intent(
                    action=str(action),
                    session=to_str(item.get("session")),
                    source_session=to_str(item.get("source_session")),
                    target_session=to_str(item.get("target_session")),
                    window=to_str(item.get("window")),
                    target_window=to_str(item.get("target_window")),
                    pane=to_str(item.get("pane")),
                    target_pane=to_str(item.get("target_pane")),
                    name=to_str(item.get("name")),
                    direction=to_str(item.get("direction")),
                    count=count_val,
                    layout=to_str(item.get("layout")),
                    text=to_str(item.get("text")),
                    raw=text
                ))
            return intents if intents else None
    except Exception as e:
        import sys
        sys.stderr.write(f"Warning: LLM fallback failed: {e}\n")
        return None


def run_text(
    text: str,
    *,
    dry_run: bool = False,
    explain: bool = False,
    assume_yes: bool = False,
    quiet: bool = False,
    llm: bool = False,
) -> int:
    """Parse, resolve, and (unless dry-run) execute command(s). Returns exit code."""
    import re
    clauses = [c.strip() for c in re.split(r'\band\b|\bthen\b|,', text, flags=re.IGNORECASE) if c.strip()]
    
    intents = []
    is_fallback = False
    
    # 1. If it's a compound query (multiple clauses), try splitting natively first
    if len(clauses) > 1:
        native_intents = []
        failed_clause = False
        for clause in clauses:
            it = parse(clause)
            if it.action == "clarify":
                failed_clause = True
                break
            native_intents.append(it)
            
        if not failed_clause and len(native_intents) > 1:
            intents = native_intents

    # 2. If it wasn't split natively, check if the entire string parses natively (e.g. swap windows 2 and 5)
    if not intents:
        intent = parse(text)
        if intent.action != "clarify":
            intents = [intent]
        else:
            # 3. Only use LLM fallback when explicitly requested.
            if llm:
                llm_intents = query_llm_fallback(text)
                if llm_intents:
                    intents = llm_intents
                    is_fallback = True
                else:
                    print(f"? {intent.clarify}", file=sys.stderr)
                    _log_failure("clarify", text, intent.clarify or "")
                    return 2
            else:
                print(f"? {intent.clarify}", file=sys.stderr)
                _log_failure("clarify", text, intent.clarify or "")
                return 2

    all_cmds = []
    needs_confirm = False
    rendered_parts = []

    for it in intents:
        resolved_it = tmux.resolve(it)
        try:
            cmds = executor.build(resolved_it)
            all_cmds.extend(cmds)
        except executor.ExecutorError as e:
            print(f"? {e}", file=sys.stderr)
            _log_failure("build-error", text, str(e))
            return 2
        
        rendered_parts.append(executor.render(resolved_it))
        if resolved_it.needs_confirm:
            needs_confirm = True

    rendered = "\n".join(rendered_parts)

    if explain:
        if is_fallback:
            print("Note: Parsed using local LLM fallback.")
        print("Detected intent(s):")
        for idx, it in enumerate(intents):
            print(f"  Action {idx+1}:")
            print("    " + it.summary().replace("\n", "\n    "))
            if it.action == "clarify":
                print(f"    confidence: {it.confidence:.1f}")
                print(f"    ambiguity: {it.ambiguity_reason}")
            else:
                print(f"    confidence: {it.confidence:.1f}")
        print("Generated command(s):")
        print("  " + rendered.replace("\n", "\n  "))
        return 0

    if dry_run:
        print(rendered)
        return 0

    if not quiet:
        for line in rendered.splitlines():
            print(f"$ {line}", file=sys.stderr)

    if not assume_yes:
        prompt = "Run this? (destructive)" if needs_confirm else "Run this?"
        if not _confirm(prompt):
            print("aborted", file=sys.stderr)
            return 1

    rc, err = _execute(all_cmds)
    if rc != 0:
        _log_failure("exec-error", text, err)
    if not quiet:
        print("✔ executed" if rc == 0 else "✗ tmux returned an error", file=sys.stderr)
    return rc


# --------------------------------------------------------------------------
# REPL
# --------------------------------------------------------------------------

def _repl(assume_yes: bool = False, llm: bool = False) -> int:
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
        run_text(line, assume_yes=assume_yes, llm=llm)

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
    ap.add_argument("--llm", action="store_true",
                    help="use LLM fallback when native parsing cannot resolve the input")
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
            return _repl(assume_yes=args.yes, llm=args.llm)
        print(HELP)
        return 0

    return run_text(
        text,
        dry_run=args.dry_run,
        explain=args.explain,
        assume_yes=args.yes,
        llm=args.llm,
    )


if __name__ == "__main__":
    raise SystemExit(main())

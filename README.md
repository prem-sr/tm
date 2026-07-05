<div align="center">

# tm

**A fast, offline, deterministic natural-language interface for tmux.**

Type what you mean. Get the tmux command. No LLM, no network, no guessing.

![python](https://img.shields.io/badge/python-3.12%2B-3776AB)
![tmux](https://img.shields.io/badge/tmux-3.x-1BB91F)
![tests](https://img.shields.io/badge/tests-375%20passing-brightgreen)
![dependencies](https://img.shields.io/badge/dependencies-zero-lightgrey)
![license](https://img.shields.io/badge/license-MIT-blue)

</div>

```console
$ tm "move window 2 from dev to monitor"
$ tmux move-window -s dev:2 -t monitor
Run this? (y/N) y
✔ executed

$ tm --dry-run "create monitoring session with four panes"
tmux new-session -d -s monitoring
tmux split-window -t monitoring
tmux split-window -t monitoring
tmux split-window -t monitoring
tmux select-layout -t monitoring tiled
```

`tm` translates plain English into tmux commands using regular expressions, a
tokenizer, a synonym map, and fuzzy matching. It parses in well under a
millisecond, runs entirely offline, and asks for clarification instead of
inventing a command when it is not sure.

---

## Why

The design priorities, in order, are: offline, fast, zero API calls,
deterministic, extensible, safe. A language model breaks the first four. A
regex and grammar parser satisfies all of them and is a much better fit for a
Raspberry Pi than an LLM.

- **Offline, zero API.** Standard library only. No dependencies, no sockets.
- **Fast.** Roughly 0.1 ms to parse warm, 0.7 ms cold on a Pi 4. Idle memory in
  the single-digit MB.
- **Deterministic.** Same input, same output, every time. The test suite can
  assert exact `tmux` command strings because nothing is probabilistic.
- **Typo tolerant.** Session names (`moniter` becomes `Monitor`) and grammar
  keywords (`slit` becomes `split`) are corrected by edit distance, with a
  conservative cutoff so real names are left alone.
- **Safe.** Every command is echoed and confirmed before it runs. `kill-*` is
  flagged destructive. Ambiguous input is refused, not guessed.

## Requirements

- Python 3.12 or newer
- tmux 3.x
- Linux or macOS (built and tested on Raspberry Pi OS, aarch64)

## Install

```bash
python3 -m venv ~/.venvs/tm
~/.venvs/tm/bin/pip install -e .
ln -sf ~/.venvs/tm/bin/tm ~/.local/bin/tm     # if ~/.local/bin is on PATH
```

Debian and Raspberry Pi OS mark the system Python as externally managed, hence
the virtualenv. There are no runtime dependencies, so the venv stays tiny.

Optional shell completion:

```bash
source <(tm --completion bash)     # or zsh, or fish
```

## Usage

```
tm "…"                 parse, echo the command, confirm, then run
tm -y "…"              run without confirming (for scripts)
tm --dry-run "…"       print the tmux command, do not run it
tm --explain "…"       print the parsed intent and the command
tm                     interactive REPL (confirms each command)
tm -y                  interactive REPL, no confirmations
tm --completion bash   print a shell-completion script
tm --failures          show commands that failed to parse or run
```

Every command is echoed to the console and confirmed before it runs, so nothing
is a black box. Pass `-y` to skip the prompt.

```console
$ tm "split vertically"
$ tmux split-window -h
Run this? (y/N) y
✔ executed
```

## Examples

| You say | tmux runs |
|---|---|
| `move window 2 from dev to monitor` | `move-window -s dev:2 -t monitor` |
| `move current window to logs` | `move-window -t logs` |
| `move this window into new session called api` | `new-session -d -s api` then `move-window -t api` |
| `split vertically` | `split-window -h` (side by side) |
| `split horizontally` | `split-window -v` (stacked) |
| `rename session backend` | `rename-session backend` |
| `rename pane 2 to shell` | `select-pane -t 2 -T shell` |
| `new session api` | `new-session -d -s api` |
| `kill session old` | `kill-session -t old` (flagged destructive) |
| `swap windows 2 and 5` | `swap-window -s 2 -t 5` |
| `resize pane left 5` | `resize-pane -L 5` |
| `attach dev` | `attach-session -t dev` |
| `reload config` | `source-file ~/.tmux.conf` |
| `slit vertcaly` (typos) | `split-window -h` |

> **Split orientation.** `vertical`, `vertically`, `left`, and `right` mean
> panes side by side (tmux `-h`). `horizontal`, `horizontally`, `up`, and `down`
> mean stacked (tmux `-v`). This follows the editor convention (the orientation
> of the divider), not tmux's flag names. Use `left`, `right`, `up`, or `down`
> if you want no ambiguity.

Sessions, windows, panes, layouts, navigation, and misc commands are all
supported. See the full reference in **[docs/COMMANDS.md](docs/COMMANDS.md)**,
which is generated from the parser tables so it cannot drift.

## Batch pane rename

tmux panes have no name; they carry a title set with `select-pane -T`. Two batch
forms rename many at once, each emitting one command per pane:

```console
$ tm "rename all panes as Pane-{n}"          # {n} becomes each pane index
$ tm "rename panes 1=edit 2=logs 3=shell"    # explicit index=title map
```

The template form discovers the panes of the current window at run time. To see
the titles, add `set -g pane-border-status top` to your `~/.tmux.conf`.

## Safety and the failure log

- Every command is echoed and confirmed before it runs. `-y` skips the prompt.
- `kill-session`, `kill-window`, and `kill-pane` prompts are flagged
  `(destructive)`.
- `--dry-run` and `--explain` never execute or prompt.
- If a phrase is ambiguous, `tm` asks instead of guessing.

Anything `tm` cannot parse, or that tmux rejects, is appended to
`~/.tm_failures.log` with a timestamp, the raw input, and the reason. Review it
later to find phrasings worth teaching the parser:

```console
$ tm --failures
2026-07-06T01:00:18  clarify     'do the thing'               I couldn't find a tmux action…
2026-07-06T01:00:19  exec-error  'kill session nope_xyz_123'  can't find session: nope_xyz_123
```

## How it works

```
          text ("move window 2 to monitor")
            │
   parser.py│  normalize, tokenize, extract features, dispatch     (pure, offline)
            ▼
        Intent(action="move-window", window="2", target_session="monitor", …)
            │
   tmux.py  │  resolve: fill "current" from display-message,       (reads tmux, cached 1s)
            ▼           fuzzy-fix session names (Moniter to Monitor)
        Intent (concrete)
            │
 executor.py│  build: Intent to [["move-window","-s","2","-t","monitor"]]
            ▼
   cli.py   │  echo, confirm, then subprocess(["tmux", …])         (or dry-run / explain)
            ▼
          tmux
```

| Module | Responsibility |
|---|---|
| `models.py` | `Intent` dataclass, the `current` sentinel, template expansion |
| `parser.py` | English to `Intent`: synonyms, numbers, grammar, fuzzy. No tmux, no I/O. |
| `tmux.py` | live discovery and current context (cached), fuzzy and `current` resolution |
| `executor.py` | `Intent` to tmux argv, plus `render()` for dry-run and explain |
| `cli.py` | argparse, dry-run, explain, confirmation, logging, REPL, completions |

`parse()` is a pure function from `str` to `Intent`. It normalizes the text,
tokenizes it, extracts the verb (first synonym wins), objects, numbers,
direction, layout, context markers, and prepositions in a single pass, then
dispatches to a small per-verb builder. If a builder cannot fill the required
slots, it returns a clarify intent and the CLI asks. It never invents a name.

## Development

```bash
pip install -e ".[dev]"
pytest -q                    # 375 cases: input to intent to exact tmux command
python benchmark.py          # parse latency
python docs/gen_reference.py # regenerate docs/COMMANDS.md from the parser
```

### Adding a command

Three edits, all local:

1. Add the verb and its synonyms to `VERBS` in `parser.py`.
2. Write a builder `def _b_x(p): return Intent(action="…", …)` and register it
   in `_BUILDERS`.
3. Add a branch to `executor.build()` mapping the action to tmux argv.

Then add a row to `tests/test_parser.py`. That is the whole extension surface.
There is no plugin framework, because a lookup table already is one.

## Project layout

```
tm/
  __init__.py
  models.py        Intent + template expansion
  parser.py        English -> Intent
  tmux.py          discovery, context, fuzzy resolution
  executor.py      Intent -> tmux argv
  cli.py           CLI, REPL, confirmation, logging
tests/
  test_parser.py   375 cases
docs/
  COMMANDS.md       generated command reference
  gen_reference.py  the generator
completions/        bash, zsh, fish
benchmark.py
pyproject.toml
```

## Notes on scope

- **Six modules, not thirteen.** A regex parser does not need separate
  `grammar`, `fuzzy`, `resolver`, `cache`, `config`, `completion`, and `help`
  files. Those are a few functions each, folded into the modules above.
- **No LLM fallback.** The rule parser covers the command set. If you want an
  optional local-model fallback, the clean seam is a clarify result in
  `cli.run_text`: hand the text to a local model, map its output back through
  `Intent` and `executor.build`, so it still passes the same validation and
  safety checks.

## License

MIT.

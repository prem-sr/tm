# tm — a natural-language interface for tmux

Type what you mean, get the tmux command. No LLM, no network, no guessing.

```
$ tm "move window 2 from dev to monitor"
$ tm "split vertically"
$ tm "create monitoring session with four panes"
$ tm --dry-run "swap windows 2 and 5"
tmux swap-window -s 2 -t 5
```

`tm` is a deterministic English→tmux translator: regex + tokenizer + synonym
map + fuzzy matching. It parses in well under a millisecond, runs entirely
offline, and asks for clarification instead of hallucinating when it isn't sure.

## Why it's built this way

Priority order (from the spec): **offline, fast, zero API calls, deterministic,
extensible, safe.** An LLM would violate the first four. A regex/grammar parser
nails all of them and is a better fit for a Raspberry Pi than a language model:

- **Typo-tolerant** — both session names (`moniter`→`Monitor`) *and* grammar
  keywords (`slit`→`split`, `sesison`→`session`) are spell-corrected by edit
  distance, with a conservative cutoff so real names are left alone.
- **Offline / zero API** — stdlib only, no dependencies, no sockets.
- **Fast** — parse+build is ~10–30 µs warm (see `benchmark.py`); the process
  is idle RAM measured in single-digit MB.
- **Deterministic** — same input, same output, always. That's why the tests can
  assert exact `tmux` command strings.
- **Safe** — every command is echoed and confirmed before it runs (`-y` to
  skip); `kill-*` is flagged destructive; `--dry-run` shows without running.

## Install

```bash
python3 -m venv ~/.venvs/tm
~/.venvs/tm/bin/pip install -e .
ln -sf ~/.venvs/tm/bin/tm ~/.local/bin/tm     # if ~/.local/bin is on PATH
```

(Debian/Raspberry Pi OS marks the system Python "externally managed", hence the
venv. Zero runtime deps, so the venv is tiny.)

## Usage

```
tm "…"                 parse, echo the command, confirm, then run
tm -y "…"              run without confirming (scripts)
tm --dry-run "…"       print the tmux command, don't run it
tm --explain "…"       print the parsed intent + the command
tm                     interactive REPL (confirms each command)
tm -y                  interactive REPL, no confirmations
tm --completion bash   print a shell-completion script
tm --failures          show commands that failed to parse or run
```

Anything `tm` can't parse (a clarify) or that tmux rejects is appended to
`~/.tm_failures.log` with a timestamp, the raw input, and the reason — so you
can review misparses later and improve the grammar. View with `tm --failures`:

```
2026-07-06T12:20:01  clarify     'do the thing'   I couldn't find a tmux action…
2026-07-06T12:21:44  exec-error  'kill window 9'  can't find window: 9
```

Every command is echoed to the console and confirmed before it runs, so nothing
is a black box. `kill-*` prompts are flagged `(destructive)`; `-y` skips the
prompt:

```
$ tm "split vertically"
$ tmux split-window -h
Run this? (y/N) y
✔ executed
```

**Full command reference:** [`docs/COMMANDS.md`](docs/COMMANDS.md) — every action,
all synonyms, and the exact tmux command each produces (auto-generated from the
parser via `python docs/gen_reference.py`).

### Examples

| You type | tmux runs |
|---|---|
| `move window 2 from dev to monitor` | `move-window -s dev:2 -t monitor` |
| `move current window to logs` | `move-window -t logs` |
| `split vertically` | `split-window -h` (side-by-side) |
| `split horizontally` | `split-window -v` (stacked) |
| `rename session backend` | `rename-session backend` |
| `new session api` | `new-session -d -s api` |
| `kill session old` | `kill-session -t old` *(asks first)* |
| `swap windows 2 and 5` | `swap-window -s 2 -t 5` |
| `resize pane left 5` | `resize-pane -L 5` |
| `join pane into backend` | `join-pane -t backend` |
| `move this window into Dev` | `move-window -s <cur> -t Dev` |
| `move this window into new session called api` | `new-session -d -s api` + `move-window -t api` |
| `rename pane 2 to shell` | `select-pane -t 2 -T shell` |
| `rename all panes as Pane-{n}` | `select-pane -T` per pane (0,1,2…) |
| `rename panes 1=edit 2=logs 3=shell` | one `select-pane -T` per pair |
| `slit vertcaly` *(typos)* | `split-window -h` |
| `create monitoring session with four panes` | `new-session` + 3×`split-window` + `select-layout tiled` |

> **Split orientation:** "vertical/vertically/left/right" → panes side-by-side
> (tmux `-h`); "horizontal/horizontally/up/down" → stacked (tmux `-v`). This
> follows the editor convention (divider orientation), not tmux's flag names.
> `left/right/up/down` are unambiguous if you're unsure.

## Architecture

```
          text ("move window 2 to monitor")
            │
   parser.py│  normalize → tokenize → extract features → dispatch     (pure, offline)
            ▼
        models.Intent(action="move-window", window="2", target_session="monitor", …)
            │
   tmux.py  │  resolve(): fill @current from `display-message`,        (touches tmux, cached 1s)
            ▼               fuzzy-fix session names (Moniter→Monitor)
        Intent  (concrete)
            │
 executor.py│  build(): Intent → [["move-window","-s","2","-t","monitor"]]
            ▼
   cli.py   │  confirm if destructive → subprocess(["tmux", …])        (or --dry-run / --explain)
            ▼
          tmux
```

| Module | Responsibility |
|---|---|
| `models.py` | `Intent` dataclass, `CURRENT` sentinel, destructive-action set |
| `parser.py` | English → `Intent` (synonyms, numbers, grammar). No tmux, no I/O. |
| `tmux.py` | live discovery + current context (cached) + fuzzy/`@current` resolution |
| `executor.py` | `Intent` → tmux argv; `render()` for dry-run/explain |
| `cli.py` | argparse, dry-run/explain, safety prompts, REPL, completions |

## Parser design

`parse()` is a pure function: `str → Intent`.

1. **Normalize** — lowercase, collapse multi-word phrases (`go to`→`goto`,
   `reload tmux config`→`reload`, `even horizontal`→`even-horizontal`).
2. **Tokenize** — split into words; keep a case-preserved copy for names.
3. **Extract features** in one pass: canonical **verb** (first match wins),
   **objects** (window/pane/session), **numbers** (digits *and* words:
   `two`→2), **direction**, **layout**, **context markers** (`current/this/here`
   → `@current`), and **prepositions** (`from X`, `to Y`, `into Z`, `named N`).
4. **Dispatch** on the verb to a small builder that assembles the `Intent`.

If a builder can't fill the required slots (e.g. `move window 2` with no
destination), it returns a **clarify** intent and the CLI asks — it never
invents a session name.

## Grammar design

The "grammar" is three lookup tables + a preposition grabber, not a formal BNF —
which is exactly enough for tmux's tiny, flat command surface and keeps parsing
to a single linear pass:

- `VERBS`  — ~50 synonyms → ~20 canonical verbs (`send/transfer/shift`→`move`).
- `OBJECTS`— `tab`→window, `workspace`→session, plurals, etc.
- `LAYOUTS`, `MARKERS`, `_DIRWORDS`, `_ONES` (number words).
- Prepositions (`from/to/into`) and name intros (`named/called/as`) grab the
  following token as a value.

## Extending it

Add a verb in three edits, all in `parser.py` / `executor.py`:

1. `VERBS["hide"] = "hide"` (+ any synonyms).
2. A builder `def _b_hide(p): return Intent(action="…", …)` and register it in
   `_BUILDERS`.
3. A branch in `executor.build()` mapping the action to tmux argv.

Then add a row to `tests/test_parser.py`. That's the whole extension surface —
no plugin framework, because a lookup table already is the plugin system.

## Testing & benchmarks

```bash
pytest -q          # 340+ cases: input → intent fields → exact tmux command
python benchmark.py
```

## What was intentionally left out

- **13 modules → 6.** The spec listed `grammar/fuzzy/resolver/cache/config/
  completion/help` as separate files; for a regex parser those are a few
  functions each, folded into `parser.py`, `tmux.py`, and `cli.py`. Fewer files,
  same behavior.
- **Ollama fallback (stretch goal).** Skipped by design — it's opt-in and
  disabled-by-default in the spec itself, and the rule parser covers the stated
  command set. The clean seam to add it: on a `clarify` result in `cli.run_text`,
  call a local model, map its output back through `Intent` + `executor.build`
  (so it still passes the same validation and safety checks). Add it when a real
  phrase misses.

MIT.

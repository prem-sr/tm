"""300+ parser cases: input -> intent fields, plus exact tmux command output.

Cases are mostly generated from the synonym grid (that IS the coverage that
matters for a synonym-driven parser) with a curated block of tricky phrasings.
"""

from __future__ import annotations

import pytest

from tm.cli import run_text
from tm.executor import render
from tm.models import CURRENT, Intent
from tm.parser import parse

# (text, expected_action, {field: expected_value, ...})
CASES: list[tuple[str, str, dict]] = []


def add(text: str, action: str, **fields) -> None:
    CASES.append((text, action, fields))


# --- move window (verb x object x number x from?) --------------------------
_NUMS = {"2": "2", "3": "3", "5": "5", "two": "2", "three": "3", "five": "5"}
for verb in ("move", "send", "transfer", "shift", "relocate", "put"):
    for obj in ("window", "tab"):
        for word, num in _NUMS.items():
            add(f"{verb} {obj} {word} to logs", "move-window",
                window=num, target_session="logs", source_session=CURRENT)
            add(f"{verb} {obj} {word} from dev to monitor", "move-window",
                window=num, target_session="monitor", source_session="dev")

# --- kill (verb x object) --------------------------------------------------
for verb in ("kill", "close", "terminate", "remove", "delete", "destroy"):
    add(f"{verb} session old", "kill-session", session="old")
    add(f"{verb} window 3", "kill-window", window="3")
    add(f"{verb} pane 2", "kill-pane", pane="2")

# --- attach ----------------------------------------------------------------
for verb in ("attach", "connect", "enter", "open"):
    for name in ("dev", "api", "logs"):
        add(f"{verb} {name}", "attach-session", session=name)

# --- goto / switch ---------------------------------------------------------
for kw in ("switch to", "jump to", "go to"):
    for name in ("dev", "logs", "api", "backend"):
        add(f"{kw} {name}", "switch-client", session=name)
for kw in ("goto window", "select window", "go to window"):
    for n in ("1", "2", "3"):
        add(f"{kw} {n}", "select-window", window=n)
for kw in ("select pane", "focus pane"):
    for n in ("1", "2"):
        add(f"{kw} {n}", "select-pane", pane=n)

# --- new -------------------------------------------------------------------
for verb in ("new", "create", "make", "start", "add", "spawn"):
    for name in ("api", "web", "db", "backend"):
        add(f"{verb} session {name}", "new-session", name=name)
    for name in ("logs", "editor"):
        add(f"{verb} window {name}", "new-window", name=name)

# --- rename ----------------------------------------------------------------
for verb in ("rename", "call"):
    add(f"{verb} session backend", "rename-session", name="backend")
    add(f"{verb} window logs", "rename-window", name="logs")
add("rename backend", "rename-window", name="backend")
add("rename session dev to prod", "rename-session", session="dev", name="prod")
# panes have no name in tmux -> we set the pane title via select-pane -T
add("rename pane shell", "rename-pane", name="shell", pane=CURRENT)
add("rename pane 2 to shell", "rename-pane", name="shell", pane="2")
add("rename this pane editor", "rename-pane", name="editor", pane=CURRENT)
add("call pane build", "rename-pane", name="build")
# batch pane rename
add("rename panes 1=Pane1 2=Pane2 3=Pane-Three", "rename-panes",
    batch=[("1", "Pane1"), ("2", "Pane2"), ("3", "Pane-Three")])
add("rename pane 1=edit 2=logs", "rename-panes",
    batch=[("1", "edit"), ("2", "logs")])
add("rename all panes as Pane-{n}", "rename-panes", template="Pane-{n}")
add("rename every pane in this window as P{pane_number}", "rename-panes",
    template="P{pane_number}")

# --- split -----------------------------------------------------------------
_SPLIT = {"vertically": "h", "horizontally": "v", "left": "h",
          "right": "h", "up": "v", "down": "v"}
for verb in ("split", "divide", "cut"):
    for word, d in _SPLIT.items():
        add(f"{verb} {word}", "split-window", direction=d)
add("split", "split-window", direction=None)

# --- swap ------------------------------------------------------------------
for verb in ("swap", "exchange"):
    add(f"{verb} windows 2 and 5", "swap-window", window="2", target_window="5")
    add(f"{verb} window 1 with 3", "swap-window", window="1", target_window="3")
    add(f"{verb} panes 1 and 3", "swap-pane", pane="1", target_pane="3")

# --- resize ----------------------------------------------------------------
for verb in ("resize", "grow", "shrink", "expand"):
    add(f"{verb} pane left 5", "resize-pane", direction="L", count=5)
    add(f"{verb} pane right 3", "resize-pane", direction="R", count=3)
    add(f"{verb} up 2", "resize-pane", direction="U", count=2)
add("resize down", "resize-pane", direction="D", count=5)

# --- list ------------------------------------------------------------------
for verb in ("list", "show", "ls"):
    add(f"{verb} sessions", "list-sessions")
    add(f"{verb} windows", "list-windows")
    add(f"{verb} panes", "list-panes")
add("list", "list-sessions")

# --- navigation ------------------------------------------------------------
add("next", "next-window")
add("next window", "next-window")
add("forward", "next-window")
add("previous", "previous-window")
add("previous window", "previous-window")
add("prev", "previous-window")
add("back", "previous-window")
add("first window", "first-window")
add("first", "first-window")
add("last window", "last-window")
add("last", "last-window")

# --- misc ------------------------------------------------------------------
add("reload config", "source-file")
add("reload tmux config", "source-file")
add("source config", "source-file")
add("capture pane", "capture-pane")
add("save buffer", "save-buffer")
add("tile", "select-layout", layout="tiled")
add("layout tiled", "select-layout", layout="tiled")
add("arrange even-horizontal", "select-layout", layout="even-horizontal")
add("join pane into backend", "join-pane", pane=CURRENT, target_window="backend")
add("merge pane into logs", "join-pane", target_window="logs")
add("break pane", "break-pane")
add("link window 2 to logs", "link-window", window="2", target_session="logs")

# --- compound / grid -------------------------------------------------------
add("create monitoring session with four panes", "new-session-grid",
    name="monitoring", count=4)
add("new session api", "new-session", name="api")

# --- context markers -------------------------------------------------------
add("move current window to logs", "move-window",
    window=CURRENT, source_session=CURRENT, target_session="logs")
add("kill current pane", "kill-pane", pane=CURRENT)
add("close this pane", "kill-pane", pane=CURRENT)
add("kill this window", "kill-window", window=CURRENT)
add("rename this window logs", "rename-window", name="logs", window=CURRENT)

# --- v0.2: 'into' targets, create-and-move, keyword spelling correction ----
add("move this window into Dev", "move-window",
    target_session="Dev", window=CURRENT, source_session=CURRENT)
add("move window 2 into logs", "move-window", target_session="logs", window="2")
add("send window 3 into monitor", "move-window", target_session="monitor", window="3")
add("move this window into new session called John", "move-window-new-session",
    name="John", window=CURRENT)
add("move current window into new session named api", "move-window-new-session",
    name="api")
# spelling correction on keywords (not just session names)
add("slit vertically", "split-window", direction="h")
add("creat session api", "new-session", name="api")
add("new sesison api", "new-session", name="api")
add("kill sesison old", "kill-session", session="old")
add("atach dev", "attach-session", session="dev")
add("rename sesison backend", "rename-session", name="backend")
add("clos pane 2", "kill-pane", pane="2")

# --- clarify (must ask, not guess) -----------------------------------------
CLARIFY = ["", "   ", "asdfqwer", "do something cool", "move window 2",
           "move", "swap windows", "resize pane",
           "move this Dev.2 into new session john", "move this into that"]


@pytest.mark.parametrize("text,action,fields", CASES)
def test_intent(text: str, action: str, fields: dict) -> None:
    it = parse(text)
    assert it.action == action, f"{text!r} -> {it.action} (want {action})"
    for k, v in fields.items():
        assert getattr(it, k) == v, f"{text!r}: {k}={getattr(it, k)!r} (want {v!r})"


@pytest.mark.parametrize("text", CLARIFY)
def test_clarify(text: str) -> None:
    it = parse(text)
    assert it.action == "clarify", f"{text!r} should clarify, got {it.action}"
    assert it.clarify


def test_clarify_carries_ambiguity_metadata() -> None:
    it = parse("move window 2")
    assert it.action == "clarify"
    assert it.confidence == 0.0
    assert it.ambiguity_reason
    assert "Move the window where" in it.ambiguity_reason


def test_successful_parse_sets_confidence() -> None:
    it = parse("new session api")
    assert it.action == "new-session"
    assert it.confidence == 1.0
    assert it.ambiguity_reason is None


# --- exact generated commands (offline, no resolution) ---------------------
COMMANDS = [
    ("move window 2 from dev to monitor", "tmux move-window -s dev:2 -t monitor"),
    ("move window 2 to logs", "tmux move-window -s 2 -t logs"),
    ("move current window to logs", "tmux move-window -t logs"),
    ("split vertically", "tmux split-window -h"),
    ("split horizontally", "tmux split-window -v"),
    ("split", "tmux split-window"),
    ("list sessions", "tmux list-sessions"),
    ("list windows", "tmux list-windows"),
    ("show panes", "tmux list-panes"),
    ("swap windows 2 and 5", "tmux swap-window -s 2 -t 5"),
    ("new session api", "tmux new-session -d -s api"),
    ("kill session old", "tmux kill-session -t old"),
    ("attach dev", "tmux attach-session -t dev"),
    ("rename session backend", "tmux rename-session backend"),
    ("rename pane 2 to shell", "tmux select-pane -t 2 -T shell"),
    ("rename pane shell", "tmux select-pane -T shell"),
    ("select pane 2", "tmux select-pane -t 2"),
    ("resize pane left 5", "tmux resize-pane -L 5"),
    ("join pane into backend", "tmux join-pane -t backend"),
    ("reload config", "tmux source-file ~/.tmux.conf"),
    ("next window", "tmux next-window"),
]


@pytest.mark.parametrize("text,expected", COMMANDS)
def test_command(text: str, expected: str) -> None:
    assert render(parse(text)) == expected


def test_batch_pane_rename_renders_one_command_each() -> None:
    out = render(parse("rename panes 1=edit 2=logs 3=shell"))
    assert out.splitlines() == [
        "tmux select-pane -t 1 -T edit",
        "tmux select-pane -t 2 -T logs",
        "tmux select-pane -t 3 -T shell",
    ]


def test_expand_template() -> None:
    from tm.models import expand_template
    assert expand_template("Pane-{pane_number}", "2") == "Pane-2"
    assert expand_template("P{n}", "0") == "P0"
    assert expand_template("Pane", "3") == "Pane3"  # no placeholder -> append


def test_single_pane_rename_not_hijacked_by_batch() -> None:
    # a normal single rename must not be caught by the batch detector
    assert parse("rename pane 2 to shell").action == "rename-pane"
    assert parse("swap panes 1 and 3").action == "swap-pane"


def test_grid_expands_to_multiple_commands() -> None:
    out = render(parse("create monitoring session with four panes"))
    lines = out.splitlines()
    assert lines[0] == "tmux new-session -d -s monitoring"
    assert lines.count("tmux split-window -t monitoring") == 3
    assert lines[-1] == "tmux select-layout -t monitoring tiled"


def test_case_count() -> None:
    # Guard the spec's "300+ cases" requirement.
    assert len(CASES) + len(CLARIFY) + len(COMMANDS) >= 300


def test_run_text_skips_llm_fallback_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_query(text: str):
        calls.append(text)
        return [Intent(action="new-session", name="dev", raw=text)]

    monkeypatch.setattr("tm.cli.query_llm_fallback", fake_query)
    monkeypatch.setattr("tm.cli.tmux.resolve", lambda it: it)
    monkeypatch.setattr("tm.cli.executor.build", lambda it: [["new-session", "-d", "-s", it.name or "dev"]])
    monkeypatch.setattr("tm.cli.executor.render", lambda it: "tmux new-session -d -s dev")
    monkeypatch.setattr("tm.cli._execute", lambda cmds: (0, ""))
    monkeypatch.setattr("tm.cli._confirm", lambda prompt: True)

    rc = run_text("unrecognized command", quiet=True)

    assert rc == 2
    assert calls == []


def test_run_text_uses_llm_fallback_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_query(text: str):
        calls.append(text)
        return [Intent(action="new-session", name="dev", raw=text)]

    monkeypatch.setattr("tm.cli.query_llm_fallback", fake_query)
    monkeypatch.setattr("tm.cli.tmux.resolve", lambda it: it)
    monkeypatch.setattr("tm.cli.executor.build", lambda it: [["new-session", "-d", "-s", it.name or "dev"]])
    monkeypatch.setattr("tm.cli.executor.render", lambda it: "tmux new-session -d -s dev")
    monkeypatch.setattr("tm.cli._execute", lambda cmds: (0, ""))
    monkeypatch.setattr("tm.cli._confirm", lambda prompt: True)

    rc = run_text("unrecognized command", llm=True, quiet=True)

    assert rc == 0
    assert calls == ["unrecognized command"]


def test_create_multiple_windows() -> None:
    it = parse("create 3 new windows")
    assert it.action == "new-window"
    assert it.count == 3
    
    from tm.executor import build
    cmds = build(it)
    assert len(cmds) == 3
    assert cmds == [["new-window"], ["new-window"], ["new-window"]]

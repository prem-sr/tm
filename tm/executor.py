"""Turn a resolved Intent into concrete tmux command argv.

build() returns a list of argv lists (each WITHOUT the leading "tmux"); most
intents produce exactly one, but compounds like new-session-grid produce
several. render() formats them for display (--dry-run / --explain).
"""

from __future__ import annotations

import re
import shlex

from .models import CURRENT, Intent

_SAFE = re.compile(r"[\w@:%/~.,=+{}-]+")


def _q(s: str) -> str:
    """Quote only when needed, so paths/indices/names read cleanly."""
    return s if _SAFE.fullmatch(s) else shlex.quote(s)


def _is_current(v: str | None) -> bool:
    return v is None or v == CURRENT


def _win_spec(session: str | None, window: str | None) -> str | None:
    """Build a tmux window target like 'dev:2', honoring CURRENT (-> omit)."""
    sess = "" if _is_current(session) else f"{session}:"
    if not _is_current(window):
        return f"{sess}{window}"
    if sess:
        return sess.rstrip(":")  # whole session, current window
    return None  # fully current -> let tmux default


class ExecutorError(ValueError):
    pass


def build(it: Intent) -> list[list[str]]:
    """Intent -> list of tmux argv. Raises ExecutorError on an unbuildable intent."""
    a = it.action

    if a == "new-session":
        cmd = ["new-session", "-d"]
        if it.name:
            cmd += ["-s", it.name]
        return [cmd]

    if a == "new-session-grid":
        name = it.name or "grid"
        n = max(1, it.count or 1)
        cmds = [["new-session", "-d", "-s", name]]
        cmds += [["split-window", "-t", name] for _ in range(n - 1)]
        cmds.append(["select-layout", "-t", name, "tiled"])
        return cmds

    if a == "kill-session":
        return [["kill-session", "-t", it.session or CURRENT]]

    if a == "rename-session":
        if _is_current(it.session):
            return [["rename-session", it.name or ""]]
        return [["rename-session", "-t", it.session, it.name or ""]]

    if a == "attach-session":
        return [["attach-session", "-t", it.session or ""]]

    if a == "switch-client":
        return [["switch-client", "-t", it.session or ""]]

    if a in ("list-sessions", "list-windows", "list-panes"):
        return [[a]]

    if a == "new-window":
        n = max(1, it.count or 1)
        cmd = ["new-window"]
        if it.name:
            cmd += ["-n", it.name]
        return [cmd for _ in range(n)]

    if a == "move-window":
        cmd = ["move-window"]
        src = _win_spec(it.source_session, it.window)
        if src:
            cmd += ["-s", src]
        cmd += ["-t", it.target_session or ""]
        return [cmd]

    if a == "move-window-new-session":
        name = it.name or "new"
        move = ["move-window"]
        src = _win_spec(it.source_session, it.window)
        if src:
            move += ["-s", src]
        move += ["-t", name]
        return [["new-session", "-d", "-s", name], move]

    if a == "swap-window":
        return [["swap-window", "-s", it.window or "", "-t", it.target_window or ""]]

    if a == "rename-window":
        if _is_current(it.window):
            return [["rename-window", it.name or ""]]
        return [["rename-window", "-t", it.window, it.name or ""]]

    if a == "kill-window":
        cmd = ["kill-window"]
        if not _is_current(it.window):
            cmd += ["-t", it.window]
        return [cmd]

    if a == "select-window":
        return [["select-window", "-t", it.window or CURRENT]]

    if a == "link-window":
        return [["link-window", "-s", it.window or "", "-t", it.target_session or ""]]

    if a == "split-window":
        cmd = ["split-window"]
        if it.direction in ("h", "v"):
            cmd.append(f"-{it.direction}")
        return [cmd]

    if a == "join-pane":
        cmd = ["join-pane"]
        if not _is_current(it.pane):
            cmd += ["-s", it.pane]
        cmd += ["-t", it.target_window or ""]
        return [cmd]

    if a == "break-pane":
        return [["break-pane"]]

    if a == "swap-pane":
        return [["swap-pane", "-s", it.pane or "", "-t", it.target_pane or ""]]

    if a == "resize-pane":
        return [["resize-pane", f"-{it.direction}", str(it.count or 5)]]

    if a == "rename-pane":
        cmd = ["select-pane"]
        if not _is_current(it.pane):
            cmd += ["-t", it.pane]
        cmd += ["-T", it.name or ""]
        return [cmd]

    if a == "rename-panes":
        if not it.batch:
            raise ExecutorError("no panes to rename (is a tmux server running?)")
        return [["select-pane", "-t", idx, "-T", title] for idx, title in it.batch]

    if a == "select-pane":
        return [["select-pane", "-t", it.pane or CURRENT]]

    if a == "kill-pane":
        cmd = ["kill-pane"]
        if not _is_current(it.pane):
            cmd += ["-t", it.pane]
        return [cmd]

    if a == "select-layout":
        return [["select-layout", it.layout or "tiled"]]

    if a in ("next-window", "previous-window", "last-window"):
        return [[a]]

    if a == "first-window":
        # tmux has no first-window; jump to the start of the window list.
        return [["select-window", "-t", "{start}"]]

    if a == "source-file":
        return [["source-file", it.text or "~/.tmux.conf"]]

    if a == "display-message":
        return [["display-message", it.text or ""]]

    if a == "capture-pane":
        return [["capture-pane", "-p"]]

    if a == "save-buffer":
        return [["save-buffer", it.text or "~/tmux-buffer.txt"]]

    raise ExecutorError(f"don't know how to build action '{a}'")


def render(it: Intent) -> str:
    """One command per line, ready to show the user."""
    return "\n".join(
        "tmux " + " ".join(_q(x) for x in cmd) for cmd in build(it)
    )

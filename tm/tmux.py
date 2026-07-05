"""Talk to the live tmux server: discovery, current-context, fuzzy resolution.

All reads are cached for ~1s so an interactive session doesn't shell out on
every keystroke. Everything degrades gracefully when no server is running
(offline dry-run still works).
"""

from __future__ import annotations

import difflib
import subprocess
import time

from .models import CURRENT, Intent, expand_template

_CACHE: dict[str, tuple[float, object]] = {}
_TTL = 1.0

# Which Intent fields must name an EXISTING session (so they're safe to
# fuzzy-correct). New/rename target names are deliberately excluded.
_SESSION_FIELDS = {
    "attach-session": ("session",),
    "switch-client": ("session",),
    "kill-session": ("session",),
    "rename-session": ("session",),
    "move-window": ("source_session", "target_session"),
    "move-window-new-session": ("source_session",),
    "link-window": ("target_session",),
    "join-pane": ("target_window",),
}


def _run(argv: list[str]) -> str | None:
    """Run `tmux <argv>`; return stdout, or None if tmux failed/absent."""
    try:
        r = subprocess.run(
            ["tmux", *argv], capture_output=True, text=True, timeout=2.0
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return r.stdout


def _cached(key: str, argv: list[str]) -> str | None:
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _TTL:
        return hit[1]  # type: ignore[return-value]
    val = _run(argv)
    _CACHE[key] = (now, val)
    return val


def clear_cache() -> None:
    _CACHE.clear()


# --- discovery -------------------------------------------------------------

def has_server() -> bool:
    return _cached("has", ["has-session"]) is not None or list_sessions() != []


def list_sessions() -> list[str]:
    out = _cached("sessions", ["list-sessions", "-F", "#S"])
    return [ln for ln in out.splitlines() if ln] if out else []


def list_windows() -> list[str]:
    out = _cached("windows", ["list-windows", "-F", "#I:#W"])
    return [ln for ln in out.splitlines() if ln] if out else []


def list_panes() -> list[str]:
    out = _cached("panes", ["list-panes", "-F", "#P:#{pane_current_command}"])
    return [ln for ln in out.splitlines() if ln] if out else []


def pane_indices() -> list[str]:
    """Pane indices (#P) of the current window, e.g. ['0', '1', '2']."""
    out = _run(["list-panes", "-F", "#P"])
    return [ln for ln in out.splitlines() if ln] if out else []


# --- current context -------------------------------------------------------

def _display(fmt: str) -> str | None:
    out = _run(["display-message", "-p", fmt])
    return out.strip() if out else None


def current_session() -> str | None:
    return _display("#S")


def current_window() -> str | None:
    return _display("#I")


def current_pane() -> str | None:
    return _display("#P")


# --- resolution ------------------------------------------------------------

def _fuzzy(name: str, sessions: list[str]) -> str:
    """Correct a slightly-misspelled session name (Moniter -> Monitor).

    Case-insensitive: difflib alone would miss the capital in 'Monitor'.
    """
    if not name or name in sessions:
        return name
    lower_map = {s.lower(): s for s in sessions}
    if name.lower() in lower_map:
        return lower_map[name.lower()]
    match = difflib.get_close_matches(name.lower(), list(lower_map), n=1, cutoff=0.6)
    return lower_map[match[0]] if match else name


def resolve(it: Intent) -> Intent:
    """Fill CURRENT sentinels from the live server and fuzzy-fix session names.

    Best-effort: if no server is running, sentinels are left in place and the
    executor falls back to tmux's own "current" defaults.
    """
    if it.action == "clarify":
        return it

    # Expand a "rename every pane as <template>" into concrete (pane, title) pairs.
    if it.action == "rename-panes" and it.template and not it.batch:
        it.batch = [(idx, expand_template(it.template, idx)) for idx in pane_indices()]

    cur_s = current_session()
    if cur_s is not None:  # a server is running
        cur_w = current_window()
        cur_p = current_pane()
        for f in ("session", "source_session", "target_session"):
            if getattr(it, f) == CURRENT:
                setattr(it, f, cur_s)
        if it.window == CURRENT and cur_w is not None:
            it.window = cur_w
        if it.pane == CURRENT and cur_p is not None:
            it.pane = cur_p

    sessions = list_sessions()
    if sessions:
        for f in _SESSION_FIELDS.get(it.action, ()):
            v = getattr(it, f)
            if v and v != CURRENT:
                setattr(it, f, _fuzzy(v, sessions))
    return it

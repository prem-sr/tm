"""Core data model: the structured Intent the parser emits."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Sentinel meaning "resolve against the live tmux server at execute time"
# (current session/window/pane, via `tmux display-message`).
CURRENT = "@current"

# Actions that destroy state and must be confirmed before running.
DESTRUCTIVE = frozenset({"kill-session", "kill-window", "kill-pane"})


@dataclass
class Intent:
    """A parsed, structured tmux intent.

    Only the fields relevant to ``action`` are populated; the rest stay None.
    ``clarify`` being set means the parser was NOT confident — the CLI should
    ask the user instead of executing anything. This is how we avoid guessing.
    """

    action: str = ""
    # Sessions / targets. A value of CURRENT means "the current one".
    session: str | None = None
    source_session: str | None = None
    target_session: str | None = None
    # Windows / panes.
    window: str | None = None
    target_window: str | None = None
    pane: str | None = None
    target_pane: str | None = None
    # Misc payloads.
    name: str | None = None          # new/rename target name
    direction: str | None = None     # h | v | L | R | U | D
    count: int | None = None         # resize amount, pane count, etc.
    layout: str | None = None
    text: str | None = None          # display-message / path

    # Batch ops (e.g. rename every pane). `template` is expanded against the
    # live pane list at resolve time into `batch` = [(target, title), ...].
    batch: list[tuple[str, str]] | None = None
    template: str | None = None

    clarify: str | None = None       # set => ask the user, do not execute
    confidence: float = 1.0          # 0.0..1.0; lower means less certain
    ambiguity_reason: str | None = None
    raw: str = ""                    # original input, for --explain

    @property
    def needs_confirm(self) -> bool:
        return self.action in DESTRUCTIVE

    def summary(self) -> str:
        """Human-readable field dump for --explain."""
        parts: list[str] = [f"action: {self.action}"]
        for k in (
            "source_session", "target_session", "session",
            "window", "target_window", "pane", "target_pane",
            "name", "direction", "count", "layout", "text",
        ):
            v = getattr(self, k)
            if v is not None:
                parts.append(f"{k.replace('_', ' ')}: {v}")
        return "\n".join(parts)


def clarify(raw: str, msg: str, *, reason: str | None = None) -> Intent:
    """Build an Intent that asks the user for clarification."""
    ambiguity = msg if reason is None else f"{reason}: {msg}"
    return Intent(action="clarify", clarify=msg, confidence=0.0,
                  ambiguity_reason=ambiguity, raw=raw)


def expand_template(template: str, index: str) -> str:
    """Fill a rename template for one pane: 'Pane-{pane_number}' + '2' -> 'Pane-2'.

    Any {placeholder} is replaced with the index; a template with no braces gets
    the index appended ('Pane' -> 'Pane2').
    """
    if re.search(r"\{[^}]*\}", template):
        return re.sub(r"\{[^}]*\}", index, template)
    return f"{template}{index}"

"""Deterministic English -> Intent parser for tmux.

No LLM, no network. Strategy: normalize -> tokenize -> extract features
(verb / object / numbers / direction / prepositions / context markers) ->
dispatch to a per-verb builder. First confident interpretation wins; if the
input is too ambiguous, we return a clarify() Intent instead of guessing.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from functools import lru_cache

from .models import CURRENT, Intent, clarify

# --------------------------------------------------------------------------
# Vocabulary
# --------------------------------------------------------------------------

# Number words -> int. Small on purpose; tmux indexes are tiny.
_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20,
}

# Verb synonyms -> canonical verb.
VERBS = {
    "move": "move", "send": "move", "transfer": "move", "shift": "move",
    "relocate": "move", "mv": "move", "put": "move",
    "kill": "kill", "close": "kill", "terminate": "kill", "remove": "kill",
    "delete": "kill", "destroy": "kill", "rm": "kill", "quit": "kill",
    "attach": "attach", "connect": "attach", "enter": "attach",
    "switch": "goto", "goto": "goto", "jump": "goto", "select": "goto",
    "focus": "goto", "open": "attach",
    "new": "new", "create": "new", "make": "new", "start": "new", "add": "new",
    "spawn": "new",
    "rename": "rename", "call": "rename",
    "split": "split", "divide": "split", "cut": "split",
    "swap": "swap", "exchange": "swap",
    "join": "join", "merge": "join",
    "break": "break", "detach-pane": "break",
    "resize": "resize", "grow": "resize", "shrink": "resize", "expand": "resize",
    "list": "list", "show": "list", "ls": "list",
    "link": "link",
    "reload": "reload", "source": "reload",
    "next": "next", "forward": "next",
    "previous": "previous", "prev": "previous", "back": "previous",
    "first": "first",
    "last": "last",
    "capture": "capture",
    "save": "save",
    "display": "display", "echo": "display",
    "tile": "layout", "arrange": "layout", "layout": "layout",
}

# Object synonyms -> canonical object.
OBJECTS = {
    "window": "window", "windows": "window", "tab": "window", "tabs": "window",
    "win": "window",
    "pane": "pane", "panes": "pane",
    "session": "session", "sessions": "session", "workspace": "session",
    "workspaces": "session", "sess": "session",
    "client": "client",
    "config": "config", "conf": "config", "configuration": "config",
    "buffer": "buffer",
}

LAYOUTS = {
    "tiled": "tiled", "tile": "tiled",
    "even-horizontal": "even-horizontal", "even-vertical": "even-vertical",
    "main-horizontal": "main-horizontal", "main-vertical": "main-vertical",
}

# Context markers -> "the current one".
MARKERS = {"current", "this", "these", "here", "it", "that", "active"}

# Filler words dropped during name extraction.
FILLER = {
    "the", "a", "an", "to", "from", "into", "in", "with", "and", "of",
    "please", "tmux", "tm", "on", "at", "my", "up",
}

# Direction words: (split_dir h/v, move_dir L/R/U/D)
_DIRWORDS = {
    "left": ("h", "L"), "right": ("h", "R"),
    "up": ("v", "U"), "down": ("v", "D"),
    "vertical": ("h", None), "vertically": ("h", None),
    "horizontal": ("v", None), "horizontally": ("v", None),
    "wider": (None, "R"), "narrower": (None, "L"),
    "taller": (None, "U"), "shorter": (None, "D"),
}

# Multi-word phrases collapsed before tokenizing.
_PHRASES = [
    (r"\bchange\s+name\b", "rename"),
    (r"\bgo\s+to\b", "goto"),
    (r"\bjump\s+to\b", "goto"),
    (r"\bswitch\s+to\b", "goto"),
    (r"\bswitch\s+client\b", "goto"),
    (r"\breload\s+(?:tmux\s+)?config(?:uration)?\b", "reload"),
    (r"\bsource\s+(?:tmux\s+)?config(?:uration)?\b", "reload"),
    (r"\beven\s+horizontal\b", "even-horizontal"),
    (r"\beven\s+vertical\b", "even-vertical"),
    (r"\bmain\s+horizontal\b", "main-horizontal"),
    (r"\bmain\s+vertical\b", "main-vertical"),
    (r"\bside\s+by\s+side\b", "vertical"),
    (r"\btop\s+(?:and\s+)?bottom\b", "horizontal"),
    (r"\bcapture\s+pane\b", "capture"),
    (r"\bsave\s+buffer\b", "save"),
]

_NAME_INTRO = {"named", "called", "name", "as"}
_PREPS = {"from", "to", "into", "in"}

# Every recognized surface word. Used both to spell-correct typos and to tell
# whether a token after a preposition is a keyword (so `into new` doesn't grab
# `new` as a session name).
_VOCAB = sorted(set(VERBS) | set(OBJECTS) | set(LAYOUTS) | set(_DIRWORDS) | MARKERS)
_KEYWORDS = set(_VOCAB) | set(_ONES) | _PREPS | _NAME_INTRO


@lru_cache(maxsize=1024)
def _correct_keyword(tok: str) -> str:
    """Nearest vocabulary word for a typo'd token (slit->split, sesison->session).

    Conservative: only whole alphabetic words of length >= 4 and a high cutoff,
    so real session names (dev, api, john) are left alone. Values captured after
    'to/from/into/called' never reach this function. Cached because the same
    tokens recur constantly and get_close_matches isn't free.
    """
    if tok in _KEYWORDS or not tok.isalpha() or len(tok) < 4:
        return tok
    m = difflib.get_close_matches(tok, _VOCAB, n=1, cutoff=0.82)
    return m[0] if m else tok


@dataclass
class Phrase:
    raw: str
    low: list[str]
    orig: list[str]
    verb: str | None = None
    objects: list[str] = field(default_factory=list)
    numbers: list[int] = field(default_factory=list)
    split_dir: str | None = None
    move_dir: str | None = None
    layout: str | None = None
    marker: bool = False
    prep: dict[str, str] = field(default_factory=dict)  # from/to/into/name
    leftover: list[str] = field(default_factory=list)

    def obj(self, *names: str) -> bool:
        return any(o in self.objects for o in names)


# --------------------------------------------------------------------------
# Feature extraction
# --------------------------------------------------------------------------

def _normalize(text: str) -> str:
    s = text.strip().lower()
    for pat, repl in _PHRASES:
        s = re.sub(pat, repl, s)
    return s


def _extract(raw: str) -> Phrase:
    low_full = _normalize(raw)
    # Keep original-case tokens aligned by re-tokenizing the raw text the same way,
    # but phrase-collapsing may change token count, so derive orig from low tokens
    # using a case lookup from the raw string where possible.
    low = re.findall(r"[\w\-.]+", low_full)
    raw_tokens = re.findall(r"[\w\-.]+", raw.strip())
    # Best-effort case map: match low tokens to raw tokens positionally when counts
    # line up, else fall back to the low (lowercase) token.
    orig = raw_tokens if len(raw_tokens) == len(low) else list(low)

    p = Phrase(raw=raw, low=low, orig=orig)
    consumed = [False] * len(low)

    i = 0
    while i < len(low):
        t = _correct_keyword(low[i])
        # prepositions grabbing a following value
        if t in _PREPS or t in _NAME_INTRO:
            consumed[i] = True
            is_intro = t in _NAME_INTRO
            nxt = low[i + 1] if i + 1 < len(low) else None
            # A name intro ('called X') takes anything; a plain preposition
            # ('into X') refuses a keyword so 'into new session' stays a keyword.
            nxt_is_kw = nxt is not None and _correct_keyword(nxt) in _KEYWORDS
            if nxt is not None and (is_intro or not nxt_is_kw):
                key = "name" if is_intro else ("into" if t in ("into", "in") else t)
                p.prep.setdefault(key, orig[i + 1])
                consumed[i + 1] = True  # don't let the value leak into the name
                i += 2
                continue
            i += 1
            continue
        # verb (first wins; later verb-words are consumed so they don't pollute names)
        if t in VERBS:
            if p.verb is None:
                p.verb = VERBS[t]
            consumed[i] = True
            i += 1
            continue
        # object
        if t in OBJECTS:
            p.objects.append(OBJECTS[t])
            consumed[i] = True
            i += 1
            continue
        # numbers (digit or word)
        if t.isdigit():
            p.numbers.append(int(t))
            consumed[i] = True
            i += 1
            continue
        if t in _ONES:
            p.numbers.append(_ONES[t])
            consumed[i] = True
            i += 1
            continue
        # layout
        if t in LAYOUTS:
            p.layout = LAYOUTS[t]
            consumed[i] = True
            i += 1
            continue
        # direction
        if t in _DIRWORDS:
            sd, md = _DIRWORDS[t]
            if sd and not p.split_dir:
                p.split_dir = sd
            if md and not p.move_dir:
                p.move_dir = md
            consumed[i] = True
            i += 1
            continue
        # context marker
        if t in MARKERS:
            p.marker = True
            consumed[i] = True
            i += 1
            continue
        i += 1

    # leftover = original-case tokens not consumed and not filler
    p.leftover = [
        orig[j] for j in range(len(low))
        if not consumed[j] and low[j] not in FILLER
    ]
    return p


def _name_from(p: Phrase) -> str | None:
    """New/target name from explicit intro or leftover tokens."""
    if "name" in p.prep:
        return p.prep["name"]
    if p.leftover:
        return " ".join(p.leftover)
    return None


# --------------------------------------------------------------------------
# Per-verb builders
# --------------------------------------------------------------------------

def _b_move(p: Phrase) -> Intent:
    name = p.prep.get("name")
    first = str(p.numbers[0]) if p.numbers else CURRENT

    # A bare trailing word is only a safe target when it's the *only* leftover
    # and there's no explicit name -> otherwise the input is ambiguous, so ask.
    def bare_target() -> str | None:
        if len(p.leftover) == 1 and not name:
            return p.leftover[0]
        return None

    if p.obj("pane"):
        dst = p.prep.get("to") or p.prep.get("into") or bare_target()
        if not dst:
            return clarify(p.raw, "Move the pane where? Try: 'move pane into backend'.",
                           reason="missing pane destination")
        return Intent(action="join-pane", pane=first, target_window=dst, raw=p.raw)

    # move a window
    src_session = p.prep.get("from", CURRENT)
    dst = p.prep.get("to") or p.prep.get("into")
    if not dst and not p.obj("session"):
        dst = bare_target()

    if dst:
        return Intent(action="move-window", source_session=src_session,
                      window=first, target_session=dst, raw=p.raw)

    # "move this window into a new session called X"
    if name and p.obj("session"):
        return Intent(action="move-window-new-session", source_session=src_session,
                      window=first, name=name, raw=p.raw)

    return clarify(
        p.raw,
        "Move the window where? Try: 'move window 2 to monitor' "
        "or 'move this window into new session called api'.",
        reason="missing window destination",
    )


def _b_kill(p: Phrase) -> Intent:
    if p.obj("pane"):
        tgt = str(p.numbers[0]) if p.numbers else (CURRENT if p.marker else None)
        return Intent(action="kill-pane", pane=tgt or CURRENT, raw=p.raw)
    if p.obj("window"):
        tgt = str(p.numbers[0]) if p.numbers else (CURRENT if p.marker else None)
        return Intent(action="kill-window", window=tgt or CURRENT, raw=p.raw)
    # default object is session; needs a name unless "current"
    name = p.prep.get("to") or (p.leftover[0] if p.leftover else None)
    if not name and p.marker:
        name = CURRENT
    if not name:
        return clarify(p.raw, "Kill which session? Try: 'kill session old'.",
                       reason="missing session target")
    return Intent(action="kill-session", session=name, raw=p.raw)


def _b_attach(p: Phrase) -> Intent:
    name = p.prep.get("to") or (p.leftover[0] if p.leftover else None)
    if not name:
        return clarify(p.raw, "Attach to which session? Try: 'attach dev'.",
                       reason="missing session target")
    return Intent(action="attach-session", session=name, raw=p.raw)


def _b_goto(p: Phrase) -> Intent:
    # navigate: window / pane by number, or switch to a session by name
    if p.obj("pane"):
        tgt = str(p.numbers[0]) if p.numbers else CURRENT
        return Intent(action="select-pane", pane=tgt, raw=p.raw)
    if p.obj("window"):
        tgt = str(p.numbers[0]) if p.numbers else CURRENT
        return Intent(action="select-window", window=tgt, raw=p.raw)
    if p.numbers:  # "goto 3" with no object -> window
        return Intent(action="select-window", window=str(p.numbers[0]), raw=p.raw)
    name = p.prep.get("to") or (p.leftover[0] if p.leftover else None)
    if not name:
        return clarify(p.raw, "Switch to what? Try: 'switch to dev' or 'goto window 2'.",
                       reason="missing target")
    return Intent(action="switch-client", session=name, raw=p.raw)


def _b_new(p: Phrase) -> Intent:
    name = _name_from(p)
    # "create monitoring session with four panes"
    if p.obj("session") and p.obj("pane") and p.numbers:
        return Intent(action="new-session-grid", name=name, count=p.numbers[0], raw=p.raw)
    count = p.numbers[0] if p.numbers else None
    if p.obj("window"):
        return Intent(action="new-window", name=name, count=count, raw=p.raw)
    # default: session
    return Intent(action="new-session", name=name, count=count, raw=p.raw)


def _b_rename(p: Phrase) -> Intent:
    # "rename X to Y" -> Y is the new name; otherwise the trailing word is.
    new = p.prep["to"] if "to" in p.prep else _name_from(p)
    if not new:
        return clarify(p.raw, "Rename to what? Try: 'rename window logs'.",
                       reason="missing new name")
    # Which one are we renaming? An explicit index wins, then a 'to' target.
    if p.numbers:
        old = str(p.numbers[0])
    elif "to" in p.prep and p.leftover:
        old = p.leftover[0]
    else:
        old = CURRENT
    if p.obj("session"):
        return Intent(action="rename-session", session=old, name=new, raw=p.raw)
    if p.obj("pane"):
        # tmux panes have no name; we set the pane title via select-pane -T.
        return Intent(action="rename-pane", pane=old, name=new, raw=p.raw)
    return Intent(action="rename-window", window=old, name=new, raw=p.raw)


def _b_split(p: Phrase) -> Intent:
    return Intent(action="split-window", direction=p.split_dir, raw=p.raw)


def _b_swap(p: Phrase) -> Intent:
    if len(p.numbers) >= 2:
        a, b = str(p.numbers[0]), str(p.numbers[1])
    elif p.numbers and "to" in p.prep:
        a, b = str(p.numbers[0]), p.prep["to"]
    else:
        return clarify(p.raw, "Swap which two? Try: 'swap windows 2 and 5'.",
                       reason="missing two targets")
    if p.obj("pane"):
        return Intent(action="swap-pane", pane=a, target_pane=b, raw=p.raw)
    return Intent(action="swap-window", window=a, target_window=b, raw=p.raw)


def _b_join(p: Phrase) -> Intent:
    dst = p.prep.get("into") or p.prep.get("to") or (p.leftover[0] if p.leftover else None)
    if not dst:
        return clarify(p.raw, "Join the pane into which window? Try: 'join pane into backend'.",
                       reason="missing destination window")
    src = str(p.numbers[0]) if p.numbers else CURRENT
    return Intent(action="join-pane", pane=src, target_window=dst, raw=p.raw)


def _b_break(p: Phrase) -> Intent:
    return Intent(action="break-pane", pane=CURRENT, raw=p.raw)


def _b_resize(p: Phrase) -> Intent:
    if not p.move_dir:
        return clarify(p.raw, "Resize which way? Try: 'resize pane left 5'.",
                       reason="missing resize direction")
    amount = p.numbers[0] if p.numbers else 5
    return Intent(action="resize-pane", direction=p.move_dir, count=amount, raw=p.raw)


def _b_list(p: Phrase) -> Intent:
    if p.obj("window"):
        return Intent(action="list-windows", raw=p.raw)
    if p.obj("pane"):
        return Intent(action="list-panes", raw=p.raw)
    return Intent(action="list-sessions", raw=p.raw)


def _b_link(p: Phrase) -> Intent:
    src = str(p.numbers[0]) if p.numbers else (p.prep.get("from") or CURRENT)
    dst = p.prep.get("to") or (p.leftover[0] if p.leftover else None)
    if not dst:
        return clarify(p.raw, "Link the window into which session? Try: 'link window 2 to logs'.",
                       reason="missing destination session")
    return Intent(action="link-window", window=src, target_session=dst, raw=p.raw)


def _b_reload(p: Phrase) -> Intent:
    return Intent(action="source-file", text="~/.tmux.conf", raw=p.raw)


def _b_capture(p: Phrase) -> Intent:
    return Intent(action="capture-pane", pane=CURRENT, raw=p.raw)


def _b_save(p: Phrase) -> Intent:
    path = p.prep.get("to") or (p.leftover[0] if p.leftover else "~/tmux-buffer.txt")
    return Intent(action="save-buffer", text=path, raw=p.raw)


def _b_display(p: Phrase) -> Intent:
    msg = " ".join(p.leftover) if p.leftover else "hello from tm"
    return Intent(action="display-message", text=msg, raw=p.raw)


def _b_layout(p: Phrase) -> Intent:
    return Intent(action="select-layout", layout=p.layout or "tiled", raw=p.raw)


def _b_nav(action: str):
    def build(p: Phrase) -> Intent:
        return Intent(action=action, raw=p.raw)
    return build


_BUILDERS = {
    "move": _b_move,
    "kill": _b_kill,
    "attach": _b_attach,
    "goto": _b_goto,
    "new": _b_new,
    "rename": _b_rename,
    "split": _b_split,
    "swap": _b_swap,
    "join": _b_join,
    "break": _b_break,
    "resize": _b_resize,
    "list": _b_list,
    "link": _b_link,
    "reload": _b_reload,
    "capture": _b_capture,
    "save": _b_save,
    "display": _b_display,
    "layout": _b_layout,
    "next": _b_nav("next-window"),
    "previous": _b_nav("previous-window"),
    "first": _b_nav("first-window"),
    "last": _b_nav("last-window"),
}


# --------------------------------------------------------------------------
# Batch pane rename (handled before normal tokenizing)
# --------------------------------------------------------------------------

_RENAMEISH = re.compile(r"\b(rename|renames?|renam|retitle|call|title|titles?|label)\b", re.I)
_PAIR = re.compile(r"(\d+)\s*=\s*([^\s,]+)")
_ALL = re.compile(r"\b(all|every|each)\b", re.I)
_AS_TEMPLATE = re.compile(r"\b(?:as|to|=)\s+(.+)$", re.I)


def _parse_pane_batch(text: str) -> Intent | None:
    """Detect batch pane renames; return None if this isn't one.

    Forms:
      rename panes 1=Pane1 2=Pane2 3=Pane-Three      (explicit map)
      rename all panes in this window as Pane-{n}     (template over all panes)
    """
    low = text.lower()
    if "pane" not in low or not _RENAMEISH.search(low):
        return None

    pairs = _PAIR.findall(text)
    if pairs:  # explicit index=title map
        return Intent(action="rename-panes", batch=[(i, t) for i, t in pairs], raw=text)

    if _ALL.search(low):  # template applied to every pane in the current window
        m = _AS_TEMPLATE.search(text)
        template = m.group(1).strip() if m else "Pane-{n}"
        return Intent(action="rename-panes", template=template, raw=text)

    return None


# --------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------

def parse(text: str) -> Intent:
    """Parse English into a structured Intent. Pure/offline/deterministic."""
    if not text or not text.strip():
        return clarify(text or "", "Say something like 'split vertically' or 'move window 2 to logs'.",
                       reason="missing command verb")

    batch = _parse_pane_batch(text)
    if batch is not None:
        return batch

    p = _extract(text)

    if p.verb is None:
        # No verb but a bare session name + nothing else is too ambiguous.
        return clarify(text, f"I couldn't find a tmux action in '{text.strip()}'. Try 'help'.",
                       reason="no recognizable action")

    builder = _BUILDERS.get(p.verb)
    if builder is None:  # pragma: no cover - VERBS and _BUILDERS are kept in sync
        return clarify(text, f"'{p.verb}' isn't wired up yet.",
                       reason="unsupported verb")
    return builder(p)

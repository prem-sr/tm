"""tm - a fast, offline, deterministic natural-language interface for tmux."""

from __future__ import annotations

from .executor import build, render
from .models import Intent
from .parser import parse

__version__ = "0.1.0"
__all__ = ["parse", "build", "render", "Intent", "__version__"]

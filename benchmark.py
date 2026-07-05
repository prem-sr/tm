#!/usr/bin/env python3
"""Micro-benchmark for the tm parser. Run: python benchmark.py"""

from __future__ import annotations

import time

from tm.executor import build
from tm.parser import parse

SAMPLES = [
    "move window 2 from dev to monitor",
    "move current window to logs",
    "split vertically",
    "rename session backend",
    "new session api",
    "kill session old",
    "swap windows 2 and 5",
    "create monitoring session with four panes",
    "resize pane left 5",
    "join pane into backend",
]


def _time(fn, n: int) -> float:
    start = time.perf_counter()
    for _ in range(n):
        for s in SAMPLES:
            fn(s)
    return (time.perf_counter() - start) / (n * len(SAMPLES)) * 1e6  # microseconds


def main() -> None:
    # cold: first parse of each (import + regex compile already warm here)
    cold_start = time.perf_counter()
    for s in SAMPLES:
        build(parse(s))
    cold = (time.perf_counter() - cold_start) / len(SAMPLES) * 1e6

    warm_parse = _time(parse, 2000)
    warm_full = _time(lambda s: build(parse(s)), 2000)

    print(f"cold  parse+build : {cold:8.1f} us/cmd")
    print(f"warm  parse only  : {warm_parse:8.1f} us/cmd")
    print(f"warm  parse+build : {warm_full:8.1f} us/cmd")
    print(f"({len(SAMPLES)} sample commands; targets: <20ms cold, <5ms warm)")


if __name__ == "__main__":
    main()

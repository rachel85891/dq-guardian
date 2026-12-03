"""Clock with a virtual mode: --fast and seed_demo advance time instead of sleeping, so durations stay realistic."""
from __future__ import annotations

import time

_virtual: float | None = None


def use_virtual(start: float | None = None) -> None:
    global _virtual
    _virtual = time.time() if start is None else float(start)


def use_real() -> None:
    global _virtual
    _virtual = None


def now() -> float:
    return time.time() if _virtual is None else _virtual


def sleep(seconds: float) -> None:
    global _virtual
    if _virtual is None:
        time.sleep(seconds)
    else:
        _virtual += seconds

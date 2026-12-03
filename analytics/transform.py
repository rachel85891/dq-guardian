"""transform.py: pure functions the pipeline uses (no I/O, easy to test)."""
from __future__ import annotations

from collections import Counter
from typing import Iterable, Sequence


def percentile(values: Sequence[float], p: float) -> float:
    """p-th percentile (0..100) with linear interpolation between closest ranks (same as numpy's default)."""
    if not values:
        raise ValueError("percentile of an empty sequence")
    if not 0 <= p <= 100:
        raise ValueError(f"p must be between 0 and 100, got {p}")
    ordered = sorted(values)
    rank = (len(ordered) - 1) * p / 100
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def find_loops(tool_calls: Iterable[tuple[str, str]]) -> int:
    """How many times the most repeated call (tool name + arguments) occurs in one turn; 0 for no calls.

    A healthy turn calls each (tool, args) once, so 1 is normal and 3+ means the agent is going in circles.
    """
    counts = Counter(tool_calls)
    return max(counts.values(), default=0)

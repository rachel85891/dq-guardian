"""tracing.py: one `observe()` context manager used by the agent loop.

Every observation is recorded locally (in memory, and appended to a JSONL file when `configure(path)` was
called) and, when Langfuse keys are set, sent to Langfuse as well: kinds `agent`, `generation`, `tool`.
Without keys everything still works and `python trace_view.py` shows the traces as a tree.
"""
from __future__ import annotations

import contextvars
import json
import os
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import clock
from .env import langfuse_configured

_current: contextvars.ContextVar[dict | None] = contextvars.ContextVar("span", default=None)
_attrs: contextvars.ContextVar[dict | None] = contextvars.ContextVar("attrs", default=None)
_trace_file: Path | None = None
_spans: dict[str, list[dict[str, Any]]] = {}
_lf_enabled = True          # seed_demo turns this off: Langfuse cannot take our virtual timestamps


def configure(path: str | Path | None) -> None:
    global _trace_file
    _trace_file = Path(path) if path else None
    if _trace_file:
        _trace_file.parent.mkdir(parents=True, exist_ok=True)


def disable_langfuse() -> None:
    global _lf_enabled
    _lf_enabled = False


def _lf() -> Any:
    if not (_lf_enabled and langfuse_configured()):
        return None
    from langfuse import get_client
    return get_client()


def flush() -> None:
    client = _lf()
    if client:
        client.flush()


def spans_for(trace_id: str) -> list[dict[str, Any]]:
    return _spans.pop(trace_id, [])


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds")


class Handle:
    """What the `with observe(...) as h` body gets: h.update(output=..., usage_details=..., level=...)."""

    def __init__(self, rec: dict, lf_span: Any) -> None:
        self.rec, self._lf_span, self.trace_id = rec, lf_span, rec["trace_id"]

    def update(self, **fields: Any) -> None:
        for key, value in fields.items():
            self.rec[{"usage_details": "usage", "cost_details": "cost"}.get(key, key)] = value
        if self._lf_span is not None:
            try:
                self._lf_span.update(**fields)
            except Exception:       # observability must never break the agent
                pass


@contextmanager
def propagate(user_id: str, session_id: str) -> Iterator[None]:
    token = _attrs.set({"user_id": user_id, "session_id": session_id})
    try:
        with ExitStack() as stack:
            if _lf():
                from langfuse import propagate_attributes
                stack.enter_context(propagate_attributes(user_id=user_id, session_id=session_id))
            yield
    finally:
        _attrs.reset(token)


@contextmanager
def observe(kind: str, name: str, *, input: Any = None, **fields: Any) -> Iterator[Handle]:
    parent = _current.get()
    rec = {"trace_id": parent["trace_id"] if parent else uuid.uuid4().hex, "id": uuid.uuid4().hex[:16],
           "parent_id": parent["id"] if parent else None, "type": kind, "name": name, "start": _iso(clock.now()),
           "level": "DEFAULT", "status_message": None, "input": input, "output": None, **(_attrs.get() or {})}
    started = clock.now()
    with ExitStack() as stack:
        lf_span, client = None, _lf()
        if client:
            lf_span = stack.enter_context(client.start_as_current_observation(
                as_type=kind, name=name, input=input, **{k: v for k, v in fields.items() if v is not None}))
            if parent is None:
                rec["trace_id"] = client.get_current_trace_id() or rec["trace_id"]
        rec.update({("usage" if k == "usage_details" else "cost" if k == "cost_details" else k): v
                    for k, v in fields.items()})
        token = _current.set(rec)
        handle = Handle(rec, lf_span)
        try:
            yield handle
        except BaseException as exc:
            handle.update(level="ERROR", status_message=repr(exc))
            raise
        finally:
            _current.reset(token)
            rec["duration_s"] = round(clock.now() - started, 4)
            _spans.setdefault(rec["trace_id"], []).append(rec)
            if _trace_file:
                with _trace_file.open("a", encoding="utf-8") as handle_file:
                    handle_file.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def trace_url(trace_id: str) -> str | None:
    base = os.getenv("LANGFUSE_BASE_URL") or os.getenv("LANGFUSE_HOST")
    return f"{base.rstrip('/')}/trace/{trace_id}" if base and langfuse_configured() else None

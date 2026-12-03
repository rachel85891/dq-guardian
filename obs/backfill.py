"""backfill.py: send recorded traces to Langfuse with their ORIGINAL timestamps.

The Langfuse SDK stamps observations with the real clock, and its old HTTP ingestion API was removed on
2026-11-16. What still works is OpenTelemetry: we create each span on the SDK's own tracer with an explicit
start/end time and the `langfuse.*` attributes, and Langfuse stores those times. This uses the SDK's private
`_otel_tracer`, so it may need adjusting after a major SDK upgrade.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

from .env import langfuse_configured


def _ns(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1e9)


def _attrs(rec: dict, root: bool) -> dict[str, Any]:
    a: dict[str, Any] = {
        "langfuse.observation.type": rec["type"],
        "langfuse.observation.level": rec["level"],
        "langfuse.observation.input": json.dumps(rec["input"], default=str),
        "langfuse.observation.output": json.dumps(rec["output"], default=str),
        "langfuse.observation.metadata.agent_version": str((rec.get("metadata") or {}).get("agent_version", "")),
    }
    if rec.get("status_message"):
        a["langfuse.observation.status_message"] = rec["status_message"]
    if rec["type"] == "generation":
        a["langfuse.observation.model.name"] = rec.get("model") or ""
        a["langfuse.observation.usage_details"] = json.dumps(rec.get("usage") or {})
        a["langfuse.observation.cost_details"] = json.dumps(rec.get("cost") or {})
    if root:
        a.update({"langfuse.trace.name": rec["name"], "langfuse.trace.tags": ["seed_demo"],
                  "user.id": rec.get("user_id") or "", "session.id": rec.get("session_id") or ""})
    return a


def backfill(trace_file: str | Path) -> int:
    """Send every trace in the JSONL file; returns the number of observations created."""
    if not langfuse_configured():
        return 0
    from langfuse import get_client
    client = get_client()
    tracer = client._otel_tracer
    by_trace: dict[str, list[dict]] = defaultdict(list)
    for line in Path(trace_file).read_text("utf-8").splitlines():
        rec = json.loads(line)
        by_trace[rec["trace_id"]].append(rec)
    count = 0
    for n, (trace_id, recs) in enumerate(by_trace.items(), 1):
        recs.sort(key=lambda r: (r["parent_id"] is not None, r["start"]))   # root first, then by time
        made: dict[str, Any] = {}
        pending: list[tuple[Any, int]] = []
        for rec in recs:
            if rec["parent_id"] is None:
                anchor = SpanContext(int(trace_id, 16), int(rec["id"], 16) or 1, True, TraceFlags(1))
                ctx = trace.set_span_in_context(NonRecordingSpan(anchor))
            else:
                ctx = trace.set_span_in_context(made[rec["parent_id"]])
            start = _ns(rec["start"])
            span = tracer.start_span(rec["name"], context=ctx, start_time=start, attributes=_attrs(rec, rec["parent_id"] is None))
            made[rec["id"]] = span
            pending.append((span, start + int(rec["duration_s"] * 1e9)))
            count += 1
        for span, end in reversed(pending):
            span.end(end_time=end)
        if n % 20 == 0:          # small batches: one big export timed out and silently dropped the oldest days
            client.flush()
    client.flush()
    return count

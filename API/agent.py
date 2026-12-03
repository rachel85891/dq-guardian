"""API agent: wires the hand-written harness together."""
from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple

from obs import tracing
from shared.config import EFFORT, MODEL
from shared.domain import Domain

from .harness import context, loop
from .harness.history import History
from .harness.tokens import Meter

_USAGE_KEYS = ("input", "cache_read", "cache_write", "output", "calls", "cost_usd")


class HistoryMarker(NamedTuple):
    n_records: int
    digest: str


class APIAgent:
    def __init__(self, state_dir: str | Path, client: Any = None, *, user_id: str = "anonymous",
                 session_id: str = "local", store: Any = None, agent_version: str = "1.0",
                 system_extra: str = "") -> None:
        if client is None:
            import anthropic
            client = anthropic.Anthropic(max_retries=4)
        self.client = client
        self.user_id, self.session_id, self.store, self.agent_version = user_id, session_id, store, agent_version
        self.system = ([*context.SYSTEM[:-1], {**context.SYSTEM[-1], "text": context.SYSTEM[-1]["text"] + system_extra}]
                       if system_extra else context.SYSTEM)
        self.domain = Domain(state_dir, Path(state_dir) / "data")
        self.history = History(Path(state_dir) / "history.jsonl")
        self.meter = Meter()

    def turn(self, text: str) -> dict[str, Any]:
        result = loop.run_turn(self.client, MODEL, self.history, self.domain, self.meter, text, EFFORT,
                               user_id=self.user_id, session_id=self.session_id, system=self.system,
                               agent_version=self.agent_version)
        usage = self.meter.turns[-1]
        spans = tracing.spans_for(result.trace_id)
        if self.store is not None:
            from db import store as db_store
            db_store.save_turn(self.store, session_id=self.session_id, user_id=self.user_id, trace_id=result.trace_id,
                               question=text, answer=result.text, spans=spans, agent_version=self.agent_version)
        return {"text": result.text, "tools": result.tools_used, "stop_reason": result.stop_reason,
                **{k: usage[k] for k in _USAGE_KEYS}}

    def close(self) -> HistoryMarker:
        n = len(self.history.records)
        return HistoryMarker(n, self.history.fingerprint(n))

    def history_ok(self, marker: HistoryMarker) -> bool:
        """After a new instance's first turn: the earlier records are byte-identical and new ones were appended."""
        return (marker.n_records > 0 and len(self.history.records) > marker.n_records
                and self.history.fingerprint(marker.n_records) == marker.digest)

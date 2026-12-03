"""mock_llm.py: stand-in for anthropic.Anthropic(), so the exercise needs no API key.

Token counts come from the real request size (tools + system + messages), so anything that changes the context
changes the bill. Latency and failures are random but seeded. The mock only parallelises tool calls when the system
prompt asks for it (`PARALLEL_MARKER`), which is how a real model behaves with that instruction.
"""
from __future__ import annotations

import json
import math
import random
from types import SimpleNamespace
from typing import Any

from . import clock

PARALLEL_MARKER = "in parallel"
CHARS_PER_TOKEN = 3.5

# seconds: (base, sigma of the lognormal noise). profile_table reads a CSV from disk: the slow external tool.
TOOL_LATENCY = {"profile_table": (2.2, 0.45), "run_check": (0.9, 0.4), "add_rule": (0.12, 0.3), "list_rules": (0.05, 0.3),
                "log_incident": (0.15, 0.3), "list_incidents": (0.06, 0.3), "remember": (0.08, 0.3), "recall": (0.07, 0.3)}


def _block(**fields: Any) -> SimpleNamespace:
    obj = SimpleNamespace(**fields)
    obj.model_dump = lambda **_: dict(fields)
    return obj


def _intent(text: str) -> list[tuple[str, dict]]:
    t = text.lower()
    o = {"table": "orders"}
    if "profile" in t:
        return [("profile_table", o)]
    if "add rules" in t:
        return [("add_rule", {**o, "column": "customer_id", "rule": "not_null"}),
                ("add_rule", {**o, "column": "amount", "rule": "min", "value": "0"}),
                ("add_rule", {**o, "column": "order_id", "rule": "unique"}), ("run_check", o)]
    if "remember two things" in t:
        return [("remember", {"key": "orders_owner", "value": "Dana"}),
                ("remember", {"key": "severity_threshold", "value": "high"}),
                ("log_incident", {**o, "severity": "high", "summary": "duplicate order_id"})]
    if "what do you remember" in t:
        return [("recall", {})]
    if "re-run" in t:
        return [("list_rules", o), ("run_check", o)]
    if "severity_threshold" in t:
        return [("remember", {"key": "severity_threshold", "value": "medium"})]
    if "null customer" in t:
        return [("log_incident", {**o, "severity": "medium", "summary": "null customer_ids"})]
    if "open incidents" in t:
        return [("list_incidents", {})]
    return [("list_rules", o)]


class MockClient:
    """`client.messages.create(...)` with the same response shape as the real SDK."""

    def __init__(self, seed: int = 0, error_rate: float = 0.12, latency_mult: float = 1.0) -> None:
        self.seed, self.error_rate, self.latency_mult = seed, error_rate, latency_mult
        self.messages = self

    # -- helpers --------------------------------------------------------------------------------------------
    def _turn_start(self, messages: list[dict]) -> int:
        starts = [i for i, m in enumerate(messages) if m["role"] == "user" and _is_prompt(m)]
        return starts[-1]

    def _rng(self, *key: Any) -> random.Random:
        return random.Random(":".join(map(str, (self.seed, *key))))

    def tool_delay(self, name: str) -> float:
        base, sigma = TOOL_LATENCY.get(name, (0.1, 0.3))
        return base * self.latency_mult * self._latency_noise(name, sigma)

    def _latency_noise(self, *key: Any) -> float:
        self._n = getattr(self, "_n", 0) + 1
        return math.exp(self._rng("lat", self._n, *key).gauss(0, key[-1]))

    # -- the API --------------------------------------------------------------------------------------------
    def create(self, *, model: str, messages: list[dict], system: list[dict], tools: list[dict] | None = None,
               max_tokens: int = 0, **_: Any) -> Any:
        in_tokens = math.ceil(len(json.dumps([tools, system, messages])) / CHARS_PER_TOKEN)
        start = self._turn_start(messages)
        user_text = _prompt_text(messages[start])
        done = [b for m in messages[start + 1:] if m["role"] == "assistant"
                for b in m["content"] if b["type"] == "tool_use"]
        results = [b for m in messages[start + 1:] if m["role"] == "user" for b in m["content"]]
        turn_rng = self._rng("turn", start, user_text)
        plan = _intent(user_text)
        bad = 0
        if turn_rng.random() < self.error_rate:
            bad = 4 if turn_rng.random() < 0.25 else 1           # a few turns get stuck repeating the same mistake
        attempts = [(plan[0][0], {**plan[0][1], "table": "order"})] * bad if "table" in plan[0][1] else []
        parallel = PARALLEL_MARKER in " ".join(s.get("text", "") for s in system)
        if len(done) < len(attempts):                              # still repeating the typo
            calls = [attempts[len(done)]]
        else:
            ok_done = max(0, len(done) - len(attempts))
            remaining = plan[ok_done:]
            calls = remaining if parallel else remaining[:1]
        if calls:
            blocks = [_block(type="tool_use", id=f"toolu_{start}_{len(done) + i}", name=n, input=a)
                      for i, (n, a) in enumerate(calls)]
            out_tokens = 25 + sum(30 + len(json.dumps(a)) // 3 for _, a in calls)
            stop = "tool_use"
        else:
            summary = " | ".join(str(r.get("content", ""))[:60] for r in results[-3:] if r.get("type") == "tool_result")
            blocks = [_block(type="text", text=f"Done. {summary}")]
            out_tokens = 20 + len(blocks[0].text) // 4
            stop = "end_turn"
        seconds = (0.5 + out_tokens / 55 + in_tokens / 14000) * self.latency_mult * self._latency_noise("gen", 0.25)
        clock.sleep(seconds)
        usage = SimpleNamespace(input_tokens=in_tokens, output_tokens=out_tokens,
                                cache_read_input_tokens=0, cache_creation_input_tokens=0)
        return SimpleNamespace(content=blocks, stop_reason=stop, usage=usage)


def _is_prompt(message: dict) -> bool:
    content = message["content"]
    return isinstance(content, str) or all(b.get("type") != "tool_result" for b in content)


def _prompt_text(message: dict) -> str:
    content = message["content"]
    text = content if isinstance(content, str) else " ".join(b.get("text", "") for b in content)
    return text.split("</context>")[-1].strip()

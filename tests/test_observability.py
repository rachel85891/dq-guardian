import sqlite3

import pytest
from conftest import FakeClient, resp, text, tool_use

from analytics.transform import find_loops, percentile
from API.harness import loop
from API.harness.history import History
from API.harness.tokens import Meter
from db import store
from obs import clock, tracing


@pytest.mark.parametrize("values,p,expected", [([1, 2, 3, 4], 50, 2.5), ([1, 2, 3, 4], 0, 1), ([1, 2, 3, 4], 100, 4),
                                               ([3, 1, 4, 1, 5, 9, 2, 6], 95, 7.95), ([7], 99, 7)])
def test_percentile(values, p, expected):
    assert percentile(values, p) == pytest.approx(expected)


def test_percentile_rejects_bad_input():
    with pytest.raises(ValueError):
        percentile([], 50)
    with pytest.raises(ValueError):
        percentile([1], 101)


def test_find_loops():
    assert find_loops([]) == 0
    assert find_loops([("a", "1"), ("b", "1")]) == 1
    assert find_loops([("a", "1"), ("a", "1"), ("a", "2"), ("a", "1")]) == 3


def _turn(domain, tmp_path, script):
    clock.use_virtual(1_700_000_000)
    try:
        result = loop.run_turn(FakeClient(script), "m", History(tmp_path / "h.jsonl"), domain, Meter(), "profile orders",
                               user_id="u1", session_id="s1")
    finally:
        clock.use_real()
    return result, tracing.spans_for(result.trace_id)


def test_turn_produces_agent_generation_and_tool_observations(domain, tmp_path):
    _, spans = _turn(domain, tmp_path, [resp([tool_use(1, "profile_table", table="orders")], "tool_use"),
                                        resp([text("ok")], "end_turn")])
    assert sorted(s["type"] for s in spans) == ["agent", "generation", "generation", "tool"]
    assert {s["user_id"] for s in spans} == {"u1"} and {s["session_id"] for s in spans} == {"s1"}
    gen = next(s for s in spans if s["type"] == "generation")
    assert gen["usage"]["input"] == 100 and gen["cost"]["total"] > 0


def test_tool_error_is_marked_error(domain, tmp_path):
    _, spans = _turn(domain, tmp_path, [resp([tool_use(1, "profile_table", table="nope")], "tool_use"),
                                        resp([text("sorry")], "end_turn")])
    tool = next(s for s in spans if s["type"] == "tool")
    assert tool["level"] == "ERROR" and "unknown table" in tool["status_message"]


def test_save_turn_is_one_transaction_with_trace_id(domain, tmp_path):
    result, spans = _turn(domain, tmp_path, [resp([tool_use(1, "recall")], "tool_use"), resp([text("done")], "end_turn")])
    conn = store.connect(tmp_path / "t.db")
    store.save_turn(conn, session_id="s1", user_id="u1", trace_id=result.trace_id, question="q", answer="a", spans=spans)
    assert [r["role"] for r in conn.execute("select role from messages order by id")] == ["user", "assistant"]
    assert {r["trace_id"] for r in conn.execute("select trace_id from messages")} == {result.trace_id}
    assert conn.execute("select count(*) from steps").fetchone()[0] == 3
    assert conn.execute("select turns from conversations").fetchone()[0] == 1
    store.save_turn(conn, session_id="s1", user_id="u1", trace_id="t2", question="q", answer="a",
                    spans=[{**s, "trace_id": "t2"} for s in spans])
    assert conn.execute("select turns from conversations").fetchone()[0] == 2


def test_save_turn_rolls_back_on_failure(domain, tmp_path):
    result, spans = _turn(domain, tmp_path, [resp([text("done")], "end_turn")])
    conn = store.connect(tmp_path / "t.db")
    store.save_turn(conn, session_id="s1", user_id="u1", trace_id=result.trace_id, question="q", answer="a", spans=spans)
    with pytest.raises(sqlite3.IntegrityError):    # same trace_id again: turns.trace_id is the primary key
        store.save_turn(conn, session_id="s1", user_id="u1", trace_id=result.trace_id, question="q2", answer="a2", spans=spans)
    assert conn.execute("select count(*) from messages").fetchone()[0] == 2
    assert conn.execute("select turns from conversations").fetchone()[0] == 1


def test_mock_run_end_to_end(tmp_path):
    from simulate import run_conversation
    conn = store.connect(tmp_path / "e.db")
    clock.use_virtual()
    try:
        out = run_conversation(conn, tmp_path / "state", session_id="s", user_id="u", seed=3,
                               texts=["Profile the orders table and tell me what looks wrong.", "List the open incidents."])
    finally:
        clock.use_real()
    assert len(out) == 2 and conn.execute("select count(*) from turns").fetchone()[0] == 2

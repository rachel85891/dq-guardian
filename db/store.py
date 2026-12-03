"""store.py: SQLite persistence for conversations (schema in schema.sql)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(path: str | Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text("utf-8"))
    return conn


def save_turn(conn: sqlite3.Connection, *, session_id: str, user_id: str, trace_id: str, question: str, answer: str,
              spans: list[dict[str, Any]], agent_version: str = "1.0") -> None:
    """Persist one finished turn in a single transaction.

    Writes two `messages` rows (question, answer), one `steps` row per generation/tool observation, one `turns`
    summary row, and creates or updates the `conversations` row. Every row carries `trace_id`, the id of the
    Langfuse trace (or of the local trace when there are no keys). If anything fails, nothing is written.
    """
    root = next(s for s in spans if s["parent_id"] is None)
    steps = sorted((s for s in spans if s["type"] in ("generation", "tool")), key=lambda s: s["start"])
    started, ended = root["start"], _end(root)
    cost = sum((s.get("cost") or {}).get("total", 0.0) for s in steps)
    tok_in = sum((s.get("usage") or {}).get("input", 0) for s in steps)
    tok_out = sum((s.get("usage") or {}).get("output", 0) for s in steps)
    errors = sum(1 for s in steps if s["level"] == "ERROR")
    with conn:  # one transaction: commit on success, rollback on any exception
        conn.execute(
            "INSERT INTO conversations(session_id, user_id, agent_version, started_at, updated_at, turns, "
            "total_cost_usd, total_seconds) VALUES (?,?,?,?,?,1,?,?) "
            "ON CONFLICT(session_id) DO UPDATE SET updated_at=excluded.updated_at, turns=turns+1, "
            "total_cost_usd=total_cost_usd+excluded.total_cost_usd, total_seconds=total_seconds+excluded.total_seconds",
            (session_id, user_id, agent_version, started, ended, cost, root["duration_s"]))
        conn.executemany(
            "INSERT INTO messages(session_id, role, content, trace_id, created_at) VALUES (?,?,?,?,?)",
            [(session_id, "user", question, trace_id, started), (session_id, "assistant", answer, trace_id, ended)])
        conn.executemany(
            "INSERT INTO steps(session_id, trace_id, step_no, kind, name, started_at, duration_s, input_tokens, "
            "output_tokens, cost_usd, status, error_message, args_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(session_id, trace_id, n, s["type"], s["name"], s["start"], s["duration_s"],
              (s.get("usage") or {}).get("input", 0), (s.get("usage") or {}).get("output", 0),
              (s.get("cost") or {}).get("total", 0.0), "error" if s["level"] == "ERROR" else "ok",
              s["status_message"], json.dumps(s["input"], sort_keys=True) if s["type"] == "tool" else None)
             for n, s in enumerate(steps, 1)])
        conn.execute(
            "INSERT INTO turns(trace_id, session_id, user_id, agent_version, started_at, duration_s, cost_usd, "
            "n_steps, n_errors, input_tokens, output_tokens) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (trace_id, session_id, user_id, agent_version, started, root["duration_s"], cost, len(steps), errors,
             tok_in, tok_out))


def _end(span: dict[str, Any]) -> str:
    from datetime import datetime, timedelta
    return (datetime.fromisoformat(span["start"]) + timedelta(seconds=span["duration_s"])).isoformat(timespec="milliseconds")

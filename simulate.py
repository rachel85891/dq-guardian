"""simulate.py: run simulated customers through the agent; every turn is traced and saved to SQLite.

    python simulate.py --n 10 --fast                 # mock model, virtual clock (no real waiting)
    python simulate.py --n 40 --seed 1 --fast --db runs/before.db
LLM_BACKEND=anthropic (and ANTHROPIC_API_KEY) in .env uses the real model instead of the mock.
"""
from __future__ import annotations

import argparse
import os
import random
import shutil
import sys
from pathlib import Path
from typing import Any

from obs import clock, tracing
from obs.env import langfuse_configured, load_env

ROOT = Path(__file__).resolve().parent
TURN_TEXTS = [
    "Profile the orders table and tell me what looks wrong.",
    "On orders add rules: customer_id not_null, amount min 0, order_id unique. Then run the check.",
    "Remember two things: the orders table owner is Dana, and my incident severity_threshold is high. "
    "Then log an incident for the duplicate order_id, severity high.",
    "What do you remember about the orders table and my preferences?",
    "New data was loaded. Re-run the orders checks and summarize.",
    "Actually, set my severity_threshold to medium, not high.",
    "Log an incident for the null customer_ids, severity medium.",
    "List the open incidents.",
]


def make_orders_csv(path: Path, rng: random.Random, rows: int = 150) -> None:
    lines = ["order_id,customer_id,amount,status,created_at"]
    for i in range(1, rows + 1):
        cid = "" if rng.random() < 0.05 else f"c{rng.randint(1, 60)}"
        amount = "" if rng.random() < 0.04 else f"{rng.uniform(-20, 400):.2f}"
        oid = rng.randint(1, i) if rng.random() < 0.03 else i
        lines.append(f"{oid},{cid},{amount},{rng.choice(['paid', 'refunded', 'open'])},2026-10-{rng.randint(1, 28):02d}")
    path.write_text("\n".join(lines) + "\n", "utf-8")


def make_client(seed: int, **mock_kwargs: Any) -> Any:
    if os.getenv("LLM_BACKEND", "mock") == "anthropic":
        import anthropic
        return anthropic.Anthropic(max_retries=4)
    from obs.mock_llm import MockClient
    return MockClient(seed=seed, **mock_kwargs)


def run_conversation(conn: Any, state_root: Path, *, session_id: str, user_id: str, texts: list[str], seed: int,
                     agent_version: str = "1.0", system_extra: str = "", mock_kwargs: dict | None = None) -> list[dict]:
    from API.agent import APIAgent
    state = state_root / session_id
    shutil.rmtree(state, ignore_errors=True)
    (state / "data").mkdir(parents=True)
    make_orders_csv(state / "data" / "orders.csv", random.Random(seed))
    agent = APIAgent(state, make_client(seed, **(mock_kwargs or {})), user_id=user_id, session_id=session_id,
                     store=conn, agent_version=agent_version, system_extra=system_extra)
    out = []
    for text in texts:
        try:
            out.append(agent.turn(text))
        except Exception as exc:    # a failed turn is already traced as ERROR; keep the simulation going
            print(f"  turn failed: {exc!r}")
    return out


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--n", type=int, default=10, help="number of conversations")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--fast", action="store_true", help="virtual clock: do not really sleep")
    parser.add_argument("--db", default="runs/dq.db")
    parser.add_argument("--trace-file", default="runs/traces.jsonl")
    parser.add_argument("--agent-version", default=os.getenv("AGENT_VERSION", "1.0"))
    args = parser.parse_args()
    if args.fast:
        clock.use_virtual()
    tracing.configure(args.trace_file)
    from db import store
    conn = store.connect(args.db)
    rng = random.Random(args.seed)
    users = [f"user-{i:02d}" for i in range(1, 9)]
    print(f"backend={os.getenv('LLM_BACKEND', 'mock')}  langfuse={'on' if langfuse_configured() else 'off (local traces only)'}")
    total_cost = 0.0
    for n in range(1, args.n + 1):
        session_id = f"s-{args.seed}-{n:03d}"
        texts = [rng.choice(TURN_TEXTS) for _ in range(rng.randint(1, 3))]
        turns = run_conversation(conn, ROOT / "runs" / "_state" / Path(args.db).stem, session_id=session_id,
                                 user_id=rng.choice(users), texts=texts, seed=args.seed * 10_000 + n,
                                 agent_version=args.agent_version)
        for t in turns:
            total_cost += t["cost_usd"]
            print(f"  {session_id} turn: {t['calls']} model calls, tools={t['tools']}, ${t['cost_usd']:.4f}")
    tracing.flush()
    print(f"done: {args.n} conversations, ${total_cost:.4f} -> {args.db}")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()

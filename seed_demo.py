"""seed_demo.py: two weeks of simulated history in runs/demo.db (dated in the past, via the virtual clock).

Two events are hidden in it for the pipeline report to find: one day where something broke, and a new agent
version. The history goes to SQLite and, when Langfuse keys are set, to Langfuse with its original dates
(obs/backfill.py, via OpenTelemetry). Use --no-langfuse to skip that.
"""
from __future__ import annotations

import random
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from obs import clock, tracing
from obs.env import langfuse_configured, load_env
from simulate import TURN_TEXTS, run_conversation

DAYS = 14
BROKEN_DAY = 8            # index of the day the CSV store was slow and the model got flaky
NEW_VERSION_FROM = 10     # first day of agent version 1.1
BLOATED_PROMPT = (" Policy appendix: " + "Always restate the table name, the rule list and the full incident history "
                  "before answering, quote every rule in full, and add a short data-quality glossary. " * 14)


def main() -> None:
    load_env()
    db_path, state_root = Path("runs/demo.db"), Path("runs/_state/demo")
    for suffix in ("", "-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    Path("runs/demo_traces.jsonl").unlink(missing_ok=True)
    tracing.disable_langfuse()
    tracing.configure("runs/demo_traces.jsonl")
    from db import store
    conn = store.connect(db_path)
    rng = random.Random(42)
    today = datetime.now(timezone.utc).date()
    for d in range(DAYS):
        day = today - timedelta(days=DAYS - d)
        broken = d == BROKEN_DAY
        v2 = d >= NEW_VERSION_FROM
        for n in range(rng.randint(10, 14)):
            clock.use_virtual(datetime.combine(day, time(8), timezone.utc).timestamp() + rng.uniform(0, 12 * 3600))
            run_conversation(conn, state_root, session_id=f"d{d:02d}-{n:02d}", user_id=f"user-{rng.randint(1, 8):02d}",
                             texts=[rng.choice(TURN_TEXTS) for _ in range(rng.randint(1, 3))], seed=d * 100 + n,
                             agent_version="1.1" if v2 else "1.0", system_extra=BLOATED_PROMPT if v2 else "",
                             mock_kwargs={"error_rate": 0.55, "latency_mult": 3.0} if broken else {})
    n_turns = conn.execute("select count(*) from turns").fetchone()[0]
    print(f"seeded {n_turns} turns over {DAYS} days -> {db_path}")
    if "--no-langfuse" not in sys.argv and langfuse_configured():
        from obs.backfill import backfill
        print(f"sent {backfill('runs/demo_traces.jsonl')} observations to Langfuse with original timestamps")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()

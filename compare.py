"""compare.py: before/after table plus a quality check.   python compare.py runs/before.db runs/after.db

Quality check: both runs use the same seed, so turn k of conversation n asks the same thing. For every such turn
the set of successful (tool, arguments) calls must be identical, i.e. the optimised agent did the same work.
"""
import sys
from collections import defaultdict

from analytics.transform import percentile
from db import store


def successful_calls(conn):
    out = defaultdict(set)
    rows = conn.execute("select t.session_id, t.started_at, s.name, s.args_json, s.status from steps s join turns t "
                        "using(trace_id) where s.kind='tool' order by t.started_at, s.step_no").fetchall()
    order = {}
    for r in rows:
        key = (r["session_id"], r["started_at"])
        order.setdefault(r["session_id"], [])
        if key[1] not in order[r["session_id"]]:
            order[r["session_id"]].append(key[1])
        turn_no = order[r["session_id"]].index(key[1])
        if r["status"] == "ok":
            out[(r["session_id"], turn_no)].add((r["name"], r["args_json"]))
    return out


def metrics(conn):
    t = [dict(r) for r in conn.execute("select * from turns")]
    lat = [r["duration_s"] for r in t]
    n = len(t)
    return {"turns": n, "steps/turn (model+tool)": sum(r["n_steps"] for r in t) / n,
            "input tokens/turn": sum(r["input_tokens"] for r in t) / n, "cost $/turn": sum(r["cost_usd"] for r in t) / n,
            "total cost $": sum(r["cost_usd"] for r in t), "p50 s": percentile(lat, 50), "p95 s": percentile(lat, 95),
            "turns with tool error %": 100 * sum(r["n_errors"] > 0 for r in t) / n}


before, after = (store.connect(p) for p in sys.argv[1:3])
mb, ma = metrics(before), metrics(after)
print(f"{'':26}{'before':>12}{'after':>12}{'change':>9}")
for k in mb:
    pct = f"{100 * (ma[k] - mb[k]) / mb[k]:+.0f}%" if mb[k] else ""
    print(f"{k:26}{mb[k]:>12.4f}{ma[k]:>12.4f}{pct:>9}")
cb, ca = successful_calls(before), successful_calls(after)
keys = set(cb) | set(ca)
same = sum(cb.get(k) == ca.get(k) for k in keys)
print(f"\nquality: {same}/{len(keys)} turns made exactly the same successful tool calls before and after")
for k in sorted(keys)[:5]:
    if cb.get(k) != ca.get(k):
        print("  differs:", k, "only before:", cb.get(k, set()) - ca.get(k, set()), "only after:", ca.get(k, set()) - cb.get(k, set()))

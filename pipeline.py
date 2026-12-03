"""pipeline.py: SQLite -> snapshot (text + HTML).  python pipeline.py --db runs/demo.db

Prints KPIs, a per-step table (slowest / most expensive), a per-day table and a per-version table, and writes
<db>.html. Warns when the last day's p95 latency is more than twice the median of the earlier days.
"""
from __future__ import annotations

import argparse
import html
import sys
from collections import defaultdict
from pathlib import Path

from analytics.transform import find_loops, percentile
from db import store


def load(conn):
    turns = [dict(r) for r in conn.execute("SELECT * FROM turns ORDER BY started_at")]
    steps = [dict(r) for r in conn.execute("SELECT * FROM steps ORDER BY trace_id, step_no")]
    return turns, steps


def summarize(turns: list[dict], steps: list[dict]) -> dict:
    by_name: dict[str, list[dict]] = defaultdict(list)
    calls_by_trace: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for s in steps:
        by_name[s["name"]].append(s)
        if s["kind"] == "tool":
            calls_by_trace[s["trace_id"]].append((s["name"], s["args_json"] or ""))
    step_rows = [{"name": n, "kind": rows[0]["kind"], "calls": len(rows),
                  "avg_s": sum(r["duration_s"] for r in rows) / len(rows),
                  "p95_s": percentile([r["duration_s"] for r in rows], 95),
                  "errors": sum(r["status"] == "error" for r in rows), "cost": sum(r["cost_usd"] for r in rows)}
                 for n, rows in by_name.items()]
    days: dict[str, list[dict]] = defaultdict(list)
    versions: dict[str, list[dict]] = defaultdict(list)
    for t in turns:
        days[t["started_at"][:10]].append(t)
        versions[t["agent_version"]].append(t)
    day_rows = [_group(d, rows) for d, rows in sorted(days.items())]
    version_rows = [_group(v, rows) for v, rows in sorted(versions.items())]
    loops = [find_loops(c) for c in calls_by_trace.values()]
    return {"turns": _group("all", turns), "steps": step_rows, "days": day_rows, "versions": version_rows,
            "sessions": len({t["session_id"] for t in turns}), "looping_turns": sum(1 for n in loops if n >= 3),
            "max_loop": max(loops, default=0),
            "slowest": max(step_rows, key=lambda r: r["avg_s"], default=None),
            "priciest": max(step_rows, key=lambda r: r["cost"], default=None),
            "alert": latency_alert(day_rows)}


def _group(label: str, rows: list[dict]) -> dict:
    lat = [r["duration_s"] for r in rows]
    return {"label": label, "turns": len(rows), "p50_s": percentile(lat, 50), "p95_s": percentile(lat, 95),
            "error_turn_pct": 100 * sum(r["n_errors"] > 0 for r in rows) / len(rows),
            "cost": sum(r["cost_usd"] for r in rows), "cost_per_turn": sum(r["cost_usd"] for r in rows) / len(rows),
            "steps_per_turn": sum(r["n_steps"] for r in rows) / len(rows),
            "tokens_in_per_turn": sum(r["input_tokens"] for r in rows) / len(rows)}


def latency_alert(day_rows: list[dict]) -> str | None:
    """Bonus: p95 of the last day above 2x the median of the p95s of the earlier days."""
    if len(day_rows) < 3:
        return None
    base = percentile([d["p95_s"] for d in day_rows[:-1]], 50)
    last = day_rows[-1]
    if last["p95_s"] > 2 * base:
        return f"p95 of {last['label']} is {last['p95_s']:.1f}s, more than 2x the median ({base:.1f}s) of earlier days"
    return None


def render_text(s: dict) -> str:
    t = s["turns"]
    out = [f"turns={t['turns']} sessions={s['sessions']}  p50={t['p50_s']:.2f}s p95={t['p95_s']:.2f}s  "
           f"turns with a tool error={t['error_turn_pct']:.1f}%  total cost=${t['cost']:.4f} (${t['cost_per_turn']:.4f}/turn)  "
           f"model calls+tools per turn={t['steps_per_turn']:.2f}  input tokens/turn={t['tokens_in_per_turn']:.0f}",
           f"turns with a loop (same call 3+ times)={s['looping_turns']}  longest loop={s['max_loop']}", "",
           f"{'step':16}{'kind':11}{'calls':>6}{'avg s':>8}{'p95 s':>8}{'errors':>7}{'cost $':>10}"]
    for r in sorted(s["steps"], key=lambda r: -r["avg_s"]):
        out.append(f"{r['name']:16}{r['kind']:11}{r['calls']:>6}{r['avg_s']:>8.2f}{r['p95_s']:>8.2f}{r['errors']:>7}{r['cost']:>10.4f}")
    if s["slowest"]:
        out.append(f"slowest step (avg): {s['slowest']['name']}   most expensive step: {s['priciest']['name']}")
    for title, rows in (("day", s["days"]), ("version", s["versions"])):
        out += ["", f"{title:11}{'turns':>6}{'p50 s':>8}{'p95 s':>8}{'err %':>7}{'$/turn':>9}{'steps':>7}{'tok in':>8}"]
        out += [f"{r['label']:11}{r['turns']:>6}{r['p50_s']:>8.2f}{r['p95_s']:>8.2f}{r['error_turn_pct']:>7.1f}"
                f"{r['cost_per_turn']:>9.4f}{r['steps_per_turn']:>7.2f}{r['tokens_in_per_turn']:>8.0f}" for r in rows]
    if s["alert"]:
        out += ["", "WARNING: " + s["alert"]]
    return "\n".join(out)


def render_html(s: dict) -> str:
    def table(headers, rows):
        head = "".join(f"<th>{h}</th>" for h in headers)
        body = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
        return f"<table><tr>{head}</tr>{body}</table>"

    def bars(rows, key, fmt):
        top = max((r[key] for r in rows), default=1) or 1
        return "".join(f"<div class=bar><span>{html.escape(r['label'])}</span><i style='width:{100 * r[key] / top:.0f}%'></i>"
                       f"<b>{fmt(r[key])}</b></div>" for r in rows)

    t = s["turns"]
    group_hdr = ["", "turns", "p50 s", "p95 s", "turns with error %", "$/turn", "steps/turn", "input tokens/turn"]
    group_row = lambda r: [r["label"], r["turns"], f"{r['p50_s']:.2f}", f"{r['p95_s']:.2f}", f"{r['error_turn_pct']:.1f}",
                           f"{r['cost_per_turn']:.4f}", f"{r['steps_per_turn']:.2f}", f"{r['tokens_in_per_turn']:.0f}"]
    alert = f"<p class=warn>{html.escape(s['alert'])}</p>" if s["alert"] else ""
    return f"""<!doctype html><meta charset=utf-8><title>DQ Guardian snapshot</title>
<style>body{{font:14px system-ui;max-width:980px;margin:2rem auto;padding:0 1rem}}table{{border-collapse:collapse;margin:1rem 0}}
td,th{{border:1px solid #ccc;padding:4px 10px;text-align:right}}.bar{{display:flex;gap:8px;align-items:center;margin:2px 0}}
.bar span{{width:90px}}.bar i{{display:block;height:12px;background:#4a7bd0}}.warn{{background:#ffe3e0;padding:8px}}</style>
<h1>DQ Guardian: snapshot</h1>{alert}
<p>{t['turns']} turns, {s['sessions']} sessions, p50 {t['p50_s']:.2f}s, p95 {t['p95_s']:.2f}s, total cost ${t['cost']:.2f}.
Turns that looped (same call 3+ times): {s['looping_turns']}.</p>
<h2>Steps</h2><p>Slowest on average: <b>{html.escape(s['slowest']['name'])}</b>. Most expensive: <b>{html.escape(s['priciest']['name'])}</b>.</p>
{table(['step', 'kind', 'calls', 'avg s', 'p95 s', 'errors', 'cost $'], [[r['name'], r['kind'], r['calls'], f"{r['avg_s']:.2f}",
 f"{r['p95_s']:.2f}", r['errors'], f"{r['cost']:.4f}"] for r in sorted(s['steps'], key=lambda r: -r['avg_s'])])}
<h2>p95 latency per day (s)</h2>{bars(s['days'], 'p95_s', lambda v: f'{v:.1f}')}
<h2>Cost per turn by day ($)</h2>{bars(s['days'], 'cost_per_turn', lambda v: f'{v:.4f}')}
<h2>Turns with a tool error per day (%)</h2>{bars(s['days'], 'error_turn_pct', lambda v: f'{v:.1f}')}
<h2>By day</h2>{table(group_hdr, [group_row(r) for r in s['days']])}
<h2>By agent version</h2>{table(group_hdr, [group_row(r) for r in s['versions']])}"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="runs/dq.db")
    parser.add_argument("--source", choices=["db"], default="db")
    args = parser.parse_args()
    conn = store.connect(args.db)
    turns, steps = load(conn)
    if not turns:
        sys.exit(f"no turns in {args.db}: run simulate.py first")
    summary = summarize(turns, steps)
    print(render_text(summary))
    out = Path(args.db).with_suffix(".html")
    out.write_text(render_html(summary), "utf-8")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()

"""trace_view.py: show local traces as a tree (no Langfuse needed).   python trace_view.py [--file runs/traces.jsonl] [--last 3]"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--file", default="runs/traces.jsonl")
parser.add_argument("--last", type=int, default=3)
parser.add_argument("--errors-only", action="store_true", help="only traces that contain an ERROR observation")
args = parser.parse_args()
by_trace: dict[str, list[dict]] = defaultdict(list)
for line in Path(args.file).read_text("utf-8").splitlines():
    rec = json.loads(line)
    by_trace[rec["trace_id"]].append(rec)
traces = [t for t in by_trace.values() if not args.errors_only or any(s["level"] == "ERROR" for s in t)]


def show(spans, parent, depth):
    for s in sorted((x for x in spans if x["parent_id"] == parent), key=lambda x: x["start"]):
        extra = ""
        if s["type"] == "generation":
            extra = f"  model={s.get('model')} in={s['usage']['input']} out={s['usage']['output']} ${s['cost']['total']:.4f}"
        if s["type"] == "tool":
            extra = f"  {json.dumps(s['input'])}"
        flag = f"  !! {s['status_message']}" if s["level"] == "ERROR" else ""
        print(f"{'  ' * depth}{s['type']}:{s['name']}  {s['duration_s']:.2f}s{extra}{flag}")
        show(spans, s["id"], depth + 1)


for spans in traces[-args.last:]:
    root = next(s for s in spans if s["parent_id"] is None)
    print(f"\ntrace {root['trace_id']}  user={root.get('user_id')} session={root.get('session_id')}")
    show(spans, None, 0)

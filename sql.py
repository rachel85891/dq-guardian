"""sql.py: run a read-only query on the conversations DB.   python sql.py "select ..." [--db runs/dq.db]"""
import argparse
import sqlite3
import sys

parser = argparse.ArgumentParser()
parser.add_argument("query")
parser.add_argument("--db", default="runs/dq.db")
args = parser.parse_args()
conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
try:
    cur = conn.execute(args.query)
except sqlite3.Error as exc:
    sys.exit(f"sql error: {exc}")
print(" | ".join(d[0] for d in cur.description or []))
for row in cur.fetchall():
    print(" | ".join("" if v is None else (f"{v:.4f}" if isinstance(v, float) else str(v)) for v in row))

"""check_setup.py: is everything in place?  python check_setup.py"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
import os
import sys

from obs.env import langfuse_configured, load_env

load_env()
ok = lambda cond, msg: print(("✓ " if cond else "✗ ") + msg) or cond
ok(sys.version_info >= (3, 10), f"python {sys.version.split()[0]} (need 3.10+)")
try:
    import langfuse
    ok(True, f"langfuse {langfuse.__version__} installed")
except ImportError:
    ok(False, "langfuse missing: pip install -r requirements.txt")
if langfuse_configured():
    from langfuse import get_client
    try:
        ok(get_client().auth_check(), "the keys work")
    except Exception as exc:
        ok(False, f"the keys do not work: {exc!r}")
else:
    print("- no Langfuse keys in .env: local mode (traces in runs/traces.jsonl, view with trace_view.py)")
    if os.path.exists(".env.txt"):
        print("✗ found .env.txt: rename it with  ren .env.txt .env")
print(f"- backend: {os.getenv('LLM_BACKEND', 'mock')}")

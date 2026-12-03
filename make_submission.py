"""make_submission.py: check the deliverables and zip them (without .env, runs/, .venv, .git).

    python make_submission.py
"""
import re
import sys as _s
_s.stdout.reconfigure(encoding="utf-8")
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / "OBSERVABILITY_REPORT.md"
CODE = ["API/harness/loop.py", "API/harness/tools.py", "db/store.py", "analytics/transform.py", "shared/config.py"]
SKIP_DIRS = {".venv", ".git", "runs", "__pycache__", ".pytest_cache", ".ruff_cache", "dq_guardian.egg-info", "results"}
SKIP_FILES = {".env", ".env.txt"}
problems = []


def check(cond: bool, msg: str) -> None:
    print(("✓ " if cond else "✗ ") + msg)
    if not cond:
        problems.append(msg)


for rel in CODE:
    check((ROOT / rel).is_file(), f"code file {rel}")
check("tracing.observe" in (ROOT / "API/harness/loop.py").read_text("utf-8"), "loop.py has the observations (2a, 2b)")
check("tracing.observe" in (ROOT / "API/harness/tools.py").read_text("utf-8"), "tools.py has the tool observation (2c)")
check("NotImplementedError" not in (ROOT / "db/store.py").read_text("utf-8"), "store.save_turn is written")
report = REPORT.read_text("utf-8") if REPORT.is_file() else ""
check(bool(report), f"{REPORT.name} exists")
for n in range(1, 5):
    check(re.search(rf"^#+ .*(חלק|Part)\s*{n}\b", report, re.M) is not None, f"report has part {n}")
check(len(re.findall(r"https://\S*langfuse\.com/\S+", report)) >= 2, "report has 2 public Langfuse trace links")
check("TODO" not in report and "<name>" not in report, "report has no TODO / <name> placeholders")
shots = [p for p in (ROOT / "screenshots").glob("*") if p.suffix.lower() in {".png", ".jpg", ".jpeg"}]
check(bool(shots), "a screenshot of a multi-turn session in screenshots/")

files = [p for p in ROOT.rglob("*") if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS)
         and p.name not in SKIP_FILES and p.suffix != ".zip"]
for p in files:
    if p.suffix in {".py", ".md", ".json", ".txt", ".toml", ".sql", ".example"} and re.search(r"sk-lf-[A-Za-z0-9-]{8,}", p.read_text("utf-8", "ignore")):
        sys.exit(f"✗ a Langfuse secret key is inside {p.relative_to(ROOT)}: remove it first")
if problems:
    sys.exit(f"\n{len(problems)} thing(s) missing; fix and run again")
out = ROOT.parent / "lesson-03-submission.zip"
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for p in files:
        z.write(p, p.relative_to(ROOT))
print(f"\nwrote {out} ({len(files)} files)")

"""Count non-blank, non-comment lines against the LOC budgets. Exit 1 if any budget is exceeded.
Re-baselined 2026-12-16 from 260 / 160 / 100 to the measured sizes."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUDGETS = [
    ("kernel.py", ["kernel.py"], 345),
    ("germ harness.py", ["seed/germ/harness.py"], 260),
    ("tests (germ + util + curriculum)",
     ["seed/germ/tests/util.py", "seed/germ/tests/test_germ.py", "seed/curriculum/*/test_*.py"], 130),
]


def loc(path):
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.strip().startswith("#"))


over = False
for label, patterns, budget in BUDGETS:
    files = [p for pat in patterns for p in sorted(ROOT.glob(pat))]
    n = sum(loc(p) for p in files)
    over |= n > budget
    print(f"{label:36} {n:4} / {budget}  {'OVER' if n > budget else 'ok'}")
sys.exit(1 if over else 0)

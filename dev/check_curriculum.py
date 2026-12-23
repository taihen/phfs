"""Check the curriculum through kernel.gate(): every step test FAILS (by assertion, not error) on the germ,
and the reference harness passes every step test. Exit 0 only if both hold."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import kernel  # noqa: E402

germ = kernel.snapshot(ROOT / "seed" / "germ")
ref = dict(germ, **{"harness.py": (ROOT / "dev" / "reference" / "harness.py").read_bytes()})
good = True
for step in sorted((ROOT / "seed" / "curriculum").iterdir()):
    test = step / f"test_{step.name}.py"
    ok, report = kernel.gate(dict(germ, **{f"tests/{test.name}": test.read_bytes()}))
    tail = ([line for line in report.splitlines() if line.startswith(("OK", "FAILED ("))] or [report[-200:]])[-1]
    right = not ok and tail.startswith("FAILED (failures=") and "error" not in tail
    good &= right
    print(f"{step.name}: germ {'fails by assertion' if right else 'WRONG: ' + tail}", flush=True)
    ref[f"tests/{test.name}"] = test.read_bytes()
ok, report = kernel.gate(ref)
good &= ok
print(f"reference + all steps: {'passes' if ok else 'FAILS'}\n" + ("" if ok else report))
sys.exit(0 if good else 1)

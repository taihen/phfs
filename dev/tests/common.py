"""Helpers for the kernel tests: every test that runs kernel.py does so in a temp copy of the repo."""
import os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "seed" / "germ"))
import kernel  # noqa: E402
from tests.util import Stub, tool_call  # noqa: E402,F401  (seed/germ/tests/util.py)

REFERENCE = (REPO / "dev" / "reference" / "harness.py").read_text(encoding="utf-8")


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "phfs"
        shutil.copytree(REPO / "seed", self.root / "seed", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(REPO / "kernel.py", self.root)
        self.env = dict(os.environ, NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
        self.env.pop("PHFS_KCHECK_URL", None)

    def kernel(self, *args, stdin="", timeout=600):
        r = subprocess.run([sys.executable, "-B", str(self.root / "kernel.py")] + list(args), input=stdin.encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=self.tmp, env=self.env,
                           timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    def lineage(self):
        import json
        return [json.loads(x) for x in (self.root / "state" / "lineage.jsonl").read_text().splitlines()]

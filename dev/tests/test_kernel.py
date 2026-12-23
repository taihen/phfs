"""P1 (revisions, lineage, pidfile, spawn) and P2 (gate: each broken germ fails the right check)."""
import json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
from common import REPO, RepoCase, kernel

GERM = kernel.snapshot(REPO / "seed" / "germ")


class TestRevisions(unittest.TestCase):
    def test_identical_trees_identical_id_and_snapshot_skips(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for d in (a, b):
                kernel.write_tree({"x.py": b"1", "sub/y.txt": b"2"}, d)
            kernel.write_tree({".git/HEAD": b"z", "__pycache__/x.pyc": b"z", "z.pyc": b"z", ".env": b"z"}, b)
            self.assertEqual(kernel.snapshot(a), kernel.snapshot(b))
            self.assertEqual(kernel.rev_id(kernel.snapshot(a)), kernel.rev_id(kernel.snapshot(b)))
        self.assertNotEqual(kernel.rev_id({"a": b"bc"}), kernel.rev_id({"ab": b"c"}))

    def test_torn_lineage_line_is_skipped_and_healed(self):
        with tempfile.TemporaryDirectory() as t:
            lin = Path(t, "lineage.jsonl")
            lin.write_bytes(b'{"kind": "seed", "id": "aaa", "parent": null}\n{"kind": "prom')
            with mock.patch.object(kernel, "LINEAGE", lin):
                self.assertEqual(kernel.current(), "aaa")
                kernel.append_jsonl(lin, {"kind": "promote", "id": "bbb", "parent": "aaa"})
                self.assertEqual((kernel.current(), kernel.parent_of("bbb")), ("bbb", "aaa"))

    def test_batch_spawn_kills_grandchild_on_timeout(self):
        with tempfile.TemporaryDirectory() as t:
            hb = Path(t, "hb")
            hb.write_text("")
            child = f"import time\nwhile True:\n    open({str(hb)!r}, 'a').write('.')\n    time.sleep(0.1)\n"
            parent = f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {child!r}]).wait()\n"
            start = time.monotonic()
            rc, _ = kernel.spawn([sys.executable, "-c", parent], False, timeout=2)
            self.assertIsNone(rc)
            self.assertLess(time.monotonic() - start, 10)
            time.sleep(0.5)
            size = hb.stat().st_size
            time.sleep(1)
            self.assertEqual((size > 0, hb.stat().st_size), (True, size))


class TestPidfile(RepoCase):
    def test_second_kernel_is_refused(self):
        (self.root / "state").mkdir()
        (self.root / "state" / "kernel.lock").write_text("123")
        rc, out = self.kernel("run")
        self.assertEqual(rc, 1)
        self.assertIn("another kernel", out)


def mutate(path, old, new):
    src = GERM[path].decode()
    assert src.count(old) >= 1, old
    return dict(GERM, **{path: src.replace(old, new).encode()})


class TestGate(unittest.TestCase):
    def test_germ_passes(self):
        ok, report = kernel.gate(GERM)
        self.assertTrue(ok, report)

    def test_broken_germs_fail_the_right_check(self):
        cases = {
            "no write": (mutate("harness.py", 'input.get("content")', '""'), "K-session"),
            "/evolve exits 0": (mutate("harness.py", "sys.exit(10)", "sys.exit(0)"), "K-session"),
            "re-runs dangling tool": (mutate("harness.py", '            open_ids.append(r["id"])\n',
                                             '            open_ids.append(r["id"])\n'
                                             '            run_tool(r["name"], r["input"])\n'), "K2"),
            "syntax error": (mutate("harness.py", "def turn(messages):", "def turn(messages:"), "compile"),
            "failing test": (dict(GERM, **{"tests/test_fail.py": b"import unittest\nclass T(unittest.TestCase):\n"
                                           b"    def test(self):\n        self.fail()\n"}), "tests FAILED"),
        }
        for name, (snap, prefix) in cases.items():
            with self.subTest(name):
                ok, report = kernel.gate(snap)
                self.assertFalse(ok)
                self.assertTrue(report.startswith(prefix), report[:500])


class TestReplaySpeed(unittest.TestCase):
    def test_replay_of_1000_lines_under_150ms(self):
        sys.path.insert(0, str(REPO / "seed" / "germ"))
        import harness
        with tempfile.TemporaryDirectory() as t:
            log = Path(t, "s.jsonl")
            recs = []
            for i in range(250):
                recs += [{"t": "msg", "role": "user", "content": "q%d" % i}, {"t": "msg", "role": "assistant", "content": ""},
                         {"t": "intent", "id": "c%d" % i, "name": "read", "input": {"path": "x" * 200}},
                         {"t": "result", "id": "c%d" % i, "content": "y" * 2000, "is_error": False}]
            log.write_text("".join(json.dumps(r) + "\n" for r in recs))
            start = time.perf_counter()
            msgs = harness.replay(log)
            elapsed = time.perf_counter() - start
        self.assertEqual(len(msgs), 750)
        self.assertLess(elapsed, 0.150)


if __name__ == "__main__":
    unittest.main()

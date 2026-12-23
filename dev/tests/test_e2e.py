"""P4: scripted end-to-end run with piped stdin, in a temp copy of the repo.

init -> wizard -> /bootstrap x3 (one rejection) -> /evolve -> crash -> [r]ollback; then rollback and run."""
import unittest
from common import REFERENCE, RepoCase, Stub, tool_call

CRASHER = REFERENCE.replace('            line = line.strip()\n',
                            '            line = line.strip()\n            if line == "/crash":\n'
                            '                sys.exit(7)\n', 1)


def reply(body):
    """A scripted model: answers the probe, writes the reference harness for each /bootstrap, and so on."""
    last = body["messages"][-1]
    if any(t["function"]["name"] == "probe" for t in body.get("tools", [])):
        return tool_call("probe", ok="1")
    if last["role"] == "tool":
        return {"role": "assistant", "content": "done"}
    if "Bootstrap step" in last["content"]:
        return tool_call("write", path="harness.py", content=REFERENCE)
    if "Request: add a /crash command" in last["content"]:
        return tool_call("write", path="harness.py", content=CRASHER)
    return {"role": "assistant", "content": "hi there"}


class TestEndToEnd(RepoCase):
    def test_init_bootstrap_crash_rollback(self):
        self.assertNotEqual(CRASHER, REFERENCE)
        stub = Stub([(200, reply)])
        self.addCleanup(stub.server.server_close)
        self.addCleanup(stub.server.shutdown)
        script = [stub.url, "m", "NO_SUCH_KEY_VAR",
                  "/bootstrap", "y",          # c1 promoted
                  "/bootstrap", "n",          # c2 rejected
                  "/bootstrap", "y",          # c2 promoted
                  "/bootstrap", "y",          # c3 promoted
                  "/evolve add a /crash command", "y",
                  "/crash", "r"]              # crash menu: roll back to the c3 revision, restart, then EOF
        rc, out = self.kernel("init", stdin="\n".join(script) + "\n")
        self.assertEqual(rc, 0, out[-3000:])
        kinds = [r["kind"] for r in self.lineage()]
        self.assertEqual(kinds, ["seed", "promote", "promote", "promote", "promote", "rollback"], out[-3000:])
        ids = [r["id"] for r in self.lineage()]
        self.assertEqual(ids[5], ids[3])                      # rolled back to the c3 revision
        self.assertIn("the user rejected", (self.root / "state" / "sessions" / "bootstrap.jsonl").read_text())
        self.assertIn("bootstrap: next c2_budget", out)        # restart after promotion/rejection re-reads pending
        self.assertIn("bootstrap: nothing pending", self.kernel("run", "--session", "bootstrap",
                                                                stdin="/bootstrap\n")[1])
        self.assertRegex(out, r"replayed [1-9]\d* messages")   # restarts replay the session log
        self.assertTrue((self.root / "state" / "model.json").exists())
        for i in ids:
            self.assertTrue((self.root / "revs" / i / "harness.py").exists())

        rc, out = self.kernel("rollback")                     # default target: the parent (c2 revision)
        self.assertEqual((rc, self.lineage()[-1]["id"]), (0, ids[2]), out)
        rc, out = self.kernel("run", stdin="hello\n")
        self.assertEqual(rc, 0, out)
        self.assertIn("hi there", out)
        self.assertIn("bootstrap: next c3_proctree", out)

        rc, out = self.kernel("init")                          # re-running init is refused
        self.assertIn("already initialised", out)


if __name__ == "__main__":
    unittest.main()

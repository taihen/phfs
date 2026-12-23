import json, os
from unittest import mock
import harness
from tests.util import Case, tool_call


class TestGerm(Case):
    def test_path_guard(self):
        self.use(mock.patch.object(harness, "ROOT", self.tmp))
        for rel in ("kernel.py", "revs/abc/harness.py", "state/lineage.jsonl"):
            self.assertTrue(harness.run_tool("write", {"path": self.path(rel), "content": "x"})[1], rel)
            self.assertFalse(os.path.exists(self.path(rel)), rel)
        self.assertFalse(harness.run_tool("write", {"path": self.path("ok.txt"), "content": "x"})[1])
        self.assertTrue(harness.run_tool("write", {"path": self.path("ok.txt"), "content": None})[1])
        self.assertTrue(harness.run_tool("write", {"path": self.path("ok.txt"), "content": "\ud83d"})[1])
        self.assertEqual(open(self.path("ok.txt")).read(), "x")  # a bad write must not truncate

    def test_model_json_with_extra_keys(self):
        s = self.stub([(200, {"role": "assistant", "content": "hi"})], kcheck=False)
        self.path("model.json", json.dumps({"base_url": s.url, "model": "m", "key_env": "", "extra": 1}))
        self.use(mock.patch.object(harness, "STATE", harness.Path(self.tmp)))
        self.assertEqual(harness.model([{"role": "user", "content": "x"}], [])["content"], "hi")

    def test_wizard_writes_model_json_only_after_probe(self):
        s = self.stub([(200, {"role": "assistant", "content": "no tool"})], kcheck=False)
        self.use(mock.patch.object(harness, "STATE", harness.Path(self.tmp)))
        ask = self.use(mock.patch.object(harness, "ask", side_effect=[s.url, "m", "", None, None, None]))
        self.assertFalse(harness.wizard())
        self.assertFalse(os.path.exists(self.path("model.json")))
        s.replies, ask.side_effect = [(200, tool_call("probe", ok="1"))], [s.url, "m", ""]
        self.assertTrue(harness.wizard())
        self.assertEqual(json.loads(open(self.path("model.json")).read())["base_url"], s.url)

from unittest import mock
import harness
from tests.util import Case, tool_call


class TestBudgetAndRetry(Case):
    def test_turn_stops_after_50_calls(self):
        s = self.stub([(200, tool_call("read", path="missing.txt"))])
        harness.turn([{"role": "user", "content": "go"}])
        self.assertEqual(len(s.requests), 50)

    def test_retries_a_500(self):
        self.use(mock.patch.object(harness, "BACKOFF", 0))
        s = self.stub([(500, {"role": "assistant", "content": "busy"}), (200, {"role": "assistant", "content": "fine"})])
        messages = [{"role": "user", "content": "hi"}]
        harness.turn(messages)
        self.assertEqual((len(s.requests), messages[-1]["content"]), (2, "fine"))

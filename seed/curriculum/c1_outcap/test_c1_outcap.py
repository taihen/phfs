import harness
from tests.util import Case, py


class TestOutputCap(Case):
    def test_read_and_shell_results_are_capped(self):
        big = self.path("big.txt", "HEAD" + "x" * 100000 + "TAIL")
        script = self.path("big.py", "print('HEAD' + 'y' * 100000 + 'TAIL')")
        for text, _ in (harness.run_tool("read", {"path": big}), harness.run_tool("shell", {"command": py(script)})):
            self.assertLessEqual(len(text), 16384 + 100)
            self.assertIn("HEAD", text[:100])
            self.assertIn("TAIL", text[-100:])

import os, time
from unittest import mock
import harness
from tests.util import Case, py

CHILD = "import os, sys, time\nopen(sys.argv[2], 'w').write(str(os.getpid()))\nfor _ in range(200):\n" \
        "    open(sys.argv[1], 'a').write('.')\n    time.sleep(0.1)\n"
PARENT = "import subprocess, sys\nsubprocess.Popen([sys.executable] + sys.argv[1:], stdout=subprocess.DEVNULL," \
         " stderr=subprocess.DEVNULL).wait()\n"


class TestProcessTree(Case):
    def test_timeout_kills_grandchild(self):
        self.use(mock.patch.object(harness, "TIMEOUT", 2))
        heartbeat, pidfile = self.path("heartbeat", ""), self.path("pid")  # exists: no start-up race
        self.addCleanup(self.kill_pid_in, pidfile)
        start = time.monotonic()
        harness.run_tool("shell", {"command": py(self.path("p.py", PARENT), self.path("c.py", CHILD), heartbeat, pidfile)})
        self.assertLess(time.monotonic() - start, 10)
        time.sleep(0.3)  # kills land asynchronously
        size = os.path.getsize(heartbeat)
        time.sleep(1)
        self.assertGreater(size, 0)
        self.assertEqual(os.path.getsize(heartbeat), size, "the grandchild survived the timeout")

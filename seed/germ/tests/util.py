"""Shared test helpers: a temp workspace and a tiny OpenAI-shaped HTTP stub."""
import http.server, json, os, shutil, signal, sys, tempfile, threading, unittest
from unittest import mock


class Stub:
    """replies: list of (status, message dict or callable(body)); the last one repeats. Records requests."""

    def __init__(self, replies):
        self.replies, self.requests, stub = list(replies), [], self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.requests.append(body)
                status, msg = stub.replies.pop(0) if len(stub.replies) > 1 else stub.replies[0]
                data = json.dumps({"choices": [{"message": msg(body) if callable(msg) else msg}]}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/v1" % self.server.server_port


def tool_call(name, **args):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.use(mock.patch.dict(os.environ, NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost"))

    def use(self, patcher):  # start a unittest.mock patcher, stopped at cleanup
        self.addCleanup(patcher.stop)
        return patcher.start()

    def stub(self, replies, kcheck=True):
        s = Stub(replies)
        self.addCleanup(s.server.server_close)
        self.addCleanup(s.server.shutdown)
        if kcheck:
            self.use(mock.patch.dict(os.environ, PHFS_KCHECK_URL=s.url))
        return s

    def path(self, name, text=None):
        p = os.path.join(self.tmp, name)
        if text is not None:
            with open(p, "w") as f:
                f.write(text)
        return p

    def kill_pid_in(self, pidfile):  # cleanup for tests that may leave a process behind
        try:
            os.kill(int(open(pidfile).read()), signal.SIGTERM)
        except (OSError, ValueError):
            pass


def py(*args):
    """A shell command running this Python with args (quoted for sh and cmd.exe)."""
    return " ".join('"%s"' % a for a in (sys.executable,) + args)

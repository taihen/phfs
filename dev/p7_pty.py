"""P7 Ctrl-C pass on a real pseudo-terminal (Linux and macOS; Windows has no pty, so it stays manual).

Writing byte 0x03 to the pty master makes the tty driver send SIGINT to the foreground process group, exactly as a
key press does. Runs init -> wizard against a local fake model, then the same checks on the germ and on the reference
harness after /bootstrap x3: Ctrl-C at the prompt, during a model call, during shell (the process tree must die),
and the next request must carry the interrupted tool message. Usage: python3 dev/p7_pty.py [REPO]"""
import json, os, pty, re, select, shutil, signal, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
REPO = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]).resolve()
REFERENCE = (REPO / "dev/reference/harness.py").read_text(encoding="utf-8")
tmp = Path(tempfile.mkdtemp()); root = tmp / "phfs"
shutil.copytree(REPO / "seed", root / "seed", ignore=shutil.ignore_patterns("__pycache__")); shutil.copy(REPO / "kernel.py", root)
PID = tmp / "hb.pid"; seen = []
HB = f"{sys.executable} -c \"import os,time;open(r'{PID}','w').write(str(os.getpid()));[time.sleep(0.2) for _ in range(3000)]\""
def tc(name, **a): return {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{time.time_ns()}", "type": "function", "function": {"name": name, "arguments": json.dumps(a)}}]}
def reply(b):
    last = b["messages"][-1]; seen.append(b)
    if any(t["function"]["name"] == "probe" for t in b.get("tools", [])): return tc("probe", ok="1")
    if last["role"] == "tool": return {"role": "assistant", "content": "done"}
    c = last["content"]
    if "Bootstrap step" in c: return tc("write", path="harness.py", content=REFERENCE)
    if c == "slow": time.sleep(30); return {"role": "assistant", "content": "late"}
    if c == "hb": return tc("shell", command=HB)
    return {"role": "assistant", "content": "hi there"}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        try: body = json.dumps({"choices": [{"message": reply(b)}]}).encode()
        except Exception: return
        try: self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        except OSError: pass
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}/v1"
env = dict(os.environ, NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost"); env.pop("PHFS_KCHECK_URL", None)
pid, fd = pty.fork()
if pid == 0:
    os.chdir(tmp); os.execve(sys.executable, [sys.executable, "-B", str(root / "kernel.py"), "init"], env)
buf = b""
def expect(pat, t=120):
    global buf; end = time.time() + t
    while time.time() < end:
        m = re.search(pat.encode(), buf)
        if m: out = buf[:m.end()]; buf = buf[m.end():]; return out.decode("utf-8", "replace")
        r, _, _ = select.select([fd], [], [], 0.2)
        if r:
            try: buf += os.read(fd, 65536)
            except OSError: break
    raise SystemExit(f"TIMEOUT waiting for {pat!r}; tail:\n{buf[-2000:].decode('utf-8','replace')}")
def send(s): os.write(fd, s.encode())
def alive(p):
    try: os.kill(p, 0); return True
    except ProcessLookupError: return False
results = []
def check(name, ok): results.append((name, ok)); print(("PASS " if ok else "FAIL ") + name, flush=True)
def scenarios(label):
    expect(r"> "); send("\x03"); expect(r"\[interrupted\]"); expect(r"> "); check(f"{label}: Ctrl-C at the prompt", True)
    send("slow\r"); time.sleep(2); t = time.time(); send("\x03"); expect(r"\[interrupted\]", 15); expect(r"> ")
    check(f"{label}: Ctrl-C during a model call returns within 5 s ({time.time()-t:.1f} s)", time.time() - t < 5)
    PID.unlink(missing_ok=True); n = len(seen); send("hb\r")
    for _ in range(100):
        if PID.exists() and PID.read_text(): break
        time.sleep(0.1)
    hb = int(PID.read_text()); time.sleep(0.5); send("\x03"); expect(r"\[interrupted\]", 15); expect(r"> "); time.sleep(3)
    check(f"{label}: Ctrl-C during shell kills the process tree (pid {hb} gone)", not alive(hb))
    if alive(hb): os.kill(hb, signal.SIGKILL)
    send("hello\r"); expect(r"hi there"); expect(r"> ")
    first = seen[-1]["messages"]
    check(f"{label}: session continues and the next request carries the interrupted tool message",
          any(m.get("role") == "tool" and "interrupted" in str(m.get("content")) for m in first))
expect(r"base_url.*?: ", 30); send(url + "\r"); expect(r": "); send("m\r"); expect(r": "); send("NO_SUCH_KEY_VAR\r")
scenarios("germ")
for step in range(3):
    send("/bootstrap\r"); expect(r"\[y/N\]|\(y/n\)|y/n", 300); send("y\r")
expect(r"nothing pending|bootstrap: next|replayed", 60)
scenarios("reference (after C1-C3)")
send("/quit\r")
while True:  # keep draining the pty: on macOS an exiting process waits until its tty output is read
    done, st = os.waitpid(pid, os.WNOHANG)
    if done: break
    r, _, _ = select.select([fd], [], [], 0.2)
    if r:
        try: os.read(fd, 65536)
        except OSError: pass
check(f"/quit exits the kernel with 0 (status {os.waitstatus_to_exitcode(st)})", os.waitstatus_to_exitcode(st) == 0)
check("kernel lock removed", not (root / "state/kernel.lock").exists())
srv.shutdown(); shutil.rmtree(tmp, True)
print(f"{sum(ok for _, ok in results)}/{len(results)} passed"); sys.exit(0 if all(ok for _, ok in results) else 1)

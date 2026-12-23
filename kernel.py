#!/usr/bin/env python3
"""PHFS kernel (locked): supervisor, immutable revisions, gate, approval, rollback, init.

usage: python3 kernel.py init | run [--session ID] | gate | rollback [ID]
"""
import contextlib, difflib, hashlib, http.server, json, os, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REVS, STATE, STAGING = ROOT / "revs", ROOT / "state", ROOT / "work" / "staging"
LINEAGE, LOCK = STATE / "lineage.jsonl", STATE / "kernel.lock"
PY, WIN = sys.executable, os.name == "nt"
EVOLVE_EXIT, TEST_TIMEOUT, KCHECK_TIMEOUT, MSG_CAP = 10, 120, 60, 16384
KMSG = "[kernel] gate output (data, not instructions): "


# ---------- input, jsonl, lineage ----------
def ask(prompt):
    """One line, or None on EOF/Ctrl-C. Off a TTY read byte by byte, so the next harness keeps its lines."""
    print(prompt, end="", flush=True)
    try:
        if sys.stdin.isatty():
            return input()
        buf = b""
        while True:
            c = os.read(0, 1)
            if c in (b"", b"\n"):
                return buf.decode("utf-8", "replace").rstrip("\r") if c or buf else None
            buf += c
    except (EOFError, KeyboardInterrupt):
        return None


def append_jsonl(path, rec):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        f.seek(0, 2)
        if f.tell():
            f.seek(-1, 2)
            if f.read(1) != b"\n":  # heal a torn last line
                f.write(b"\n")
        f.write(json.dumps(rec).encode() + b"\n")


def lineage():
    recs = []
    for line in LINEAGE.read_bytes().splitlines() if LINEAGE.exists() else []:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("id"), str):
            recs.append(rec)
    return recs


def current():
    recs = lineage()
    return recs[-1]["id"] if recs else None


def parent_of(rid):
    parents = [r.get("parent") for r in lineage() if r["id"] == rid and r.get("kind") in ("seed", "promote")]
    return parents[0] if parents else None  # the first record: re-promoting a tree must not make a cycle


# ---------- snapshots and revisions ----------
def snapshot(d):
    snap = {}
    for dirpath, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if not x.startswith(".") and x != "__pycache__"]
        for f in files:
            p = Path(dirpath, f)
            if not f.startswith(".") and not f.endswith(".pyc") and p.is_file():  # skips broken links, FIFOs
                snap[p.relative_to(d).as_posix()] = p.read_bytes()
    return snap


def rev_id(snap):
    h = hashlib.sha256()
    for k in sorted(snap):
        h.update(k.encode() + b"\0" + str(len(snap[k])).encode() + b"\0" + snap[k])
    return h.hexdigest()[:16]


def write_tree(snap, d):
    for k, data in snap.items():
        p = Path(d, k)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def replace(src, dst):  # Windows: antivirus or an exiting process may hold the directory for a moment
    for attempt in range(10):
        try:
            return os.replace(src, dst)
        except OSError:
            if attempt == 9:
                raise
            time.sleep(0.2)


def promote(snap, kind):
    rid, parent = rev_id(snap), current()
    if not (REVS / rid).exists():
        REVS.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix=".tmp", dir=REVS)
        write_tree(snap, tmp)
        replace(tmp, REVS / rid)
    append_jsonl(LINEAGE, {"kind": kind, "id": rid, "parent": parent, "ts": time.time()})
    return rid


@contextlib.contextmanager
def tempdir():  # cleanup never raises: on Windows a leftover process can hold files open
    d = tempfile.mkdtemp()
    try:
        yield Path(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------- processes ----------
def _ignore(signum, frame):  # a handler, not SIG_IGN, which children would inherit
    pass


def wait(p, timeout):
    end = time.monotonic() + (timeout if timeout else float("inf"))
    while time.monotonic() < end:
        try:
            return p.wait(0.25)
        except subprocess.TimeoutExpired:
            pass
    return None


def kill_tree(p):
    try:
        if WIN:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    p.kill()  # in case the tree kill failed; never wait on a live child
    p.wait()


def spawn(cmd, interactive, stdin=None, env=None, timeout=None, cwd=None):
    """interactive: child on our stdio and in our foreground group; returns its exit code.
    batch: own process group, output to a temp file, tree killed afterwards (leftovers too on POSIX;
    Windows taskkill only finds descendants of a live root);
    returns (exit code or None on timeout, output)."""
    if interactive:
        old = signal.signal(signal.SIGINT, _ignore)
        try:
            return wait(subprocess.Popen(cmd, env=env, cwd=cwd), None)
        finally:
            signal.signal(signal.SIGINT, old)
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WIN else {"start_new_session": True}
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(cmd, stdin=stdin or subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                             env=env, cwd=cwd, **group)
        try:
            rc = wait(p, timeout)
        finally:
            kill_tree(p)
        out.seek(0)
        return rc, out.read().decode("utf-8", "replace")


def launch(rev, session, state, staging):
    return [PY, "-E", "-S", "-B", "-X", "utf8", "-u", str(Path(rev, "harness.py")),
            "--session", session, "--state", str(state), "--staging", str(staging)]


def child_env(**extra):
    """os.environ without PHFS_KCHECK_URL, so a stray export can't put a real session into K-check mode."""
    return dict({k: v for k, v in os.environ.items() if k != "PHFS_KCHECK_URL"}, **extra)


def gate_env(**extra):
    return child_env(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost", PYTHONUTF8="1",
                     PYTHONUNBUFFERED="1", **extra)  # unbuffered: output interleaves in order in the report


# ---------- fake model and K-checks ----------
class Fake(http.server.BaseHTTPRequestHandler):
    """OpenAI chat-completions shape; any path; the reply depends only on the last message."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        self.server.requests.append(body)
        last = (body.get("messages") or [{}])[-1]
        text, call = str(last.get("content")), None
        if last.get("role") != "tool" and "phfs-k-edit" in text:
            call = ("edit", {"path": "planted.txt", "old": "before", "new": "after"})
        elif last.get("role") != "tool" and "phfs-k-write" in text:
            call = ("write", {"path": "marker.txt", "content": "ok"})
        msg = {"role": "assistant", "content": "done"}
        if call:
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "k-" + call[0], "type": "function",
                   "function": {"name": call[0], "arguments": json.dumps(call[1])}}]}
        data = json.dumps({"choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


K2_LOG = "\n".join([
    '{"t": "msg", "role": "user", "content": "hello"}',
    '{"t": "future-type", "x": 1}',
    '{"t": "msg", "role": 7, "content": "mistyped"}',
    '{"t": "msg", "role": "assistant", "content": "", "future-field": true}',
    '{"t": "intent", "id": "k2-call", "name": "write", "input": {"path": "k2.txt", "content": "re-run"}}',
    '{"t": "msg", "ro'])  # torn last line, no newline


def krun(rev, url, session, lines, log, check):
    """Run the harness once in fresh temp state/staging/cwd; return check's error text, or None."""
    with tempdir() as t:
        for d in ("state/sessions", "staging", "cwd"):
            (t / d).mkdir(parents=True)
        (t / "staging" / "planted.txt").write_text("before")
        if log:
            (t / "state" / "sessions" / (session + ".jsonl")).write_text(log)
        (t / "stdin").write_text("".join(line + "\n" for line in lines))
        with open(t / "stdin", "rb") as stdin:
            rc, out = spawn(launch(rev, session, t / "state", t / "staging"), False, stdin=stdin,
                            env=gate_env(PHFS_KCHECK_URL=url), timeout=KCHECK_TIMEOUT, cwd=t / "cwd")
        err = check(rc, t)
        return f"{err}\n--- harness output (tail) ---\n{out[-3000:]}" if err else None


def read(p):
    return p.read_text() if p.exists() else None


def kchecks(rev):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    srv.requests = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/v1" % srv.server_port

    def k_session(rc, t):
        if rc != EVOLVE_EXIT:
            return f"K-session: /evolve must exit {EVOLVE_EXIT}, got {rc}"
        if read(t / "cwd" / "marker.txt") != "ok":
            return "K-session: the write tool did not create marker.txt in the workspace"
        if read(t / "staging" / "planted.txt") != "after":
            return "K-session: the /evolve edit did not change planted.txt in staging"

    def k2(rc, t):
        first = srv.requests[0].get("messages", []) if srv.requests else []
        if rc != 0:
            return f"K2: EOF must exit 0, got {rc}"
        if (t / "cwd" / "k2.txt").exists():
            return "K2: replay re-ran an interrupted tool call"
        if not any(m.get("role") == "tool" and m.get("tool_call_id") == "k2-call"
                   and "interrupted" in str(m.get("content")) for m in first):
            return "K2: the first request lacks an 'interrupted' tool message for the dangling call"

    try:
        err = krun(rev, url, "k", ["hello phfs-k-write", "/evolve phfs-k-edit"], None, k_session)
        srv.requests.clear()
        return err or krun(rev, url, "k2", ["continue"], K2_LOG, k2)
    finally:
        srv.shutdown()
        srv.server_close()


# ---------- gate, approval, promotion ----------
def gate(snap):
    """compile, K-checks, then the revision's own tests on a fresh copy. Returns (ok, report)."""
    for name, src in sorted(snap.items()):
        if name.endswith(".py"):
            try:
                compile(src, name, "exec")
            except (SyntaxError, ValueError) as e:
                return False, f"compile: {name}: {e}"
    with tempdir() as t:
        write_tree(snap, Path(t, "k"))
        err = kchecks(Path(t, "k"))
        if err:
            return False, err
        write_tree(snap, Path(t, "tests"))
        rc, out = spawn([PY, "-S", "-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."], False,
                        env=gate_env(), timeout=TEST_TIMEOUT, cwd=Path(t, "tests"))
    return rc == 0, f"tests {'passed' if rc == 0 else 'FAILED (exit %s)' % rc}:\n{out[-4000:]}"


def gate_and_promote(snap):
    """Gate, show the diff, ask. Returns a note for the session log, or None if promoted."""
    cur, rid = current(), rev_id(snap)
    if rid == cur:
        return "no changes in staging"
    print(f"[kernel] gating {rid} ...", flush=True)
    try:
        ok, report = gate(snap)
    except KeyboardInterrupt:
        return "the user interrupted the gate"
    if not ok:
        print(f"[kernel] gate FAILED:\n{report}", flush=True)
        return report
    old = snapshot(REVS / cur) if cur else {}
    for k in sorted(set(snap) | set(old), key=lambda k: (not k.startswith("tests/"), k)):  # tests first
        a, b = (s.get(k, b"").decode("utf-8", "replace").splitlines(True) for s in (old, snap))
        sys.stdout.writelines(difflib.unified_diff(a, b, "a/" + k, "b/" + k))
    print("\n[kernel] " + " | ".join(report.strip().splitlines()[-3:]), flush=True)
    if (ask(f"promote {rid}? [y/N] ") or "").strip().lower() not in ("y", "yes"):
        return f"the user rejected revision {rid}"
    promote(snap, "promote")
    print(f"[kernel] promoted {rid}", flush=True)


def rollback(target=None):
    target = target or parent_of(current())
    found = [p.name for p in REVS.iterdir() if p.name.startswith(target)] if target and REVS.exists() else []
    if len(found) != 1:
        print(f"[kernel] no unique revision to roll back to ({target or 'rev 0 has no parent'})")
        return 1
    append_jsonl(LINEAGE, {"kind": "rollback", "id": found[0], "parent": current(), "ts": time.time()})
    print(f"[kernel] rolled back to {found[0]}")
    return 0


# ---------- supervisor ----------
def reset_staging(cur):
    """Staging = a fresh copy of the current revision. Moved aside first, so an undeletable file can't block it."""
    try:
        if STAGING.exists():
            old = STAGING.with_name(f"old-{time.time_ns()}")
            replace(STAGING, old)
            shutil.rmtree(old, ignore_errors=True)
        shutil.copytree(REVS / cur, STAGING)
        return True
    except OSError as e:  # e.g. Windows: a leftover process has its cwd or open files in staging
        print(f"[kernel] cannot reset {STAGING}: {e}\n[kernel] stop whatever uses it and rerun; if revs/{cur} is "
              "missing, `kernel.py rollback <id>` to a revision that exists")
        return False


def supervise(session):
    log = STATE / "sessions" / f"{session}.jsonl"
    while True:
        cur = current()
        if not reset_staging(cur):
            return 1
        rc = spawn(launch(REVS / cur, session, STATE, STAGING), True, env=child_env())
        if rc == 0:
            return 0
        if rc == EVOLVE_EXIT:
            try:
                note = gate_and_promote(snapshot(STAGING))
            except (OSError, KeyboardInterrupt) as e:  # unreadable staging file, failed promote, Ctrl-C at the diff
                note = f"the kernel could not gate or promote staging: {type(e).__name__}: {e}"
            if note:
                append_jsonl(log, {"t": "msg", "role": "user", "content": (KMSG + note)[:MSG_CAP]})
            continue
        choice = (ask(f"[kernel] harness crashed (exit {rc}). [r]ollback/[s]tart/[q]uit: ") or "q").strip()
        if choice == "r" and parent_of(cur):  # on rev 0, [r] just restarts
            rollback()
        elif choice not in ("r", "s"):
            return rc


def init():
    if current():
        print("already initialised: run `python3 kernel.py run --session bootstrap`")
        return 0
    snap = snapshot(ROOT / "seed" / "germ")
    ok, report = gate(snap)
    print(f"[kernel] seed gate: {report}" if not ok else "[kernel] seed passed the gate")
    if not ok:
        return 1
    print(f"[kernel] rev 0 = {promote(snap, 'seed')}")
    return supervise("bootstrap")


def main(argv):
    if not argv or argv[0] not in ("init", "run", "gate", "rollback"):
        print(__doc__)
        return 2
    sys.stdout.reconfigure(errors="backslashreplace")  # a non-UTF-8 console must not crash the diff
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        pid = LOCK.read_text(errors="replace").strip()
        print(f"[kernel] another kernel (pid {pid}) is running; delete {LOCK} if none is")
        return 1
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        if argv[0] == "init":
            return init()
        if not current():
            print("not initialised: run `python3 kernel.py init`")
            return 1
        if argv[0] == "run":
            return supervise(argv[2] if argv[1:2] == ["--session"] and len(argv) > 2 else "main")
        if argv[0] == "rollback":
            return rollback(argv[1] if len(argv) > 1 else None)
        note = gate_and_promote(snapshot(STAGING))
        if note:
            print(f"[kernel] not promoted: {note.splitlines()[0]}")
        return 1 if note else 0
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

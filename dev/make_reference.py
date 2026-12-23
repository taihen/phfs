"""Regenerate dev/reference/harness.py = seed/germ/harness.py + the c1-c3 changes. Run after editing the germ.
The rep() anchors are exact germ text; so are mutate() in dev/tests/test_kernel.py and CRASHER in test_e2e.py."""
import os
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
s = open('seed/germ/harness.py', encoding='utf-8', newline='').read()
def rep(a, b):
    global s
    assert s.count(a) == 1, a
    s = s.replace(a, b)
rep('"""PHFS germ (rev 0): ', '"""PHFS reference = germ + curriculum steps c1-c3 (dev only; the bootstrap fallback).\n')
rep('import json, os, shutil, subprocess, sys, urllib.error, urllib.request',
    'import json, os, shutil, signal, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request')
rep('BUDGET = 200   # model calls per user message: a crude stop (step c2 lowers it to 50)', 'BUDGET = 50    # model calls per user message (c2)')
rep('''    try:
        url = cfg["base_url"].rstrip("/") + "/chat/completions"
        req = urllib.request.Request(url, json.dumps(body).encode(), headers)
        with urllib.request.urlopen(req, timeout=600) as r:
            msg = json.loads(r.read())["choices"][0]["message"]
        if not isinstance(msg, dict):
            raise ValueError(f"unexpected response: {str(msg)[:300]}")
        return msg
    except urllib.error.HTTPError as e:
        err = f"HTTP {e.code}: {error_body(e)}"
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
''', '''    for attempt in range(4):  # c2: retry 429 and 5xx up to 3 times
        try:
            url = cfg["base_url"].rstrip("/") + "/chat/completions"
            req = urllib.request.Request(url, json.dumps(body).encode(), headers)
            with urllib.request.urlopen(req, timeout=600) as r:
                msg = json.loads(r.read())["choices"][0]["message"]
            if not isinstance(msg, dict):
                raise ValueError(f"unexpected response: {str(msg)[:300]}")
            return msg
        except urllib.error.HTTPError as e:
            with e:
                err = f"HTTP {e.code}: {error_body(e)}"
            if (e.code == 429 or e.code >= 500) and attempt < 3:
                time.sleep(BACKOFF * (attempt + 1))
                continue
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        break
''')
rep('''def model(messages, tools):
    return call(config(), messages, tools)''', '''def model(messages, tools):  # c3: polled thread, so Ctrl-C interrupts a slow call on every platform
    box = []
    t = threading.Thread(target=lambda: box.append(call(config(), messages, tools)), daemon=True)
    t.start()
    while t.is_alive():
        t.join(0.1)
    return box[0]''')
rep('def run_tool(name, input):\n    try:', '''def cap(text):  # c1: keep head and tail
    if len(text) <= CAP:
        return text
    half = CAP // 2
    return text[:half] + f"\\n[... {len(text) - 2 * half} chars omitted ...]\\n" + text[-half:]


def kill_tree(p):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    p.kill()  # in case the tree kill failed; never wait on a live child
    p.wait()


def shell(command):  # c3: own process group, polled, output to a temp file, whole tree killed
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(command, shell=True, cwd=WORKDIR, stdin=subprocess.DEVNULL, stdout=out,
                             stderr=subprocess.STDOUT, **group)
        end = time.monotonic() + TIMEOUT
        try:
            while p.poll() is None and time.monotonic() < end:
                time.sleep(0.05)
        except KeyboardInterrupt:
            kill_tree(p)
            raise
        timed_out = p.poll() is None
        if timed_out:
            kill_tree(p)
        out.seek(0)
        text = out.read().decode("utf-8", "replace")
    if timed_out:
        return text + f"[timed out after {TIMEOUT}s; process tree killed]", True
    return text + f"[exit {p.returncode}]", p.returncode != 0


def run_tool(name, input):  # c1: every result is capped in one place
    text, is_error = tool(name, input)
    return cap(text), is_error


def tool(name, input):
    try:''')
rep('''            r = subprocess.run(input["command"], shell=True, cwd=WORKDIR, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=TIMEOUT)
            return r.stdout.decode("utf-8", "replace") + f"[exit {r.returncode}]", r.returncode != 0
''', '''            return shell(input["command"])
''')
rep('    except Exception as e:  # includes subprocess.TimeoutExpired\n', '    except Exception as e:\n')
rep('print(f"[stopped after {BUDGET} model calls]")', 'print(f"[stopped: budget of {BUDGET} model calls reached; send another message to continue]")')
open('dev/reference/harness.py', 'w', encoding='utf-8', newline='').write(s)  # no CRLF on Windows

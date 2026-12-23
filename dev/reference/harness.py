"""PHFS reference = germ + curriculum steps c1-c3 (dev only; the bootstrap fallback).
model client, read/write/edit/shell, session log, /evolve, /bootstrap, model wizard.
Frozen test seams, module level and read at call time: model(messages, tools), turn(messages),
run_tool(name, input) -> (text, is_error), TIMEOUT, CAP, BUDGET, BACKOFF. Importing has no side effects."""
import json, os, shutil, signal, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from pathlib import Path

TIMEOUT = 120  # shell timeout, seconds
CAP = 16384    # tool-output cap in characters (enforced from curriculum step c1)
BUDGET = 50    # model calls per user message (c2)
BACKOFF = 1    # retry sleep in seconds (used from step c2)
HERE = Path(__file__).resolve().parent
ROOT = STATE = STAGING = LOG = WORKDIR = None  # set by main(); None on a bare import
INTERRUPTED = "interrupted: the harness restarted before this call returned; check state before retrying"


def ask(prompt):
    """One input line, or None on EOF. Off a TTY read byte by byte: the kernel shares stdin."""
    print(prompt, end="", flush=True)
    if sys.stdin.isatty():
        try:
            return input()
        except EOFError:
            return None
    buf = b""
    while True:
        c = os.read(0, 1)
        if c in (b"", b"\n"):
            return buf.decode("utf-8", "replace").rstrip("\r") if c or buf else None
        buf += c


def config():
    try:
        cfg = json.loads((STATE / "model.json").read_text(encoding="utf-8"))
        cfg = cfg if isinstance(cfg, dict) else {}
    except Exception:  # no state dir, no file or bad JSON: unconfigured
        cfg = {}
    url = os.environ.get("PHFS_KCHECK_URL")  # the gate's fake model: overrides base_url, drops the key
    return dict(cfg, base_url=url, key_env="") if url else cfg


def call(cfg, messages, tools):
    """One non-streaming chat-completions request. Errors come back as an error message, never raised."""
    if not cfg.get("base_url"):
        return {"role": "assistant", "content": "[error] no model configured", "error": True}
    key = os.environ.get(str(cfg.get("key_env") or ""), "").strip()
    body = dict(model=cfg.get("model", ""), messages=messages, **({"tools": tools} if tools else {}))
    headers = {"Content-Type": "application/json", **({"Authorization": "Bearer " + key} if key else {})}
    for attempt in range(4):  # c2: retry 429 and 5xx up to 3 times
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
    return {"role": "assistant", "content": "[error] " + err, "error": True}


def error_body(e):
    try:
        return e.read()[:500].decode("utf-8", "replace")
    except Exception:  # a truncated error body must not escape call()
        return "(unreadable body)"


def model(messages, tools):  # c3: polled thread, so Ctrl-C interrupts a slow call on every platform
    box = []
    t = threading.Thread(target=lambda: box.append(call(config(), messages, tools)), daemon=True)
    t.start()
    while t.is_alive():
        t.join(0.1)
    return box[0]


def schema(name, desc, *params):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {p: {"type": "string"} for p in params}, "required": list(params)}}}


TOOLS = [schema("read", "Read a text file.", "path"),
         schema("write", "Create or overwrite a text file.", "path", "content"),
         schema("edit", "Replace the single occurrence of old with new in a file.", "path", "old", "new"),
         schema("shell", "Run a shell command; returns its output and exit code.", "command")]


def resolve(path, writing=False):
    """Relative paths start at WORKDIR (staging during /evolve) or the cwd. Writes to kernel files are refused."""
    p = Path(os.path.realpath(Path(WORKDIR or os.getcwd(), os.path.expanduser(path))))
    if writing and ROOT:  # guards against accidents, not against a determined agent
        r, q = os.path.normcase(os.path.realpath(ROOT)), os.path.normcase(str(p))
        if q in (os.path.join(r, "kernel.py"), os.path.join(r, "state", "lineage.jsonl")) \
                or q.startswith(os.path.join(r, "revs") + os.sep):
            raise PermissionError(f"{path} is protected (kernel.py, revs/, state/lineage.jsonl)")
    return p


def cap(text):  # c1: keep head and tail
    if len(text) <= CAP:
        return text
    half = CAP // 2
    return text[:half] + f"\n[... {len(text) - 2 * half} chars omitted ...]\n" + text[-half:]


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
    try:
        if name == "read":
            with open(resolve(input["path"]), encoding="utf-8", errors="replace", newline="") as f:
                return f.read(), False
        if name in ("write", "edit"):
            p, content = resolve(input["path"], writing=True), input.get("content")
            if name == "write" and not isinstance(content, str):  # check before open() truncates the file
                return "write needs a string content argument", True
            if name == "edit":
                with open(p, encoding="utf-8", newline="") as f:
                    text = f.read()
                n = text.count(input["old"]) if input["old"] else 0
                if n != 1:
                    return f"edit needs exactly one match of old; found {n}", True
                content = text.replace(input["old"], input["new"])
            p.parent.mkdir(parents=True, exist_ok=True)
            data = content.encode("utf-8")  # fails on unencodable text before open() truncates the file
            with open(p, "wb") as f:
                f.write(data)
            return f"{name}: {p} ({len(content)} chars)", False
        if name == "shell":
            return shell(input["command"])
        return f"unknown tool: {name}", True
    except Exception as e:
        return f"{type(e).__name__}: {e}", True


def log(rec):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")


def add(messages, role, content):
    messages.append({"role": role, "content": content})
    log({"t": "msg", "role": role, "content": content})


def replay(path):
    """Rebuild messages from the log. Skips unknown, mistyped and torn records; never runs a tool.
    An intent without a result was interrupted: it gets an 'interrupted' tool message and is never re-run."""
    msgs, open_ids, last = [], [], {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        r = r if isinstance(r, dict) else {}
        has = lambda **types: all(isinstance(r.get(k), t) for k, t in types.items())  # noqa: E731
        if r.get("t") == "msg" and has(role=str, content=str):
            msgs += [{"role": "tool", "tool_call_id": i, "content": INTERRUPTED} for i in open_ids]
            open_ids, last = [], {"role": r["role"], "content": r["content"]}
            msgs.append(last)
        elif r.get("t") == "intent" and has(id=str, name=str, input=dict):
            if last.get("role") != "assistant":
                last = {"role": "assistant", "content": ""}
                msgs.append(last)
            last["content"] = last["content"] or None
            last.setdefault("tool_calls", []).append({"id": r["id"], "type": "function", "function": {
                "name": r["name"], "arguments": json.dumps(r["input"])}})
            open_ids.append(r["id"])
        elif r.get("t") == "result" and r.get("id") in open_ids and has(content=str):
            open_ids.remove(r["id"])
            msgs.append({"role": "tool", "tool_call_id": r["id"], "content": r["content"]})
    return msgs + [{"role": "tool", "tool_call_id": i, "content": INTERRUPTED} for i in open_ids]


def tool_calls(m):
    """The well-formed tool calls in a model reply (a string id and a function object); others are ignored."""
    raw = m.get("tool_calls") if isinstance(m.get("tool_calls"), list) else []
    return [c for c in raw if isinstance(c, dict) and isinstance(c.get("id"), str)
            and isinstance(c.get("function"), dict) and isinstance(c["function"].get("name"), str)]


def turn(messages):
    for _ in range(BUDGET):
        m = model(messages, TOOLS)
        if m.get("error"):
            print(m.get("content"))
            return
        calls = tool_calls(m)
        add(messages, "assistant", m.get("content") or "")
        print(m.get("content") or "")
        if not calls:
            return
        messages[-1].update(content=m.get("content") or None, tool_calls=calls)
        for c in calls:
            f, args = c["function"], {}
            try:  # usually a JSON string; some servers send an object
                raw = f.get("arguments") or "{}"
                args = raw if isinstance(raw, dict) else json.loads(raw)
            except (TypeError, ValueError):
                pass
            args = args if isinstance(args, dict) else {}
            log({"t": "intent", "id": c["id"], "name": f.get("name"), "input": args})
            print(f"[{f.get('name')}] {json.dumps(args)[:160]}")
            text, err = run_tool(f.get("name"), args)
            log({"t": "result", "id": c["id"], "content": text, "is_error": err})
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": text})
    print(f"[stopped: budget of {BUDGET} model calls reached; send another message to continue]")


def pending():
    """Curriculum steps whose test is not yet in this revision's tests/."""
    root = Path(ROOT, "seed", "curriculum") if ROOT else None
    if not root or not root.is_dir():
        return []
    done = {p.name for p in (HERE / "tests").glob("test_*.py")}
    return [d for d in sorted(root.iterdir()) if step_test(d).exists() and step_test(d).name not in done]


def step_test(step):
    return step / f"test_{step.name}.py"


def bootstrap_request(messages, evolve, step):
    """/bootstrap = /evolve with a pre-written request and a human-written test, on a fresh message list."""
    tag = f"Bootstrap step {step.name}:"
    start = max([i for i, m in enumerate(messages) if tag in str(m.get("content"))], default=len(messages))
    # the first [kernel] note after the last attempt at this step is that attempt's result
    notes = [m["content"] for m in messages[start:] if str(m.get("content")).startswith("[kernel]")][:1]
    shutil.copy(step_test(step), STAGING / "tests")
    task = (step / "task.md").read_text(encoding="utf-8")
    return "\n\n".join([evolve, tag, task, f"The test is given: tests/{step_test(step).name}."] + notes)


def wizard():
    print("No model configured. base_url examples: https://api.openai.com/v1 | https://api.anthropic.com/v1/"
          " | http://localhost:11434/v1 (Ollama, no key)")
    while True:
        cfg = {}
        for key, prompt in (("base_url", "base_url: "), ("model", "model: "),
                            ("key_env", "key_env, the NAME of the env var holding the key [OPENAI_API_KEY]: ")):
            cfg[key] = ask(prompt)
            if cfg[key] is None:  # EOF at any prompt quits
                return False
            cfg[key] = cfg[key].strip()
        cfg["key_env"] = cfg["key_env"] or "OPENAI_API_KEY"
        m = call(cfg, [{"role": "user", "content": "Call the probe tool now."}], [schema("probe", "Probe.", "ok")])
        if any(c["function"].get("name") == "probe" for c in tool_calls(m)):
            STATE.mkdir(parents=True, exist_ok=True)
            (STATE / "model.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
            return True
        print(f"probe failed (the model must answer with a tool call): {str(m.get('content'))[:500]}")


def main():
    global ROOT, STATE, STAGING, LOG, WORKDIR
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))  # --session ID --state DIR --staging DIR
    STATE, STAGING = Path(args["--state"]).resolve(), Path(args["--staging"]).resolve()
    ROOT, LOG = STATE.parent, STATE / "sessions" / f"{args['--session']}.jsonl"
    sys.stdout.reconfigure(errors="backslashreplace")  # odd model text (lone surrogates) must not crash a print
    try:
        if not config().get("base_url") and not wizard():
            sys.exit(0)
    except KeyboardInterrupt:
        sys.exit(0)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size and not LOG.read_bytes().endswith(b"\n"):
        with open(LOG, "ab") as f:
            f.write(b"\n")  # heal a torn last line before appending
    fill = dict(os=sys.platform, shell=os.environ.get("COMSPEC", "cmd.exe") if os.name == "nt" else "/bin/sh",
                staging=STAGING, python=sys.executable)
    text = (HERE / "prompt.md").read_text(encoding="utf-8")
    for key, value in fill.items():  # not str.format: prompt.md may contain other braces
        text = text.replace("{%s}" % key, str(value))
    system, _, evolve = text.partition("\n## evolve\n")
    messages = [{"role": "system", "content": system.strip()}] + replay(LOG)
    steps = pending()
    print(f"PHFS {HERE.name}: replayed {len(messages) - 1} messages. /evolve <request>, /quit"
          + (f"\nbootstrap: next {steps[0].name} ({len(steps)} pending): type /bootstrap" if steps else ""))
    while True:
        try:
            line = ask("> ")
            if line is None or line.strip() == "/quit":
                sys.exit(0)
            line = line.strip()
            if line == "/bootstrap" and not steps:
                print("bootstrap: nothing pending")
            elif line == "/bootstrap" or line == "/evolve" or line.startswith("/evolve "):  # both end in exit 10
                if line == "/bootstrap":
                    request, messages = bootstrap_request(messages, evolve, steps[0]), messages[:1]
                else:
                    request = f"{evolve}\n\nRequest: {line[len('/evolve'):].strip()}"
                WORKDIR = STAGING
                add(messages, "user", request)
                turn(messages)
                if line == "/bootstrap":  # undo accidental edits to the human-written test
                    shutil.copy(step_test(steps[0]), STAGING / "tests")
                sys.exit(10)
            elif line:
                add(messages, "user", line)
                turn(messages)
        except KeyboardInterrupt:  # rebuild from the log, so an interrupted tool call gets its tool message
            WORKDIR, messages[1:] = None, replay(LOG)
            print("\n[interrupted]")


if __name__ == "__main__":
    main()

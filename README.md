<div align="center">
  <img src=".github/images/icon.svg" alt="PHFS icon" width="80" height="80">
  <h1 align="center">PHFS</h1>
  <p align="center">
    Personal Harness From Scratch: a coding agent that rewrites itself.
  </p>
  <p align="center">
    <a href="https://github.com/taihen/phfs/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/taihen/phfs/actions/workflows/ci.yml/badge.svg"></a>
    <img alt="Python 3.9+" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white">
    <img alt="Dependencies: none" src="https://img.shields.io/badge/dependencies-none-blue">
    <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  </p>
</div>

PHFS is a small locked **kernel** (`kernel.py`) plus an evolvable **harness** (`harness.py`), a coding agent with `read`, `write`, `edit` and `shell` tools. The harness changes its own code with `/evolve`. The kernel tests every change, shows you the diff, and stores each approved version as an immutable, hash-named revision that you can roll back to.

The harness starts deliberately incomplete and builds its missing pieces itself with `/bootstrap`. Everything is Python standard library and runs on Linux, macOS and Windows.

**Get started:** [clone and init](#installation), jump to [usage examples](#usage), or let the harness [build itself](#self-build). For background on the project, see the [post on taihen.org](https://taihen.org/posts/phfs-personal-harness-from-scratch/).

> [!WARNING]
> **No security boundary.** By default the agent can do anything you can, and it does not ask before it runs a shell command. The only guard is against accidents: `write` and `edit` refuse `kernel.py`, `revs/` and `state/lineage.jsonl`. If that is not acceptable, run PHFS in a container or a VM.

## Features

- **Locked kernel, evolvable harness:** the kernel is a supervisor that never imports the harness. It launches the current revision as a child process and owns revisions, the gate, approval and rollback.
- **Self-evolution (`/evolve`):** the agent edits a copy of its own source in `work/staging/` and adds a test. The running revision is never touched.
- **Self-build (`/bootstrap`):** three curriculum steps, each a human-written test the model must make pass.
- **Gated changes:** every change must compile, pass a scripted session and a replay against a built-in fake model, and pass all of the revision's tests before you are asked to approve the diff.
- **Immutable revisions:** each approved version is stored in `revs/<id>/`, named by its content hash and never deleted. `rollback` returns to any of them.
- **Resumable sessions:** messages, tool intents and tool results are logged, so a restart replays the session without re-running tools.
- **Any OpenAI-compatible endpoint:** OpenAI, Anthropic, OpenRouter, DeepSeek or a local Ollama, as long as the model supports tool calls.

## Installation

Requires Python 3.9 or later. There is nothing to install beyond Python itself.

```bash
# Clone the repository
git clone https://github.com/taihen/phfs.git
cd phfs

# Put your API key in any environment variable; the wizard asks for the variable's NAME, never its value
export OPENAI_API_KEY=...

# Gate the seed harness, store it as rev 0 and start the setup wizard
python3 kernel.py init
```

The wizard asks for an endpoint, a model and the name of your key variable. See [Reference](#reference) for the details.

## Usage

```bash
# Everyday run (default session: main), from the directory you want the agent to work in
python3 kernel.py run

# Run in a separate named session
python3 kernel.py run --session NAME

# Gate whatever is in work/staging/ by hand
python3 kernel.py gate

# Roll back to the parent revision
python3 kernel.py rollback

# Roll back to a specific revision id (a unique prefix is enough)
python3 kernel.py rollback 3f2a
```

Inside the harness:

```text
> any request                              # a normal agent turn
> /evolve add a tool that fetches a URL    # change the harness itself
> /bootstrap                               # build the next missing capability
> /quit                                    # or EOF (Ctrl-D, or Ctrl-Z Enter on Windows)
```

After a passing gate, approving the diff stores the revision and restarts the harness on the same session. A failing gate's output goes back into the session as a `[kernel]` message, and so does a rejection. Either way the old revision restarts.

## Self-build

Type `/bootstrap` three times. Each step is an ordinary `/evolve`: gate, diff, then `promote <id>? [y/N]`.

| Step          | Capability                                                                       |
| ------------- | -------------------------------------------------------------------------------- |
| `c1_outcap`   | Tool results capped at 16 KB (head and tail kept)                                |
| `c2_budget`   | At most 50 model calls per message; HTTP 429/5xx retried                         |
| `c3_proctree` | `shell` kills the whole process tree on timeout; Ctrl-C works during model calls |

If a step keeps failing:

- run `/bootstrap` again, since the gate output from the last attempt goes back to the model;
- `/evolve` with a hint;
- delete `state/model.json` and switch to a stronger model;
- or copy `dev/reference/harness.py` and the step tests into `work/staging/`, then run `python3 kernel.py gate`.

## Reference

<details>
<summary><strong>Setup wizard and model configuration</strong></summary>

On first start the wizard asks for:

| Setting    | Description                                                                                                                                                       |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `base_url` | Any OpenAI-compatible chat-completions endpoint, for example `https://api.openai.com/v1`, `https://openrouter.ai/api/v1` or `http://localhost:11434/v1` (Ollama). |
| `model`    | A model id that supports tool calls.                                                                                                                              |
| `key_env`  | The name of the environment variable that holds the key. The default is `OPENAI_API_KEY`. If the variable is unset, no key is sent.                               |

The wizard sends one probe request and continues only once the model answers it with a tool call. Answers go in `state/model.json`. To switch models, delete that file and restart.

</details>

<details>
<summary><strong>Gate, revisions and sessions</strong></summary>

- **Exit codes:** the harness exits `0` to quit and `10` when staging is ready for the gate. Anything else is a crash.
- **The gate** runs four checks:
  - Every `.py` file must compile.
  - A scripted session against a built-in fake model must make a tool call, then edit staging through `/evolve` and exit `10`.
  - A replay of a frozen session log with an interrupted tool call must not re-run that call, and must tell the model it was interrupted.
  - All of the revision's tests must pass, in a fresh copy, with a 120 s timeout.
- **Revisions:** each approved tree is stored in `revs/<id>/`, where the id is the first 16 hex characters of a sha256 over the tree. Revisions are never deleted.
- **Lineage:** `state/lineage.jsonl` records every `seed`, `promote` and `rollback`. The last line names the current revision.
- **Sessions:** every message, tool intent and tool result is appended to `state/sessions/<name>.jsonl`. A restart replays the log without re-running tools. An intent with no result becomes an "interrupted" tool message.

</details>

<details>
<summary><strong>Recovery</strong></summary>

| Problem                                    | Fix                                                                                                                                           |
| ------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| The harness crashes                        | The kernel offers `[r]ollback/[s]tart/[q]uit`. Rollback goes to the parent revision                                                           |
| A promoted revision disappoints you        | `/quit`, then `python3 kernel.py rollback [ID]`                                                                                               |
| You want to fix something by hand          | Edit `work/staging/`, then run `python3 kernel.py gate`                                                                                       |
| `kernel.py` itself is damaged              | `git checkout kernel.py`                                                                                                                      |
| "another kernel is running"                | Delete `state/kernel.lock` if no kernel is running                                                                                            |
| A session has outgrown the model's context | `python3 kernel.py run --session NEW`, or `/evolve` a compactor                                                                               |
| Leftover `work/old-*` directories          | Safe to delete. The kernel moves staging aside before each restart                                                                            |
| "cannot reset work/staging"                | Stop whatever still uses it, such as a server started from staging, and rerun. If `revs/<id>` is missing, roll back to a revision that exists |

</details>

<details>
<summary><strong>Repository layout and version control</strong></summary>

```text
kernel.py              locked kernel: supervisor, revisions, gate, approval, rollback, init
seed/germ/             rev 0: harness.py, prompt.md, tests/ (util.py is the shared test stub)
seed/curriculum/       the /bootstrap steps: task.md + test_<step>.py each
dev/                   development only: reference harness, curriculum check, kernel tests, LOC counter
revs/<id>/             immutable revisions
work/staging/          the copy that /evolve edits
state/                 lineage.jsonl, model.json, sessions/, kernel.lock
```

- A fresh clone has no `revs/` and no `state/`, so `init` works.
- **Commit `revs/` and `state/lineage.jsonl` together, or not at all.** A lineage without its revisions breaks a clone.
- `.gitignore` leaves out sessions, `model.json`, the lock and `work/`. `.gitattributes` turns off line-ending conversion so revision hashes match on every OS.

</details>

<details>
<summary><strong>Development and testing</strong></summary>

```bash
# Kernel tests, gate matrix and a piped end-to-end run, each in a temp copy
python3 -B -m unittest discover -s dev/tests

# Each curriculum step fails on the germ; the reference harness passes them all
python3 -B dev/check_curriculum.py

# LOC budgets (non-blank, non-comment lines): kernel 345, germ 260, germ tests 130
python3 dev/loc.py

# Regenerate dev/reference/harness.py after editing the germ
python3 dev/make_reference.py

# Ctrl-C pass on a pseudo-terminal (Linux and macOS): prompt, model call, shell, then /quit
python3 dev/p7_pty.py
```

</details>

## License

[MIT](LICENSE)

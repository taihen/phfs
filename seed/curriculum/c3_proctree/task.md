# C3: process tree and Ctrl-C

1. `shell` starts its command in its own session on POSIX (`start_new_session=True`) or with
   `CREATE_NEW_PROCESS_GROUP` on Windows. On timeout (`TIMEOUT`) and on Ctrl-C (KeyboardInterrupt) it kills the
   whole process tree (`os.killpg` with SIGKILL; `taskkill /T /F /PID` on Windows), not just the direct child.
   Poll the child instead of blocking, and send output to a temporary file rather than a pipe, so a grandchild that
   keeps the pipe open cannot block the return.
2. Run the model request in a daemon thread that the main thread polls with a short `join` timeout, so Ctrl-C
   interrupts a slow model call on every platform.

The test covers the timeout. Ctrl-C is checked by hand.

The frozen test seams (keep them module level and read at call time, never bound as default arguments):
`model(messages, tools) -> assistant message dict`, `turn(messages)`, `run_tool(name, input) -> (text, is_error)`,
and the constants `TIMEOUT`, `CAP`, `BUDGET` and `BACKOFF`.

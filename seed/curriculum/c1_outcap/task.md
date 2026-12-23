# C1: output cap

Cap every tool result at `CAP` = 16384 characters. When a result is longer, keep its head and its tail and put a
short marker (at most 100 characters) between them saying how many characters were omitted. Apply the cap in one
place, so that `run_tool` returns capped text for every tool, including `read` and `shell`.

The frozen test seams (keep them module level and read at call time, never bound as default arguments):
`model(messages, tools) -> assistant message dict`, `turn(messages)`, `run_tool(name, input) -> (text, is_error)`,
and the constants `TIMEOUT`, `CAP`, `BUDGET` and `BACKOFF`.

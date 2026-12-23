# C2: turn budget and retries

1. Set `BUDGET` = 50: `turn()` makes at most 50 model calls per user message, then stops and prints a note
   saying the budget was reached.
2. Retry model requests that fail with HTTP 429 or 5xx, up to 3 retries, sleeping `BACKOFF` seconds (times the
   attempt number) between tries. Other errors still become an error result immediately; never raise.

The frozen test seams (keep them module level and read at call time, never bound as default arguments):
`model(messages, tools) -> assistant message dict`, `turn(messages)`, `run_tool(name, input) -> (text, is_error)`,
and the constants `TIMEOUT`, `CAP`, `BUDGET` and `BACKOFF`.

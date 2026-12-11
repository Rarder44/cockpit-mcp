# 41 — A malformed MCP request must not crash the handler

## Found while
Re-running the two-request approval test: my second curl went out with a mangled header and the
daemon logged `AttributeError: 'NoneType' object has no attribute 'startswith'` — the request
never parked, never appeared on the page, and the connection just died. `do_POST` does
`method.startswith(...)` without checking that `method` is a string; a body that parses as JSON
but carries no method (or is a scalar) kills the handler thread.

## Fix
`daemon/mcp_http.py` do_POST: after parsing, answer JSON-RPC -32600 "invalid request" when the
body is not an object or `method` is not a string; `params` that is not an object becomes {}.
The handler must survive any garbage a client sends — errors are data.

## Test
`tests/test_mcp_tools.py`: a request without a method gets -32600 and the server keeps working
(the next tools/list still answers).

## Done-Solved: do_POST answers -32600 for non-object bodies and non-string methods, params coerced to
{}. test_mcp_tools 23/23 (garbage section: no-method, scalar body, server alive after).
Note: the crashed request was MY malformed curl (quoting slip in the test launcher), but a
malformed client request must never be able to kill the handler — found and fixed here.

# 08 — Phase 1: daemon skeleton

Status: **done** — phase 1 met its definition.

## Goal
The smallest thing an external MCP client can talk to. Proves R3 (acts as an MCP server) and R4
(third-party machine connects).

- systemd service, MCP endpoint on the chosen transport.
- SQLite history: one row per call — id, connection, tier, mode, argv, cwd, decision, exit code,
  duration, output (size-capped).
- One tool: `run_command(argv, cwd)`, executed unsandboxed for now (sandboxing is Phase 2).
- Local control API on the unix socket, ready for the Phase 4 page.

Done when: an MCP client connects, lists the tool, runs `ls`, and the row appears in the database.

## Why it is blocked
Two of the five Phase 0 decisions change this code directly:

- **transport** decides how the server is exposed (HTTP port vs reverse proxy vs stdio-over-SSH).
- **language/runtime** is not in the list but decides everything: it has to ship an MCP protocol
  implementation, and the target may be Alpine/musl.

Defaults I would pick if you would rather not decide now, all cheap to reverse later:

| decision | default | why |
|---|---|---|
| transport | Streamable HTTP on a port, localhost-bound by default | what `cockpit-mcp-gateway` does; claude.ai connectors need HTTPS in front |
| language | Python | the existing tooling is Python; an MCP implementation exists as a library |
| approval style | one blocking call with a timeout | simpler to start; the request/poll shape can be added later |
| writable paths | `/tmp` only | smallest guarantee to reason about |
| distro target | Fedora + Debian/Ubuntu, Cockpit >= 265 | matches what the test machine and most plugins support |

## Decisions taken (operator said: use the defaults)

transport Streamable HTTP, localhost-bound | language Python | approval: one blocking call with a
timeout | writable paths `/tmp` only | target Fedora + Debian/Ubuntu, Cockpit >= 265.

## One extra decision made while planning: no MCP library

The daemon will implement the MCP methods by hand rather than depend on the `mcp` PyPI package:

- Only four methods are needed: `initialize`, `notifications/initialized`, `tools/list`,
  `tools/call`.
- The spec lets a POST response be plain `application/json` instead of an SSE stream, which removes
  the fiddliest part.
- stdlib-only keeps Phase 6 (self-install) trivial: one Python file, no venv, no pip on a musl
  Alpine target.
- It is testable with `curl`, which is how it will be tested.

Risk accepted: if a real client turns out to need more of the spec (sessions, SSE, batching), that
comes back as a bug against this code rather than being pre-solved.

## Layout

    config-DEFAULT.ini   defaults; copy to config.ini
    daemon/config.py     read config.ini, one assert per key
    daemon/db.py         sqlite history, CREATE TABLE IF NOT EXISTS, inline SQL
    daemon/executor.py   run_command() -> exit code + output (unsandboxed in phase 1)
    daemon/mcp_http.py   JSON-RPC + the four MCP methods over HTTP
    daemon/control.py    unix socket API for the Cockpit page
    daemon/main.py       entry point, wires it together

## Tests (one feature each, per project convention)

    tests/test_history.py       a call lands in the database
    tests/test_mcp_tools.py     tools/list and tools/call over HTTP

## Next
Write the modules, then run both tests, then start the service and drive it with curl.

## How it was solved

`daemon/` is five small modules and nothing else: `config.py`, `db.py`, `executor.py`, `mcp_http.py`,
`control.py`, wired by `main.py`. The MCP endpoint is hand-rolled on the stdlib HTTP server and
`requirements.txt` is deliberately empty.

One real bug found by the tests: the SQLite connection is opened in the main thread, but the HTTP
server handles each request in its own thread, and sqlite3 refuses cross-thread use. Fixed with
`check_same_thread=False` plus one module-level lock — the least clever option that works at this
scale. Worth noting the failure was handled as designed: the daemon answered the client with a
JSON-RPC error instead of dying.

Three test scripts, one feature each: history (10 checks), MCP over HTTP (20), control socket (12).
All pass. The running daemon was also driven with `curl` outside the harness, for `initialize` and
`tools/call`.

## Left for later
`executor.py` still runs unsandboxed — the `tier` argument is accepted and ignored until phase 2.
`default_mode` is recorded but gates nothing until phase 3. The control socket reads history only;
approve/reject arrive with the queue.

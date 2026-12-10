# 08 — Phase 1: daemon skeleton

Status: **blocked on the Phase 0 answers** — nothing written yet.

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

## Next
Answer the five questions in `ROADMAP.md` Phase 0 (or say "use your defaults"), then write the
service and the single tool.

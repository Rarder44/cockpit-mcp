# 14 — Final review of the whole build

Status: **done**. Phases 1-6 built; phase 7 deprioritised by the operator.

## What exists now

Everything in the original specification is implemented and tested:

| requirement | where | how it is proven |
|---|---|---|
| R1 a page in the Cockpit dashboard | `plugin/` | manifest registers it; page logic tested against a stubbed `cockpit` |
| R2 see the requests, with output history | `daemon/db.py`, page | `test_history.py`, `test_control_socket.py` |
| R3 acts as an MCP **server** | `daemon/mcp_http.py` | `test_mcp_tools.py`, `test_integration.py` |
| R4 a third-party machine connects | HTTP endpoint + tokens | `test_identity.py` |
| R5 three privilege tiers | `daemon/sandbox.py` | `test_sandbox.py`, `test_identity.py` |
| R6 auto vs approval mode | `daemon/approval.py` | `test_approval.py`, `test_integration.py` |
| R7 rejection reason to the model | `approval.py` → tool result | `test_integration.py` asserts the reason arrives verbatim |
| R8 approval runs it with the tier's privileges | `mcp_http.py` | `test_integration.py` |

Suites: history 10, MCP tools 20, sandbox 17, approval 16, control socket 14, identity 18,
integration 21, plugin page 24. All pass on the local machine and on the target.

## Verified on real hardware, not only in tests

On the target container, with the daemon started from the **installed** config: a write attempt
parked, the page rejected it with a typed reason, the client received
`the operator did not approve this command. Reason given: not in this session` with `isError: true`,
and the file was **not** created. `install.sh` was also run for real: 10 ok, 0 failed.

## What the tests caught that reading would not have

- sqlite3 refuses cross-thread use, and the HTTP server runs one thread per request.
- A `pending` event also carries `tier`, so the page's status branch swallowed every approval.
- A second daemon could **steal the socket path** from a running one by unlinking it.
- A second instance that failed to bind its port left a stale socket behind.
- Two older suites broke once `read_only` became the default, because a machine without bubblewrap
  correctly refuses — they failed for the right reason and the wrong message.
- Two of my own probe tests were false negatives (`/proc/1/mem`, `oom_score_adj` are refused
  everywhere), caught by adding control cases.

## Honest gaps

- The page has never been rendered inside a real Cockpit. Logic is tested against a stub; layout is not.
- The systemd unit has never run under systemd (the target uses s6).
- `--ro-bind / /` was verified on a clean container, not on a host with nfs/overlayfs/other volumes.
- Approval blocks the model's tool call; a client with a short timeout may abandon it.
- No redaction of secrets before they reach the history — the operator's decision, not an oversight.

## If work resumes

The most valuable next thing is **a real Cockpit installation**: it would close the page-rendering
gap and let the approval flow be exercised by hand. Second is running the whole thing against a real
MCP client (Claude Desktop or Claude Code) to find out what the protocol actually needs, since the
server is hand-rolled.

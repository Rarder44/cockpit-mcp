# pi MCP client rejected: header missing "Bearer " prefix

## Problem
After installing the MCP server and registering it in the project `.pi/mcp.json`, calls through the
`mcp__cockpit_mcp__run_command` tool failed with "MCP server requires authentication" /
`unauthorised: no valid token` (daemon `mcp_http.py` only accepts `Authorization: Bearer <token>`
or an `X-MCP-Token` header).

The header value was `!cat .pi/cockpit-mcp.token`, which sends the raw token without the `Bearer `
prefix, so the daemon saw an empty token.

## Fix
Header value changed to:

```
!printf 'Bearer %s' "$(cat /mnt/dati/Linux_Win_share/Projects/cockpit-mcp/.pi/cockpit-mcp.token)"
```

(Pi docs `mcp.md`: a `!command` must make up the whole header value; `$(...)` works.)

## Verification
Direct curl against `http://192.168.1.240:8765/mcp`:
- `tools/call` without token → `-32001 unauthorised: no valid token`.
- `tools/call` with `Authorization: Bearer <token>` → command runs, parked in the approval queue
  (token's mode is `approval`, the default) and returns `"not approved: nobody answered in time"`
  after 120 s when nobody answers on the Cockpit page. Expected behaviour.

## Note
Pi reads `.pi/mcp.json` at session start; a new (or restarted) session is needed for the fixed
header to take effect.
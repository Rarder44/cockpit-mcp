# 25 — Updates button carries the status, token box shrinks, MCP address shown

## What the operator asked for

1. The "Updates" button itself should show the state: "up to date v<version>", so the separate
   status line next to it ("Up to date (v…)") can be removed.
2. Button colors: green when up to date, yellow while "checking…", blue when a new version exists.
3. The token input in the top bar is too wide — shrink it.
4. Next to the token, show the MCP address (the URL the LLM connects to) with a copy button, so it
   can be pasted directly into the LLM client.

## Plan

- `plugin/index.html`: drop `<span id="update-status">`, put the version text into
  `#btn-check-ver` itself. Add an address box (readonly input + copy button) next to `.tokenbox`.
- `plugin/app.js`:
  - `renderUpdate()` no longer writes a status line; it sets the button text + a state class
    (`upd-ok` green / `upd-checking` yellow / `upd-new` blue) and puts any error into the button's
    `title` (errors stay in the console; the banner still shows the Install action).
  - The `settings` response now also carries `mcp_url`; the page fills `#addr-input` with it and
    `#addr-copy` copies it.
- `plugin/style.css`: shrink `.tokenbox`, add `.addrbox`, add the three button state classes.
- `daemon/control.py`: `settings` response gains `"mcp_url": "http://<http_bind>:<http_port>/mcp"`.
  If bind is `0.0.0.0` the page replaces it with `location.hostname` (the daemon cannot know the
  LAN address the browser reached Cockpit on).

## Answer to the operator's question (mode dropdown)

Just changing the dropdown is enough. The change event sends `set_settings` over the unix socket;
the daemon updates the live config AND persists it to SQLite immediately. Every command that
arrives afterwards (via the system token) uses the new tier/mode right away — no restart, no extra
step. Commands already parked in the approval queue keep the mode they were parked with.

## Status

Done. `renderUpdate()` in `plugin/app.js` now maps the state onto the button (`upd-ok` /
`upd-checking` / `upd-new` classes in `plugin/style.css`); errors go into the button `title` and
the console instead of the removed status line. The daemon's `settings` response carries
`mcp_url` built from `http_bind`/`http_port`; the page swaps `0.0.0.0` for `location.hostname`.
`tests/test_update.js` updated to the new expectations (21 passed), `test_plugin.js` (33) and
`test_control_socket.py` (18), `test_system_token.py` (14) all pass.
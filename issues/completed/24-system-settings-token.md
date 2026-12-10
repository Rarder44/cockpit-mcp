# 24 — System-wide settings bar + one Bearer token; drop per-client registration UI

Status: **completed**

## What the operator asked
- Tier/mode are SYSTEM settings, not per-client. The registration-with-a-name model goes away
  from the page. Two dropdowns (tier, mode) with a short description, in a white bar BELOW the
  top bar (which keeps filter/reload/updates).
- One token for the whole system, shown in a read-only box next to the branding (top), with a
  copy button and a regenerate button. MCP servers authenticate with it as Bearer.
- Daemon log: collapsed by default, like the clients section was.
- Commands block stays as it is.
- Remove: the "Tier: ... Mode: ..." banner (it floats away from the top and says nothing new)
  and the empty yellow bar (that is the update-banner: CSS `display:flex` overrode the `hidden`
  attribute, so it showed empty all the time).

## Fix
- db: `settings(key, value)` table, get_setting/set_setting.
- control: `settings`, `set_settings` (validates, persists, updates in-memory cfg),
  `token` / `regenerate_token` (plaintext in the db — the db is root-only; NOTE comment).
- main: loads persisted tier/mode over the config defaults; generates the system token once.
- mcp_http `_identity`: system token first (grants the page's tier/mode, connection "system"),
  then registered connections (kept for compatibility, tests still use them), then the old
  no-auth default when require_token is false.
- page: token box + copy/regen in the top bar; settings bar with the two dropdowns; banner only
  for down/runtime errors; clients section deleted; `[hidden]{display:none!important}` CSS fix;
  daemon log in a collapsed <details>.
- tests: new test_system_token.py (Bearer with the system token runs as the default tier);
  test_plugin.js updated (settings/token checks replace the clients ones).

## How it was solved
- db: `settings` table + get/set. control: `settings`, `set_settings`, `token`,
  `regenerate_token` (plaintext on purpose, NOTE in the code: the db is root-only).
  main.py: persisted tier/mode win over the config defaults; a token is generated once.
- mcp_http `_identity`: system token first (connection name "system"), then registered
  connections (kept: test_identity still uses them), then the old require_token=false default.
- page: token box (read-only + copy + regen) in the top bar; settings bar with the two dropdowns
  under the top bar; banner only for failures (hidden while connected); clients section deleted
  from the page (the daemon API stays for compatibility); daemon log in a collapsed <details>.
- the empty yellow bar was CSS `display:flex` beating the `hidden` attribute: fixed globally
  with `[hidden]{display:none!important}`.
- tests: test_system_token.py 14/14, test_plugin.js 33/33, test_update.js 21/21,
  test_control_socket.py 18/18, test_identity.py 18/18.

## NOTE for later
The per-connection registration API (add_connection/revoke_connection) still exists in the
daemon but nothing on the page uses it. If it stays unused, delete it in a later issue.
# 33 — Top bar tweaks + Docker label layout

## Request (4 small graphical changes)
1. Token and MCP address boxes are too small; make them slightly larger so the content is
   fully visible.
2. Swap them: the ADDRESS box comes first, then the TOKEN box.
3. The address box always shows 127.0.0.1: the daemon sends `http://<http_bind>:<port>/mcp`
   and http_bind is 127.0.0.1 in config.ini; app.js only swapped 0.0.0.0/[::] for the page's
   hostname. Fix the page regex to replace ANY host part with location.hostname.
4. In the settings panel the Docker/Podman checkbox sits ABOVE its label (the column flex of
   `.side-menu .set` applies to the checkbox label too). It must be to the LEFT of the text.

## Plan
- `plugin/index.html`: addrbox block moved above tokenbox block.
- `plugin/style.css`: tokenbox flex 0 1 18rem (min 12rem), addrbox flex 0 1 22rem (min 14rem);
  `.side-menu .docker-set .set` gets flex-direction: row, align-items: center.
- `plugin/app.js`: the mcp_url host swap regex now replaces any `http://<host>` host part.

## Done-Solved: HTML order swapped (addrbox first), tokenbox 18rem/addrbox 22rem, `.side-menu
.docker-set .set` row-flex, and the app.js host swap regex now covers any host incl. IPv6
brackets (`/^(https?:\/\/)(?:\[[^\]]*\]|[^:\/]+)/`). Verified with node on 127.0.0.1, 0.0.0.0,
[::1], [fe80::1]. Tests 41/41 and 15/15.

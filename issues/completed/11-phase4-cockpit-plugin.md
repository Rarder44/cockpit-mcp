# 11 — Phase 4: the Cockpit plugin

Status: **in progress**

## Goal
Proves R1 and R2: a page registered in the Cockpit dashboard showing the commands the model asked
for, their output, and the approvals.

## Shape
Vanilla JS, **no build step** — one `app.js` for the page, `manifest.json`, `index.html`, `style.css`.
No npm, no bundler, no CDN. Rationale: a Cockpit plugin that needs a build cannot be installed by
copying a directory, and phase 6 wants to install it by copying. This is also the style
`mcathereal/cockpit-ai-assistant` documents for itself.

- `cockpit.channel({payload:"stream", unix:"/run/cockpit-mcp/daemon.sock"})` — the same mechanism
  `cockpit-podman` uses for `podman.socket`.
- The socket path is a constant, because a plugin cannot discover its own install path
  (cockpit #12358) and cannot read the daemon's config.
- Listens for pushed events (`pending`, `resolved`) — **no polling**.
- Rows carry an id only; the output is fetched with `get` when a row is opened, so nothing large ever
  goes down the channel (cockpit #12580).
- A persistent mode banner, because with auto+admin the operator is the only safety net.

## Done when
The page loads, shows recent calls and pending approvals, and an approve/reject from the page
resolves a parked call. Cannot be fully verified without a Cockpit installation; verified as far as
the manifest, the protocol and a mocked `cockpit` object allow.

## How it was solved

`plugin/` is four files and no build step: `manifest.json`, `index.html`, `app.js`, `style.css`. A
Cockpit plugin that needs a bundler cannot be installed by copying a directory, and phase 6 wants to
install it by copying.

- `cockpit.channel({payload:"stream", unix:"/run/cockpit-mcp/daemon.sock"})`. The socket path is a
  constant because a plugin cannot discover its own install path (cockpit #12358).
- The channel is bidirectional, so the daemon pushes `pending`/`resolved` and the page never polls.
  `tests/test_plugin.js` asserts this by watching for unsolicited traffic.
- Rows carry ids; the output is fetched with `get` when a row is opened, so nothing large goes down
  the channel (cockpit #12580).
- The mode banner is sticky and never hidden, and `admin` + `auto` gets a red style saying nothing
  will stop it. With auto+admin the operator is the only safety net.

## Bugs the tests caught
1. **Dispatch order.** A `pending` event also carries `tier`, so testing for the status message first
   swallowed every approval and nothing ever appeared on screen. Event branches must come first.
2. My own test helper `clearSent()` kept one record by design, so the "no background traffic"
   assertion was off by one and failed on a page that was in fact correct.

## Integration proof
`tests/test_integration.py` starts the **real daemon** as a subprocess and plays both roles at once -
an MCP client over HTTP and the page over the unix socket. No mocks. 21 checks: approve runs the
command and the output reaches the model; reject blocks it and the operator's reason arrives
verbatim; the history keeps both decisions; a timeout refuses instead of running.

## Left for later
The page has not been rendered inside a real Cockpit - there is no Cockpit installation to test
against, so the manifest and the page logic are verified but the visual layout is not.

# 06 — Daemon self-install from the plugin

Status: **open, not started** — requirement captured, nothing implemented.

## What the user decided (after issue 05)

On the three risks raised:

- **Secrets in the audit log**: not a concern for him. Dropped.
- **Approval timeout**: fine, implementing a timeout is not a problem for him.
- **Exotic mounts, big output on the stream channel, the writable-exception edge**: deferred —
  "we'll see about it if problems appear".

On the **plugin + daemon split** (the compromise from `DESIGN-analysis.md` §3.1) he wants it hidden
behind a self-install pattern:

> The plugin installs the daemon. On first execution it checks whether it is installed and started,
> and if not it installs everything from a script.

## What that means concretely

- The Cockpit page is browser JS and cannot install anything by itself. It must call
  `cockpit.spawn([...], { superuser: "try" })` to run a shipped install script as root.
- The plugin must ship that script. Constraint already known: a plugin cannot discover its own
  install path at runtime (cockpit #12358), so the script location has to be a constant, or the
  plugin has to locate itself via a documented layout.
- Flow on page load: probe the daemon (unix socket `/run/cockpit-mcp/daemon.sock` or `systemctl
  is-active`) → if absent or not running, offer/run the install script → then connect.
- Install script responsibilities: install bubblewrap, create the systemd unit, create the config,
  create the runtime dir and socket, start the service.

## Open questions before implementing

1. Install **silently** or show a confirmation dialog first? Installing a systemd service as root
   from a page load argues for an explicit prompt.
2. Where does the install script live, given #12358?
3. Does the daemon start on demand (socket activation) or always-on as a service?
4. What if `apk`/`dnf`/`apt` is unavailable or offline — fail with a clear message in the page?

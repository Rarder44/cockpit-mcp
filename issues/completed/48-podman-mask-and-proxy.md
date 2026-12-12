# 48 — podman paths: per-entry masking + read-only proxy for the service socket

## Problem (measured live, 2026-12-12)
With the checkbox ON, /run/podman is exposed as-is. On the live host that directory contains
`nv-proxy.sock` — traced to `netavark-dhcp-proxy.socket`, a systemd-owned socket (root:root 0660)
from podman's networking backend. It speaks a private protocol, NOT HTTP: no request line to
parse, so an HTTP proxy cannot filter it. The sandbox (root) can connect to it. Podman itself is
not installed; only this networking socket was there — which is exactly why "expose the directory
raw" is wrong: it hands over whatever squats in there.

## Design (operator approved both parts)
1. **Per-entry masking when the checkbox is on.** /run/podman is no longer exposed as a whole:
   every entry inside is masked (tmpfs for dirs, /dev/null for files/sockets — the proven tricks).
   The ONE exception is a real podman service socket (`podman.sock`): it gets the read-only proxy
   (part 2), or the /dev/null mask if the proxy is not running (fail-closed, like Docker).
   Rootless podman dirs (/run/user/*/podman) stay punched whole when on: per-user services are
   out of scope for the proxy. Checkbox OFF: unchanged (whole-dir punch).
2. **podman-ro proxy.** Podman's service API is HTTP (like Docker's), so the existing Proxy
   generalises: Proxy(path, target, allowed, name). A second listener
   /run/cockpit-mcp/podman-ro.sock targets /run/podman/podman.sock with a podman allowlist
   (containers/json, .../json|inspect|logs|stats|top, images/json, pods, networks, events,
   version, info, _ping; GET/HEAD only). Started only when the service socket exists; the
   daemon must be restarted after installing podman for it to appear (documented).

## Steps
1. [x] issue written
2. [x] docker_ro_proxy.py: Proxy(path, target, allowed, name); serve_podman(); podman allowlist
3. [x] sandbox.py: _podman_masks() for the ON state (per-entry, proxy exception, rootless punched)
4. [x] main.py: start the podman proxy (non-fatal; None when no service socket exists)
5. [x] tests: 19 proxy checks vs fake services (podman relay/403/cross-API write refusal);
      test_sandbox argv checks (nv-proxy masked, podman.sock fail-closed mask, proxy bind when
      the proxy runs) - green locally and on the target
6. [x] docs: README, 02-STRUCTURE
7. [x] commit+push (059129b, v38), operator updated, live verified on v41: /run/podman empty
      inside the read_only sandbox, nv-proxy.sock masked/absent (call 252).

## Test note
A docker READ path (GET /v1.51/containers/json) is intentionally NOT refused on the podman
proxy: the podman allowlist makes the version prefix and libpod/ optional, so it matches. It
can only ever reach the podman service, which 404s it. The filter exists for writes.
# 44 — Read-only Docker exposure for the sandbox

## Goal
When the operator enables the container-socket checkbox, sandboxed commands should be able to
*see* Docker (ps, images, logs, inspect, events) but not *change* it (no start/stop/exec/rm/run).
The checkbox currently exposes the real socket: full control. On a production host that is too much.

## Design (agreed with operator, option B from the analysis)
A tiny **read-only proxy socket** owned by the daemon:

- `daemon/docker_ro_proxy.py`: unix-socket listener (default
  `/run/cockpit-mcp/docker-ro.sock`, derived from the dirname of `socket_path`) that relays to the
  real `/run/docker.sock` ONLY requests that are GET/HEAD and whose path matches a small allowlist
  (`/v1.x/containers/json`, `.../containers/<id>/json|logs|stats|top|archive`, `/v1.x/images/json`,
  `networks`, `volumes`, `info`, `version`, `events`, `ping`, `_ping`, `system/df`).
  Everything else gets `403` from the proxy and never reaches dockerd.
- **One request per connection, strictly.** Read exactly up to `\r\n\r\n`, forward those exact
  bytes, then shutdown the client→server direction; leftover pipelined bytes are dropped, never
  forwarded. This kills request smuggling (the only way a "read-only" filter could be bypassed).
  Responses stream back raw, so `logs`/`events`/`stats` work. The client must use `Connection:
  close` semantics — the docker CLI reconnects per operation anyway.
- `daemon/main.py`: start the proxy thread at daemon start (cheap, always on).
- `daemon/sandbox.py`: when `expose_container_sockets` is on AND the proxy socket file exists,
  bind the PROXY over the sandbox's `/run/docker.sock` (`--dev-bind`), instead of leaving the real
  socket visible. Off → the existing /dev/null mask. Podman handling unchanged.
- No config key for the allowlist: constants at the top of the module (project style). Socket
  mode 0666 so the user tier (uid 1000) can connect too.

## What read-only does NOT protect (accepted)
GET `/containers/<id>/archive` can read files inside containers — host root can read the overlay
dirs anyway, so no privilege gain. Documented in README.

## Tests
- `tests/test_docker_ro_proxy.py` (local, no root, no docker): fake dockerd unix socket; assert
  GET allowlisted paths are relayed, POST/DELETE get 403 and never reach the fake, a pipelined
  smuggled second request is dropped, streaming response passes through.
- Live verification on the host after deploy (checkbox on): `docker ps` works through the proxy;
  `docker exec nosuchcontainer x` is refused by the proxy (403), not by dockerd.

## Steps
1. [x] issue written
2. [x] daemon/docker_ro_proxy.py
3. [x] main.py start + sandbox.py bind (fail-closed: proxy dead -> mask, never the real socket)
4. [x] tests/test_docker_ro_proxy.py: 12 passed locally; test_sandbox.py updated for the new
      expose semantics: 24 passed / 0 failed / 1 skipped on the target as root
5. [x] docs: README, 02-STRUCTURE, 05-RUN-AND-TEST
6. [ ] commit+push, operator updates, live verify

## Resolution notes
One real bug found while testing: the first version shut down the client connection's write side
after forwarding, which killed the proxy->client direction too (empty responses). The
anti-smuggling property does not need any shutdown: only the bytes parsed up to the blank line are
forwarded and the proxy never reads from the client again, so pipelined bytes simply are never
relayed. The smuggling test (GET + pipelined POST in one write) passes.

Live verification pending the next host update: checkbox on -> `docker ps` works through the
proxy, `docker exec nosuchcontainer x` refused with 403 by the proxy (not by dockerd).
## Follow-up (same day): the v30 release shipped without docker_ro_proxy.py
tools/generate_install.sh has an explicit file list; the new module was not added to it, so the
first release containing the proxy (v30) produced a zip missing daemon/docker_ro_proxy.py. The
update installed it, the daemon died with an ImportError at startup, and the page fell back to
its "Install the daemon" banner. Fixed: the module is in the list, and test_generate_install.sh
now fails if ANY daemon/*.py of the repo is missing from the zip (the old check only looked at
main.py and control.py, which is how this slipped through). Also a comment in config-DEFAULT.ini
about the second socket in the run dir - which doubles as the shipped-file change CI's skip logic
needs to publish the fix (it only counts plugin/, daemon/, config-DEFAULT.ini).

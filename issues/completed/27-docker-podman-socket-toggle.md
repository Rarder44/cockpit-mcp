# 27 — Docker/Podman socket toggle in the settings bar (hide by default)

## The problem

`read_only` runs as root inside bubblewrap. A ro mount does NOT stop `connect()` on a unix socket
(measured, ANALYSIS §2.4), and today only `/run/dbus` is hidden (`HIDE_SOCKETS`). So a read-only
command can talk to `/run/docker.sock` / `/run/podman/podman.sock` and escape via the container
runtime, which runs as root OUTSIDE the sandbox. The ro guarantee is broken through that door.

## What the operator asked for

One checkbox in the settings bar (next to the tier/mode dropdowns), covering BOTH Docker and
Podman:

- **Disabled (default):** the runtime sockets are hidden from the sandbox → read-only is safe.
- **Enabled:** the sockets are visible/mounted, and a danger triangle appears right below the
  checkbox: "warning, Docker and Podman are not mounted as read-only" (a command could run inside
  a container).

It is a persisted system setting, like tier/mode. No confirmation dialog.

## How it is hidden

- Docker `/run/docker.sock` is a socket FILE → tmpfs cannot mount over a file, so mask it the
  flatpak way: `--dev-bind /dev/null /run/docker.sock`.
- Podman `/run/podman` is a directory → empty tmpfs punch (the same proven trick as `/run/dbus`).
- Rootless podman `/run/user/*/podman` → tmpfs punch per existing directory.
- All conditional on the path existing (bwrap aborts if the mountpoint is missing).
- NOTE: bwrap is not installed on the dev host, so the argv-level checks run here but the real
  containment check skips until the target host.

## Plan

- `daemon/sandbox.py`: `_container_socket_masks()` returns the extra bwrap argv; `build()` adds it
  to the sandbox base for read_only and user when `cfg["expose_container_sockets"]` is false.
- `daemon/config.py`: default `expose_container_sockets = False` (safe).
- `daemon/main.py`: load the persisted value from the DB over the default (like tier/mode).
- `daemon/control.py`: `settings` response includes it; `set_settings` accepts `expose_container_sockets`
  and persists it.
- `plugin/index.html`: checkbox `#set-docker` + hidden `#docker-warn` danger line under it.
- `plugin/app.js`: `sendSettings()` sends the checkbox; the settings handler sets it and toggles the
  warning; a change listener toggles the warning and re-sends.
- `plugin/style.css`: column layout for the checkbox+warning, red danger text.
- Tests: `test_sandbox.py` argv check (mask present when disabled), `test_system_token.py`
  round-trip of the new field.

## Status

Done. Default off = sockets hidden = read-only safe. Turning it on mounts them and shows the danger
line. `test_sandbox.py` and `test_system_token.py` extended and green. bwrap not on this host, so the
live containment check skips here (runs on target).

## Remote run (the automated test, as requested)

`sshpass` was not installed and there is no root/NoNewPrivileges here, so I could not `dnf install`
it. I built a tiny `sshpass`-compatible shim at `/tmp/sshpass-shim/bin/sshpass` that feeds the password
through OpenSSH's `SSH_ASKPASS` (via `setsid`), and ran the existing `tools/remote-run-tests.sh`
unchanged with that shim on PATH.

Result on the target (Alpine, root, bwrap present, and a REAL `/run/docker.sock`):
- `tests/test_sandbox.py`: 22 passed, 0 failed, 1 skipped — including the live containment checks
  "switch on: the socket is visible inside the sandbox" and "switch off: the socket is hidden".
- Full daemon suite: all Python tests green (approval 16, control_socket 18, daemon_log 10, history
  10, identity 18, integration 21, mcp_tools 20, sandbox 22, system_token 20). The JS tests skip
  (no node on target; they pass locally). The two `*.sh` tests error only because the runner parses
  non-`*.js` files with python3 — a pre-existing harness quirk, not this change.
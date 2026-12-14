# 63 — Rootless /run/user sockets reachable from the sandbox (punch every user runtime dir)

## Found while analysing the issue 61 real-host results

`_punches()` in sandbox.py punches only `/run/user/<daemon euid>` (root → `/run/user/0`) plus
the podman glob. A **rootless Docker socket lives at `/run/user/<uid>/docker.sock`** — not
covered. Sandbox root keeps CAP_DAC_OVERRIDE (needed for reads), can traverse other users'
runtime dirs, and connect() on a unix socket is not a file write (the issue 45 lesson), so the
socket is reachable.

## Measured (target, fake listening socket at /run/user/1000/fake.sock)

```
--- /run/user before:  (none)
--- from the read_only sandbox:
VISIBLE
CONNECT-OK            ← the gap is real: visible AND connectable
```

Also established while designing the fix (the user tier runs bwrap as a non-root uid in a user
ns — mounting tmpfs over another user's 700 dir could fail and break the tier):

```
--- read_only tier (root) punching both 700 dirs:            RBWRAP-OK
--- user tier (setpriv 65534 + bwrap, userns path) same:     URBWRAP-OK  rc=0
```

So punching every `/run/user/*` dir is safe in BOTH tiers. NOTE: the existing
`/run/user/<euid>` punch had never actually been exercised — neither `/run/user` nor
`/run/cockpit-mcp` existed on the test target (the issue 45 test skips there).

## Fix

`_punches()`: `glob("/run/user/*")` instead of the single daemon-uid dir. The per-user podman
glob in `_podman_masks()` becomes redundant (the whole parent dir is punched after it) but stays
— harmless, shadowed, and it documents the podman policy on its own.

## Tests

test_sandbox.py: new section — create `/run/user/<test uid>` (700) with a marker file inside,
build the read_only argv, the punch is present, and inside the sandbox the marker is gone.
Run as root on the target (remote-run-tests.sh).

## Status

- [x] gap measured (above)
- [x] fix implemented
- [x] test added and run on the target
- [x] docs updated
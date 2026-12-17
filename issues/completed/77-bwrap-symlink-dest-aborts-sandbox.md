# 77 — bwrap aborts every sandboxed command: "Can't mount on symlink destination /run/docker.sock"

## Problem (reported by the operator, tested on a server WITHOUT docker)
Every command (even `true`) failed with:

    [stderr]
    bwrap: Can't mount on symlink destination /run/docker.sock

## Root cause (confirmed on the test container, 2026-12-16)
`_container_socket_masks()` in daemon/sandbox.py guards the docker mask with
`os.path.exists("/run/docker.sock")` — but `os.path.exists()` FOLLOWS symlinks. On the
reported server /run/docker.sock exists as a SYMLINK to an existing target (some
compatibility leftover; docker itself is not installed), so the guard passes and the
argv got `--dev-bind /dev/null /run/docker.sock`.

bwrap lstat()s the mount destination and REFUSES a symlink there, aborting the whole
sandbox before the command runs — measured on the test container:
`bwrap --dev-bind /dev/null <symlink> -- true` exits 1 with exactly that message.
Since the mask is part of every read_only/user argv, every command died with that
stderr. (A BROKEN symlink would not trigger this: os.path.exists() returns False and
the mask is skipped — but a symlink to an existing target is also the DANGEROUS case:
without a working mask the sandbox could reach the real socket through the symlink.)

Same class of bug elsewhere in the mask builders: a symlink entry inside /run/podman
(or a symlinked /run/podman dir itself) would abort the sandbox the same way when the
checkbox is on (`_podman_masks`), and the expose branch binds the ro proxy over
DOCKER_SOCK, which would hit the same bwrap refusal.

## Solution
A `_mask_dest(path)` helper in sandbox.py: when the destination is a symlink, mount over
its REAL path instead (the sandbox ro-binds / in full, so the target is visible inside
too, and connect() through the original symlink still lands on the mask). A broken
symlink resolves to None -> the mask is skipped (nothing to hide: connect() through it
fails with ENOENT anyway). Applied to:
- `_container_socket_masks()`: the docker mask (off state), the /run/podman dir and the
  /run/user/*/podman dirs (all via _mask_dest)
- `_podman_masks()`: every per-entry mask (off never reaches it; on state) — a broken
  symlink entry is skipped
- the expose branch of `build()`: the ro-proxy/mask bind over DOCKER_SOCK resolves too

Trade-off (by design): masking the real path also covers the target itself — that IS the
point (the target is the runtime socket); a compatibility symlink pointing at some
unrelated file would hide that file inside the sandbox too, which is the fail-closed side.

## Verification
- tests/test_sandbox.py (remote container, as root): 43 passed, 0 failed, 2 skipped.
  New checks: symlinked docker sock masked at the real path, broken symlink skipped,
  symlinked podman entry never used as a dest.
- Live probe on the container (symlink /run/docker.sock -> /etc/hostname, removed after):
  read_only/user tiers with the checkbox off AND on all exit 0 on `true` (before the fix
  every one of them aborted), and `test -S /run/docker.sock` inside the sandbox fails —
  the symlinked socket is really hidden. PROBE PASS.

## Steps
1. [x] issue written
2. [x] sandbox.py: _mask_dest() + use it for DOCKER_SOCK (both branches) and podman entries
3. [x] tests/test_sandbox.py: symlinked docker sock masked at the real path; broken sock skipped;
       symlinked podman entry never used as a dest
4. [x] remote test suite + live symlink probe: green
5. [x] closed

# 66 — devices under the writable paths: the create filter must allow them

## Context

Issue 64 refuses `HostConfig.Devices` outright (device mapping = host access). The operator needs
a GPU node passed into a container (`--device /dev/nvidia0`, compose `devices:`), which used to
work at the unlocked tier. Their workaround — bind-mounting the device node instead — cannot work
regardless of the filter: docker's default device cgroup whitelists only a few standard devices,
so a bind-mounted `/dev/nvidia0` node is present in the container but `open()` on it is EPERM.
`--device` is the correct mechanism (it adds the cgroup allow rule); the filter must allow it
under the same condition as binds.

Operator's rule (their words): "if a device is requested that is inside the writable path, it
should be able to be connected" — the SAME allowlist check as bind sources.

## Implementation

- `check_create`: the Devices branch becomes a path check instead of a blanket refuse — each
  entry's `PathOnHost` must be an absolute path under one of the writable paths (`_bind_ok`,
  same realpath/boundary-safe rule; a directory like `/dev/dri` counts, so a whole subtree is
  allowed by listing its parent). Missing/non-absolute PathOnHost → refuse (devices have no
  named-volume semantics). Entry not a JSON object → refuse.
- Gear hint + create hint: "bind-mount" wording extended to "or pass through as a device".
- Docs: 02-STRUCTURE (docker_ro_proxy line), README (writable_paths line).

## Open question for the operator (not blocking)

If their compose uses the newer GPU-reservation syntax (`deploy.resources.reservations.devices`
/ `--gpus`), the create body carries `HostConfig.DeviceRequests` instead — a different field the
filter does NOT check today (it would already pass). If they hit that syntax, tell us and we
decide whether DeviceRequests is allowed (it asks the runtime for a GPU; no path to check).

## Tests

test_container_filter.py: device under the root allowed, outside refused, directory device
allowed under its parent, missing PathOnHost refused, non-object entry refused. Full remote run.

## Status

- [x] issue written
- [ ] code + tests + docs
## Resolution (2026-12-14)

Implemented as specified: the Devices branch of check_create() is now a path check — each
entry's PathOnHost must be absolute and under one of the writable paths (_bind_ok, the same
realpath/boundary-safe rule as binds; a directory such as /dev/dri counts, so listing the parent
unlocks the subtree). Missing PathOnHost / non-object entry / outside the list → refuse with the
standard message. Gear + create hints updated ("or pass a device through from under them").
Tests: 5 new checks (101 total in test_container_filter); full suite as root on the target:
384 passed, 0 failed.

Why the operator's bind experiment failed (explained in the reply): docker's default device
cgroup whitelists only a few standard devices, so a bind-mounted device node is present in the
container but open() EPERMs — --device (this field) is the only mechanism that works, which is
exactly what the filter now allows under the writable paths.

# 64 — Create-time bind filter: containers may bind-mount only the writable paths (issue 62 folded in)

## Context

Issue 61/62 thread: with the create privilege ON, `docker run -v <any host path>:/w …` writes the
host filesystem — dockerd (root, host ns) makes the mount, the sandbox's ro view has no say.
The operator's decision (2026-12-14): keep container creation, but a container may only
bind-mount folders the model may already write — the SAME list the gear window edits
(`writable_paths`, issue 60). That list is dual-purpose now:

1. sandbox rw binds on top of the read-only root (issue 60, unchanged);
2. the allowlist of host paths a NEW container may bind-mount (this issue).

Operator's answers to the design questions:

- Subfolders allowed: if /tmp is allowed, the model may create subfolders of it (via an allowed
  bind, docker creates the missing tail) and mount one of them. Boundary-safe matching.
- Empty/missing list: no host-path binds at all, but bind-free containers are still creatable
  ("it can create them quite happily").
- Named volumes: allowed, absolutely (docker's own storage, not a host path).
- "Everything it could create with a container, without physical access to the folders unless
  expressly specified" → refuse the create when the body asks for anything that reaches the host
  outside the allowlist: privileged, cap-add, device mapping, pid/net/ipc/uts = host,
  security-opt, sysctls, non-default runtime, volumes-from a container NOT created through this
  proxy. Port publishing etc. stay allowed (the testing use case).
- Refuse, don't strip: 403 with the reason (the model sees it, the daemon log shows it).
- Existing containers are unaffected: their mounts already happened; per-container decisions
  (hidden/read/rw) keep governing them.
- "/" in writable_paths stays accepted (issue 60 decision) → everything bindable. Their call.

## Implementation

- `ContainerFilter.__init__(..., bind_roots=None)`: the allowlist (host paths).
- `ContainerFilter.check_create(body)`: parse the create JSON (sentinel → refuse on garbage),
  inspect HostConfig; returns None when the container may be created, else the refusal reason.
  - Binds: "src:dst[:opts]" — src not starting with "/" is a named volume (docker resolves it
    in its own storage) → allow; absolute src → `_bind_ok()`.
  - Mounts: Type "bind" → Source checked like Binds; "volume"/"tmpfs" → allow; unknown Type →
    refuse (fail closed).
  - VolumesFrom: each ref (name[:mode]) must resolve to a container in `created_ids` — its
    mounts were vetted at create time; anything else refused.
  - The escape-hatch fields above → refuse with a specific message.
- `_bind_ok(src)`: `os.path.realpath(src)` under `os.path.realpath(root)` of any allowlist root
  (boundary-safe: equal, or starts with root+"/"; root "/" allows everything). realpath resolves
  symlinks in the existing part, so a symlink under an allowed path pointing outside is caught,
  and a not-yet-existing subfolder resolves through its existing ancestors.
- `Proxy._handle_inner`: after the body is read, when `buf_kind == "created"` run
  `check_create(body)`; on refusal print the reason to stderr (the page's daemon log) and answer
  403 with a docker-style `{"message": ...}` — nothing is forwarded.
- Wiring: `apply_policy(policy, bind_roots=None)` (main.py startup, set_container_policy, and
  set_settings re-applies the saved policy when writable_paths changes); `sock_for` passes
  `bind_roots=cfg["writable_paths"]` to the per-connection filters.

## UI (issue 62 folded in — the wording depends on this feature)

- Gear window hint: the list also gates what new containers may bind-mount.
- Create checkbox hint + danger line: with the filter, create ON no longer means "the whole host
  filesystem is writable" — it means containers may bind-mount the writable paths only. Wording:
  danger line keeps the existing-containers part; add to the create hint that new containers can
  bind-mount only the writable paths (settings → filesystem gear).

## Tests

- tests/test_container_filter.py: new section for check_create (binds allowed/denied, subfolder,
  named volume, bind-free, symlink escape, each escape hatch refused, volumes-from created vs
  foreign, garbage body). Binds checks are pure string work; volumes-from uses the fake dockerd.
- Run the filter + proxy tests locally; full remote run before push.

## Status

- [x] operator answered the design questions (above)
- [ ] code + tests + UI + docs
## Resolution (2026-12-14)

Implemented as designed. `ContainerFilter.check_create()` inspects the create body after the
proxy has read it: binds (Binds + Mounts type=bind) are allowed only under `bind_roots` (the
gear's writable-paths list, realpath'd both sides, boundary-safe, subfolders included), named
volumes and tmpfs pass, and the escape-hatch set (privileged, cap-add, devices, pid/net/ipc/uts=
host, security-opt, sysctls, non-default runtime, volumes-from a container this proxy did not
create) is refused with a specific message. Refusal = 403 docker-style body + a stderr log line
(the page's daemon log shows it); nothing is forwarded. An empty create body skips the check
(there is nothing to inspect; dockerd rejects it - and the CLI-less test clients send that).

Wiring: `apply_policy(policy, bind_roots)` (main.py startup, set_container_policy, and
set_settings re-applies the saved policy when the gear list changes + `close_all_connections()`
drops the per-connection proxies that carry their own copy); `sock_for` passes
`cfg["writable_paths"]` to the per-connection filters.

UI (issue 62 folded in): the gear hint and the create checkbox hint now say the writable paths
are also the only host folders a created container may bind-mount.

Tests: 31 new checks in test_container_filter.py (96 total, local), the smuggling probe in
test_docker_ro_proxy.py moved to images/create (a create body is now inspected; 46 total),
test_control_socket 18, test_plugin 94, test_writable_paths 15. Full suite as root on the
target: 379 passed, 0 failed (with the issue 65 runner fixes).

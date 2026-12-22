# 46 — containerd socket is not masked; user tier relies on --clear-groups

## Observation (live, 2026-12-12, read_only tier)
`/run/containerd/containerd.sock` (srw-rw---- root:root) is CONNECTABLE from inside the sandbox:
the sandbox runs as real root, so the 0660 permissions do not protect it. `ctr` is installed on
the host, and from inside the sandbox it lists the moby namespaces (`ctr version`, `ctr
namespaces list` — harmless reads, nothing created). dockerd runs on this containerd
(`--containerd=/run/containerd/containerd.sock`), so full containerd access means spawning
containers and mounting their filesystems: strictly worse than the Docker API.

The issue-27 mask list covers /run/docker.sock and the podman paths only. containerd was missed.

Second finding: the host's standard user (uid 1000, the user tier's uid) is a member of the
`docker` group (989) on
this host. The user tier is safe ONLY because the recipe passes `setpriv --clear-groups` — without
it, sandbox uid 1000 would own docker.sock access outright.

## Fix
- sandbox.py: CONTAINERD_SOCK constant; mask it with the /dev/null bind in the sandbox tiers in
  BOTH checkbox states. Rationale: there is no read-only proxy for containerd (its API is not
  filterable the way Docker's HTTP API is), and exposing full containerd even when the operator
  enabled "containers" would be more dangerous than the filtered Docker proxy. If the operator
  ever wants it, that is a new explicit option, not this bug's scope.
- tests: argv check (mask present when the socket exists) + live connect refusal in read_only,
  and a user-tier check that docker.sock is unreachable there too (guards --clear-groups).

## Steps
1. [x] issue written
2. [x] sandbox.py: CONTAINERD_SOCK + always-mask (both checkbox states)
3. [x] tests/test_sandbox.py: argv mask in both states, live test -S refusal in read_only,
      user-tier docker.sock connect check guarding --clear-groups (24 passed on the target;
      containerd sections skip there: no containerd installed)
4. [x] docs: README
5. [ ] commit+push, operator updates, live verify: test -S containerd.sock false inside,
      user-tier connect to docker.sock refused
## Superseded in part by issue 49
The single-file mask left the shim sockets under /run/containerd/s/ reachable from the sandbox
(measured: connect YES). Issue 49 punches the whole directory instead.

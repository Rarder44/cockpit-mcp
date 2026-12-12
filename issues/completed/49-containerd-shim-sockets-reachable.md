# 49 — the containerd directory must be punched whole: shim sockets are reachable

## Observation (live, 2026-12-12, read_only tier)
Issue 46 masked only `/run/containerd/containerd.sock`. But /run/containerd holds much more:

    srw-rw----  containerd.sock.ttrpc
    drwx------  io.containerd.grpc.v1.cri
    drwx--x--x  io.containerd.runtime.v2.task
    drwx------  io.containerd.sandbox.controller.v1.shim
    drwx------  s/            <- per-container SHIM task sockets (ttrpc)

Measured from inside the read_only sandbox (as root, which traverses even drwx------ root dirs):
`test -S /run/containerd/s/<hash>` TRUE, and a bare `connect()` to one **succeeded**. A shim
socket controls its container (task operations) — this is a container-control path that bypasses
both the Docker proxy and the containerd.sock mask.

## Fix
read_only tier: replace the single-file containerd mask with a whole-directory tmpfs punch of
/run/containerd (the proven mechanism; no exceptions needed — there is no proxy for containerd).
The user tier needs nothing: its uid cannot traverse drwx------ root dirs or connect to root:root
sockets (permissions alone close it; the bind-style mask failed under its user namespace anyway —
issue 48 follow-up 1).

## Steps
1. [x] issue written
2. [x] sandbox.py: CONTAINERD_DIR punch replaces the single-file mask (read_only)
3. [x] tests: argv check (tmpfs in both states) + live check (directory empty inside read_only);
      30 passed / 0 failed on the target
4. [x] docs: README, 02-STRUCTURE, supersession note in issue 46 (moved to completed)
5. [x] commit+push (e15b2be, v39), operator updated, live verified on v41: /run/containerd
      empty inside the sandbox, 0 shim sockets visible (call 252).
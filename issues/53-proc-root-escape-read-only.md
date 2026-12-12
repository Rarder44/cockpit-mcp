# 53 — read_only escapes the sandbox through /proc/<pid>/root (CRITICAL)

## Found live, 2026-12-12, by the operator's own adversarial test
The operator enabled the Docker/Podman checkbox with NO privileges given (create off, all
containers hidden) and asked the model to probe. The proxy/filter layer held (see the report in
the session), but the read_only sandbox itself has a hole that bypasses ALL of it:

    the sandbox runs as real root (uid 0, no user namespace) and host /proc is ro-bound
    (--ro-bind /proc /proc, the "ps stays truthful" choice). /proc/<host-pid>/root is a
    symlink into that process's mount namespace, and same-uid root may traverse it.

Measured from inside a read_only call (call ids in the session log):

1. CONNECT to /proc/1/root/run/docker.sock -> the REAL dockerd socket. GET
   /v1.57/containers/json?all=1 answered 200 with the full container list (21 containers).
   Every proxy, mask and filter (issues 27/44/45/46/48/49/52) is bypassed: the model can
   start/stop/exec/remove ANY container, create, pull — full control.
2. WRITE escape: `echo probe > /proc/1/root/var/tmp/...` SUCCEEDED (file created on the host,
   removed again). The ro-bind containment ("writes fail with EROFS from the kernel") does not
   apply through this path: the host view reached via /proc is the READ-WRITE one. read_only is
   therefore not read-only against a model that thinks to try this.
3. /proc/1/root/run/cockpit-mcp/ shows daemon.sock and docker-ro.sock: the daemon's control
   socket (approve/reject/delete/history, NO authentication) is reachable too — the issue 45
   punch is bypassed the same way.
4. The same path reaches everything else on the host: /proc/1/root/etc/shadow, /proc/1/root/var/
   lib/docker, ... (reading those is by-design allowed anyway; the point is it is ALL rw).

Any host pid works, not just 1: `ls -d /proc/[0-9]*/root | wc -l` -> 533 on the test host.

## Who is affected
- read_only: YES (runs as real root; traversal of root-owned /proc/<pid>/root is allowed).
- user: NO, measured reasoning: it runs as the dedicated cockpit-mcp account with --clear-groups;
  /proc/<pid>/root of a root-owned process fails the ptrace access check. It would only matter
  if a host process ran as the sandbox account's uid — none does (checked: 486 root + a handful
  of service accounts).
- admin: by definition no containment.

## Why the past measurements missed it
They tested the KNOWN socket paths (/run/docker.sock, /run/podman, /run/containerd, the control
dir) and /proc/sys writes. /proc/<pid>/root is a different vector: same socket, different path,
and it also turns every read-only path into a read-write one.

## Fix options (operator decides — this is a design trade-off, not a one-liner)
A. Fresh procfs instead of the ro-bound host /proc: `--proc /proc` (with --unshare-pid the
   sandbox sees only ITS processes, so there is no /proc/<pid>/root to traverse), plus
   `--ro-bind /proc/sys /proc/sys` on top to keep the measured /proc/sys write hole closed.
   COST: the model no longer sees host processes in ps — the "exact view" property of
   issues 03/07 is given up. That property was chosen so the model could not run hidden;
   note the sandbox's own processes are still visible from the HOST side either way.
B. Keep host /proc visible and mask the dangerous entries (/proc/<pid>/root, cwd, exe, fd for
   every pid): 500+ pids x several mounts, and new processes appear after the sandbox starts.
   Fragile and slow. NOT recommended.
C. Run read_only in a user namespace (root inside, unprivileged outside): traversal denied, but
   "reads anything on the host" (root-only files) breaks. Big design change. NOT recommended.

Recommendation: A. It closes read+write+socket escape with two bwrap arguments; the cost is
only the host-process view inside the sandbox.

## Related, NOT this issue (by-design, reported to the operator separately)
- The API layer is container-scoped only: info/images/networks/volumes/system-df/events pass
  through and leak counts, image names, compose network names. events was an explicit operator
  decision. Filesystem reads (/var/lib/docker, the daemon log at 0644, ps) see everything by
  design ("read anything on the host"); if container secrecy must hold against the model, that
  design property is the real gap — a product decision, not a bug.

## Steps
1. [x] issue written with the live findings
2. [ ] operator picks a fix option (A/B/C)
3. [ ] implement + measure (tools/sandbox-test.sh gains a /proc/<pid>/root probe: connect AND
       write attempts through it must fail)
4. [ ] live verify on the host, then complete
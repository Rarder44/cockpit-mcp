# Roadmap

What is being built: a **Cockpit plugin** that registers a page in the dashboard, backed by a
host-side **daemon that acts as an MCP server**. A language model on a third-party machine connects
to it and runs commands on the host, under a privilege tier and an execution mode the operator
chooses. Every command and its output is visible on the page.

Requirements R1–R8 are in `DESIGN-analysis.md` §1. Existing projects and why none of them fit are
in `RESEARCH-existing-projects.md`. What was measured on real hardware is in
`ANALYSIS-sandbox-and-transport.md`.

## Facts that are already settled (measured, not assumed)

- The MCP server **cannot** live in the plugin: Cockpit has no server-side extension point and a
  browser tab cannot accept an inbound connection. Hence plugin + daemon.
- Page ↔ daemon goes over a cockpit `stream` channel to a **unix socket** (bidirectional, so push,
  no polling). `cockpit-podman` does the same thing with `podman.socket`.
- The read-only tier is a **bwrap bind-mount sandbox running as root**:
  `--ro-bind / / --ro-bind /proc /proc --dev /dev --tmpfs /tmp`. Writes fail with `EROFS` from the
  kernel; reads of anything on the host still work; host processes stay visible.
- `--proc /proc` (a fresh procfs) is **unsafe** as root: it allows writing `/proc/sys` on the real
  host. `--ro-bind /proc /proc` is the fix, verified.
- A read-only mount does **not** block `connect()` on a unix socket, so D-Bus must be hidden with a
  `--tmpfs` punch over `/run/dbus` — and that punch must be **conditional**, because bwrap aborts if
  the mountpoint does not exist.
- `CAP_KILL` can be dropped without losing read access, so "read-only" can mean genuinely
  cannot-write **and** cannot-signal.

## Phase 0 — decisions that block coding

Not guesses; each one changes the code. See `ANALYSIS-sandbox-and-transport.md` §5.

All five answered by the operator ("use the defaults"), so nothing blocks coding any more:

1. Writable paths: **`/tmp` only** for now.
2. Transport: **Streamable HTTP on a port**, localhost-bound.
3. Approval: **one blocking call with a timeout**.
4. Target: **Fedora + Debian/Ubuntu, Cockpit >= 265**.
5. Dependencies: **`bubblewrap` yes** (it is the containment mechanism), `libcap-utils` yes for the
   `CAP_KILL` drop. The daemon itself stays **stdlib-only Python** — no MCP library; see
   `requirements.txt` for why that is a decision and not laziness.

## Phase 1 — daemon skeleton (proves R3 + R4) — **DONE**

Smallest thing an external MCP client can talk to.

- systemd service, listens on the chosen transport, speaks MCP.
- SQLite history: one row per call — id, connection, tier, mode, argv, cwd, decision, exit code,
  duration, output (size-capped).
- One tool: `run_command(argv, cwd)`, executed **unsandboxed** for now.
- Local control API on the unix socket.
- Done when: MCP inspector or Claude Code connects, lists the tool, runs `ls`, and the row appears
  in the database.

## Phase 2 — the sandbox tiers (the riskiest assumption, so earliest real test) — **DONE**

- One executor that builds the bwrap argv from a tier definition, with the conditional punches.
- Three tiers: read-only (root, sandboxed, `CAP_KILL` dropped), user (own uid, home writable),
  admin (unsandboxed).
- Resource limits on every tier (`RuntimeMaxSec`, `MemoryMax`, `CPUQuota`, `TasksMax`) — this is
  availability insurance, not trust.
- Done when: `tools/sandbox-test.sh` passes as root against the tier definitions, and a write
  attempt under the read-only tier fails in `/etc`, `/proc/sys` and `/dev`.

## Phase 3 — approval queue and execution modes (R6, R7) — **DONE**

- Per connection: `{tier, mode}` where mode is `auto` or `approval`. All six combinations are legal
  by operator decision; auto is not restricted by policy.
- Parked approvals in a persisted queue, surviving a closed browser. Resolve → run, or reject →
  structured error to the model with an optional typed reason.
- Configurable park timeout; on expiry return "not approved (timeout)".
- Guard against duplicate parallel prompts for the same call.
- Done when: an approval appears in the daemon's queue, is rejected with a reason, and the model
  receives that reason verbatim.

## Phase 4 — the Cockpit plugin (R1, R2) — **DONE**

- Menu entry + page. `cockpit.channel({payload:"stream", unix:".../daemon.sock"})`.
- Live list of commands received and executed; approve/reject with a reason box; history search.
- Push events from the daemon, **no polling**. Never push raw command output down the channel —
  push an id and fetch the body (cockpit #12580: chatty stream channels can hang).
- A persistent mode banner, because with auto+admin the operator is the only safety net.
- Done when: a command run from an external client appears on the page within a second and can be
  approved or rejected from there.

## Phase 5 — identity and registration — **DONE**

- Tokens map to `{tier, mode}`. Which client connects with which privileges.
- A registration view on the page: add/revoke connections.
- Done when: two clients with different tiers produce different results for the same command.

## Phase 6 — packaging and self-install (issue 06) — **DONE**

- The plugin must not require manual daemon setup: on first use, detect whether the daemon is
  installed and running, and if not run a shipped install script as root via
  `cockpit.spawn(..., {superuser:"try"})`.
- Constraints: a plugin cannot find its own install path (cockpit #12358); installing a root
  service silently on page load is unwise, so confirm first.
- Install script: bubblewrap, systemd unit, config, runtime dir, socket, start.
- Done when: a clean target gets a working system from the page alone.

## Phase 7 — hardening, only if it earns its place — **not done, deprioritised by the operator**

- Additional capability drops (`CAP_SYS_MODULE`, `CAP_NET_ADMIN`), each needing its own test.
- Optional `--unshare-net` for the read-only tier.
- Redaction of secrets before they reach the history — **explicitly deprioritised by the operator**,
  listed here so it is a decision rather than an omission.

## Status

Phases 1-6 are built and pushed. Every suite passes locally and on the target host:
history 10, MCP tools 20, sandbox 17, approval 16, control socket 14, identity 18, integration 21,
plugin page 24. `tests/test_integration.py` runs the real daemon with no mocks.

Phase 7 was deprioritised by the operator: secrets in the history are accepted, and the exotic-mount
and big-output risks are deferred until they actually break something.

## Known risks, in the order they will bite

1. **Approval timeouts.** Depends on a third-party MCP client's behaviour we do not control. The
   least certain part of the design — prototype the round-trip against a real client before building
   the UI around it.
2. **Exotic mounts.** `--ro-bind / /` drags in every host mount (nfs, overlayfs, `/dev/shm`, other
   containers' volumes). Verified only on a clean Alpine container; a busy host may fail oddly.
   Deferred until it actually breaks.
3. **Big output on the stream channel.** Deferred until it breaks; the mitigation (ids + fetch) is
   already the plan in Phase 4.
4. **The writable exception defines the guarantee.** "Read-only" quietly becomes "read-only except
   here" the moment a workspace directory is added. Whatever is chosen in Phase 0 must be written
   down per tier.

## Repository

`https://github.com/Rarder44/cockpit-mcp` — public. The remote test scripts take the test
container's address and password from `tools/remote.env` (gitignored, template in
`tools/remote.env.example`), so nothing private is in the repo.

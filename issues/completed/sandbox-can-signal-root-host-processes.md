# Sandbox root can signal root-owned host processes

## Observation (live test, 2026-12-12)
Through the MCP `run_command` tool (read_only tier), inside the bwrap sandbox:

- `kill -0` on a non-root host process (systemd-timesync) → **EPERM** ("Operation not permitted"):
  the `capsh --drop=cap_kill` works as intended.
- `kill -0` on pid 1 (systemd, root-owned) → **succeeded**.

## Why
The read_only sandbox runs as **real uid 0** (no `--unshare-user`) and with a **shared PID
namespace** (no `--unshare-pid` in `daemon/sandbox.py`). The kernel allows a signal to a process
when sender uid == target uid, regardless of capabilities. So sandbox-root can signal ANY
root-owned host process (sshd, systemd, ...); dropping CAP_KILL only blocks signals to processes
owned by other uids.

Not tested with a real signal on purpose — killing pid 1 / sshd would take the host down.

## Impact
README and `issues` claim: "CAP_KILL is dropped so it cannot signal host processes".
Reality: it cannot signal *non-root* host processes; root-owned ones are reachable.

## Possible directions (decide before implementing)
1. Fix the docs to state the real guarantee.
2. Reduce risk: run the sandbox as a dedicated unprivileged uid (changes the "reads anything"
   property — CAP_DAC_READ_SEARCH would be needed, or keep uid 0 but use `--userns` mapping).
3. `--unshare-pid` would at least hide host PIDs and make same-uid signaling impossible across
   the namespace boundary for pid-1-style targets (signals to init are namespace-checked) —
   but same-uid root processes visible in the new namespace would still be signalable if any
   were bound in. Needs measurement, see ANALYSIS-sandbox-and-transport.md conventions.

## Decision (operator): fix it now.

## Plan
The analysis (§2.5/§2.6) already showed CAP_KILL-drop blocks signals to *other-uid* victims but not
same-uid (root) ones, and called root-victim signaling "not fixable while the tier runs as root".
It overlooked one combination: **run the sandbox as an unprivileged uid that still carries
CAP_DAC_READ_SEARCH as an ambient capability**. Then:

- host file reads keep working (DAC check happens in the init userns, where the ambient cap lives),
- signals to host processes need CAP_KILL in the init userns — the sandbox uid is unprivileged and
  has no CAP_KILL, and no host process runs as the sandbox uid, so **every** host signal is blocked,
- own child processes remain killable (same uid),
- the exact view (shared PID ns, `ps`, /proc) is untouched.

Recipe sketch (must be measured first, `tools/probe-killfix-remote.sh`):

    setpriv --reuid=65534 --regid=65534 --clear-groups \
            --bounding-set=+dac_read_search --inh-caps=+dac_read_search \
            --ambient-caps=+dac_read_search \
            bwrap --unshare-user <current read-only base recipe> <cmd>

Open questions the probe must answer on the target:
1. Does setpriv apply bounding/inh/ambient before the uid drop, or does the kernel clear ambient
   on the 0->65534 transition? (If it fails: fallback variants.)
2. Does bwrap --unshare-user as an unprivileged uid start with the current base recipe
   (ro-bind /, ro-bind /proc, --dev, --tmpfs /tmp)?
3. /etc/shadow still readable inside? Writes still EROFS? `ps` still shows host processes?
4. kill -0 on pid 1 and on a nobody victim: both BLOCKED? Own child still killable?

## Steps
1. [x] probe written: tools/probe-killfix-remote.sh
2. [x] run probe on target, record results here
3. [x] patch daemon/sandbox.py read_only branch (--unshare-pid)
4. [x] update tests/test_sandbox.py signal section (root victim must now be unreachable) — PASSES
5. [x] run tests remotely (23 passed, 0 failed) + tools/sandbox-test.sh on the target (22/1/2, the
       one FAIL is the documented D-Bus CONNECTED measurement, unchanged from baseline)
6. [x] sync docs: README, ANALYSIS §2.6 UPDATE note, 02-STRUCTURE, 05-RUN-AND-TEST
7. [x] build release: dist/cockpit-mcp-v43.zip (generate_install.sh -V 43)

## How it was solved
One argument added to the read_only bwrap recipe in `daemon/sandbox.py`: `--unshare-pid`.
Measured first (probe above), then tested: tests/test_sandbox.py gained a root-owned-victim check
that fails without the fix, and sandbox-test.sh section 5 now scores it instead of printing a NOTE.

## Deployment status (2026-12-12)
The live MCP host ("server", Debian 13, daemon in /usr/share/cockpit-mcp-daemon) was NOT updated:
the only channel into it is the MCP tool itself on a read_only token, which cannot write outside
/tmp or restart the service, and ssh port 22 is closed (port 2222 is the Alpine test container).
Ship it by either:
- publishing the v43 release on GitHub and pressing the update button on the Cockpit page, or
- copying daemon/sandbox.py to /usr/share/cockpit-mcp-daemon/daemon/ on the host and
  `systemctl restart cockpit-mcp`, or
- giving this session an admin-tier token and doing it through the MCP tool.
Until then the live host still has the hole (kill -0 1 from the sandbox succeeds).

## Also fixed along the way
tools/remote-run-tests.sh now falls back to tools/ssh-run.py (pty password feeder) when sshpass
is not installed, syncing files as base64 chunks.

## Probe results (2026-12-12, target 192.168.1.240, bwrap 0.12.0)

| variant | signal host pid | signal nobody victim | own child | read /etc/shadow | write /etc |
|---|---|---|---|---|---|
| 1. current: root + `capsh --drop=cap_kill` | **OK (the hole)** | BLOCKED | OK | OK | EROFS |
| 2. setpriv 65534 + ambient dac_read_search | bwrap refuses to start: "Unexpected capabilities but not setuid, old file caps config?" | | | | |
| 3. same but cap as FILE cap on a bwrap copy | same refusal | | | | |
| 4. **current recipe + `--unshare-pid`** | **BLOCKED** | BLOCKED | OK | OK | EROFS |

Exact view under variant 4: host has 21 processes, sandbox lists 24 (the host ones via the ro-bound
/proc plus its own three). `ps` stays truthful; only `kill` can no longer address host pids —
the child namespace does not contain them, so kill() gets ESRCH. A collision with a low sandbox
pid can only ever hit the sandbox's own process.

Decision: **variant 4**. One bwrap argument, no new dependencies (setpriv/setcap not needed),
everything the tier promises survives except the hole.

## Side observation (NOT fixed here)
The `user` tier builds `[setpriv --reuid=... , bwrap ...]` with no `--unshare-user`: on a host
where bwrap is not setuid (this one: -rwxr-xr-x) the mounts need privileges the unprivileged uid
does not have, so the user tier likely cannot start at all. Pre-existing, separate issue — worth
an issue file of its own if the user tier is ever used.

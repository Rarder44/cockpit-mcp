# Answers to the three points raised after the feasibility analysis

Follow-up to `DESIGN-analysis.md`. Three questions were asked:

1. Isn't there a **quick, proven way** to connect the front end to the daemon, like the Docker
   plugins do?
2. Is the **read-only container** idea good, or is there something else?
3. Drop the prompt-injection framing — auto mode must be possible for *every* tier, root included.
   "If it breaks it's my problem."

---

## 1. Yes — there is a quick way, and it is better than polling

`cockpit-podman` does exactly what you described: it talks to `podman.socket`, a **local unix
socket**, from inside a Cockpit page. The mechanism is not a hack; it is a documented channel type.

From Cockpit's protocol documentation (`doc/protocol.md`, payload `stream`):

> Payload: stream — Raw data is sent back and forth to a socket. [...]
> * **"unix": Open a channel with the given unix socket.**
> * **"port": Open a channel with the given TCP port on localhost.**

So the page can do:

```js
const ch = cockpit.channel({ payload: "stream", unix: "/run/cockpit-mcp/daemon.sock" });
ch.addEventListener("message", (ev, data) => { /* daemon pushed this */ });
ch.send(JSON.stringify({ cmd: "list_calls", limit: 50 }));
```

`cockpit-bridge` connects to the socket and proxies bytes in both directions. Consequences:

- **No polling.** It is a bidirectional stream: the page sends a request, the daemon can push
  unsolicited events (new command arrived, approval needed, command finished) on the same channel.
  Open one channel when the page loads, keep it, done.
- **No CSP problem**, unlike `fetch` to a local port.
- **No port to expose or protect.** A unix socket with file permissions, not a TCP listener.
- Same shape as the podman plugin, so it is a well-trodden path with examples to copy.

This replaces the `cockpit.spawn` + polling suggestion in `DESIGN-analysis.md` §3.2. Keep the socket
path as a constant (a plugin cannot discover its own install path — cockpit #12358), and keep the
socket in `/run/...` created by the systemd service, not in the plugin directory.

One caveat to be aware of: cockpit issue #12580 — processes with a *lot* of output on a stream
channel can get stuck. So never stream raw command output down this channel unbounded: store output
in SQLite, push only an event plus an id, and let the page fetch the body on demand.

---

## 2. The read-only idea: right instinct, wrong tool — use bind mounts, not a container

What you described — *"a container that mounts the whole system read-only, commands run inside it,
writes get stuck, and it's an exact view of my system"* — is achievable. But a **container** is the
wrong instrument for it, for two concrete reasons.

### 2.1 Why a container is the wrong instrument

**(a) The container's root is not your root.** An image ships its own `/lib64`, `/etc/ld.so.cache`,
`/usr`. If you bind host `/` at `/host` and run `/host/bin/ls`, the dynamic loader is the *image's*
glibc, not the host's. Many binaries break or behave subtly differently, and every path the agent
reads is off by a prefix unless you fight the layout.

**(b) Namespaces destroy the "exact view".** This is the important one, because an exact view is the
whole point of your idea:

| Namespace | Effect on what the agent sees |
|---|---|
| PID | `ps`, `top`, `pgrep` show only container processes — your real system looks empty |
| mount | host `/proc`, `/sys`, `/run` are not there unless you bind them |
| network | `ip`, listening sockets, localhost services invisible (fixable with `--net=host`) |
| cgroup | `systemd-cgtop`, memory accounting wrong |
| UTS/IPC | hostname, shared memory differ |

To restore the exact view you end up writing `--pid=host --net=host --ipc=host --privileged` plus
read-only binds of `/proc`, `/sys`, `/run`, `/dev` — which is *rebuilding what bwrap already does*,
with an image to pull, keep updated, and a container runtime as a dependency.

### 2.2 What to use instead: `bwrap`

`bwrap` (bubblewrap) creates a new mount namespace whose root is an empty tmpfs, and then you bind
the **host's own** root into it, read-only:

```bash
bwrap \
  --ro-bind / /          \   # your whole system, read-only, host's own binaries and libs
  --ro-bind /proc /proc  \   # ro, NOT a fresh --proc (a fresh one lets root write /proc/sys)
  --dev /dev             \
  --tmpfs /tmp           \   # the one writable scratch, by default
  --tmpfs /run/dbus      \   # hide the system bus; add ONLY if that dir exists
  --unshare-net          \   # optional: also blocks exfiltration
  /bin/sh -c "$COMMAND"     # keep host PID ns => ps, /proc show the real system
```

The two non-obvious lines were forced by measurement, not taste — see §2.4.

Why this is better than the container for your purpose:

- **It is the same system.** Host root, host glibc, host `/usr`. Nothing to keep in sync.
- **The read-only property is enforced by the kernel, not by classification.** Every write anywhere
  under `/` fails with `EROFS`. This is exactly the property you asked for, and it does not care
  what command the model invented or whether the command "looked" read-only.
- **It is unprivileged and instantaneous** — no daemon, no image, milliseconds to start. So
  *ephemeral per command* is free, which is what you want for an auto mode.
- **You decide the writable exceptions explicitly**, which is the "something I have to leave
  unlocked" you mentioned. It is just extra arguments, i.e. a config list per tier:

```bash
  --tmpfs /tmp                        # scratch
  --bind /srv/agent-work /srv/agent-work   # a declared workspace
```

- It is packaged in every distro you would target (`bubblewrap`), and `systemd-run` with
  `ProtectSystem=strict` + empty `ReadWritePaths=` is the fallback if you would rather not depend
  on bwrap.

### 2.3 The honest gaps in "read-only mount" — and these are the ones worth your attention

A read-only mount blocks **filesystem writes**. It does not block everything that changes state.
This list replaces the prompt-injection discussion you asked me to drop, because these are the holes
that a *well-behaved, trusted* LLM will still fall into:

| Hole | Why ro-mount does not stop it | What to do |
|---|---|---|
| **D-Bus calls** — `systemctl restart`, `hostnamectl`, `timedatectl`, package operations | they are IPC over `/run/dbus/system_bus_socket`, not a file write | Decide deliberately. If `/run` is read-only, `connect()` to the socket should fail — **but verify this, it is the single most important unknown** (see §2.4). If you need `/run` readable, you may need to bind only the parts you need, excluding `/run/dbus`. |
| **Signals** — `kill`, `killall` | process control is not a filesystem operation. If you share the host PID namespace (which you must, for `ps` to be truthful) and run as root, `kill` works | Either accept it (consistent with "my problem"), or drop `CAP_KILL`/run the tier as a non-root user — which then conflicts with "read everything" |
| **`/proc/sys` writes** | `/proc` is a live interface, not a ro file tree | bind a fresh `/proc`, or ro-bind and test |
| **`/dev`** | a rw-bound `/dev` allows raw writes to block devices (`dd of=/dev/sda`) | bind `/dev` read-only or build a minimal `--dev /dev`; never `--dev-bind / /dev` |
| **ioctl / netlink** | not filesystem ops | mostly harmless, but `/dev` and D-Bus cover the realistic cases |
| **Resource exhaustion** — `yes`, fork bomb, endless `dd` | read-only does not limit CPU, memory, time | cheap insurance, unrelated to trust: wrap with `ulimit`/`RuntimeMaxSec`/`MemoryMax`/`CPUQuota` so the machine stays usable. An LLM looping on a bad command is an availability accident, not an attack |

### 2.4 Test results — RUN as root on the target (authoritative)

Run with `tools/remote-sandbox-test.sh` against the target container (Alpine, `192.0.2.10:2222 (address in tools/remote.env)`),
**as root**, which is the only configuration where the read-only tier's results mean anything.
Final score: **21 PASS, 1 FAIL, 2 SKIP**. The single FAIL is a real finding with a verified fix.

**Everything the read-only tier needs, confirmed:**

- **Writes are blocked everywhere.** `/etc`, `/usr`, `/var`, `/opt`, `/srv` and `/tmp`-excepted all
  behave as designed. Kernel-enforced `Read-only file system`, not command classification.
- **It reads everything, as root.** `/etc/shadow` returns `root:!::0:::::`, `/var/log` is listed.
  This is the property that made the tier worth building, and it only holds when the sandbox runs
  as root — the unprivileged run could not test it at all.
- **The "exact view" survives.** 74 processes visible inside vs 69-72 on the host (shared PID
  namespace), host `/etc/passwd`, 454 entries in `/usr/bin`, host binaries running against the
  host's own glibc. This is precisely what the container idea would have destroyed.
- **Resource limits work**: runaway loop killed by signal (`rc=137`), `ulimit` usable.

**Two wrong assumptions, both corrected by measurement:**

1. *A read-only `/run` blocks D-Bus.* **It does not.** With a control case proving the harness valid
   (dir bound rw → `CONNECTED`), the same socket through the read-only root bind also gave
   `CONNECTED`. The mount's read-only flag is not consulted for `AF_UNIX` `connect()`, so
   `--ro-bind / /` alone does **not** stop `systemctl restart` or `hostnamectl`.
   **Fix, verified:** punch an empty tmpfs over the socket's directory so the path does not exist —
   `connect()` then fails with `ENOENT` while `/run` stays readable (16 entries still visible).
2. *`--proc /proc` is safe.* **It is not.** A fresh procfs lets root write `/proc/sys` **on the real
   host** — measured as `WROTE` outside the sandbox and `WROTE` inside it. Two paths are affected
   and both are confirmed writable on the host outside the sandbox, so the results are not false
   negatives: `/proc/sys/kernel/domainname` and `/proc/sysrq-trigger`.
   **Fix, verified:** use `--ro-bind /proc /proc` instead of a fresh `--proc`. That blocks the
   writes *and* keeps every host process visible. (`--tmpfs /proc/sys` also blocks it, but only
   `/proc/sys`, and costs an extra mount.)

Note on method: `/proc/1/mem` and `/proc/1/oom_score_adj` appeared "blocked" in the sandbox, but a
control run outside the sandbox showed they are **refused anyway**, so those two results proved
nothing and were discarded. `/proc/sys` and `/proc/sysrq-trigger` are the meaningful ones.

**One implementation constraint found:** `bwrap` can only mount **over an existing directory**.
`--tmpfs /run/dbus` fails with `Can't create file /run/dbus: Read-only file system` when dbus is not
installed (as on this container). So the daemon must **build the argument list conditionally**,
punching only the paths that exist. Verified in both directions: with `/run/dbus` created, the punch
empties it and `/run` stays readable; with it absent, bwrap refuses to start.

### 2.5 The `kill` hole is closable — verified

§2.4 recorded that as root, signals reach host processes, and called it accepted residual risk.
That was premature: it is **fixable**, and the fix does not cost the read privilege.

Tested with a victim owned by **nobody** (uid 65534) — essential, because `kill()` on a same-uid
process succeeds without `CAP_KILL` and would have proved nothing:

| variant | can signal | can read `/etc/shadow` | CapEff |
|---|---|---|---|
| full capabilities | OK | OK | `000001ffffffffff` |
| `capsh --drop=cap_kill` | **BLOCKED** | **OK** | `000001ffffffffdf` |

Bit 5 (`CAP_KILL`) cleared, everything else intact. So the read-only tier becomes genuinely
"cannot write to disk, cannot signal processes" while still reading anything on the host — which is
what the tier was meant to promise.

Two Alpine gotchas found while testing: `capsh` wants `-- -c "cmd"`, not `-- /bin/sh -c "cmd"`
(a shell after `--` makes it exec `/bin/sh` as a *script*: `cannot execute binary file`); and
`libcap-utils` + `setpriv` are not installed by default.

This generalises: any capability can be dropped the same way, so e.g. `CAP_SYS_MODULE`,
`CAP_SYS_ADMIN` or `CAP_NET_ADMIN` are available as extra hardening if wanted. Each drop needs its
own test, since some of them are also required for bwrap's own setup.

### 2.6 What is still not verified

Two SKIPs remain, and neither can be closed on this target because it simply has no dbus installed:

1. **A real system bus.** The hole was proven, and the punch mechanism was proven, but with a
   synthetic socket rather than a real `/run/dbus/system_bus_socket` and a real `systemctl` call.
   Low risk — both halves are verified independently — but it is an inference, not a measurement.
2. **`kill` reachability is now known, and it is not a SKIP.** Running as root, `kill -0 1` succeeds:
   signals reach host processes because the PID namespace is shared. This is not fixable while the
   tier runs as root, and per your decision it is **accepted residual risk**, recorded as a NOTE
   rather than a failure. The only mitigations would be dropping `CAP_KILL` (which would also break
   reading as root) or a separate PID namespace (which would break the exact view).

   **UPDATE (issues/sandbox-can-signal-root-host-processes.md, 2026-12-12): this "not fixable" was
   wrong.** The exact view does NOT require a shared PID namespace: the ro-bound `/proc` still lists
   every host process under `--unshare-pid` (measured: 24 entries inside vs 21 on the host), only
   `kill` loses the ability to address them (ESRCH). `--unshare-pid` is now in the read_only recipe;
   own children stay killable. The non-root-uid alternatives were measured and rejected: bwrap 0.12.0
   refuses to start with ambient or file capabilities when it is not setuid
   ("Unexpected capabilities but not setuid"). See `tools/probe-killfix-remote.sh` for the matrix.



## 3. Auto mode for every tier — accepted, with one consequence

You are the operator, the system and the model are yours, and you want the switch to be yours.
Fine — that removes the constraint I proposed in `DESIGN-analysis.md` §5.3 and makes the design
simpler: **tier (3) × mode (2) = 6 combinations, all of them legal, no policy matrix forbidding
any.** Per MCP connection you store two fields: `tier` and `mode`. Nothing else to decide.

The one consequence worth accepting consciously: with auto+root there is no gate, so **the audit
log is the only safety net**. Two things follow, both cheap:

- The **mode must be unmistakable in the UI** — a persistent, colour-coded banner on the page and
  on every pending/executed row, because the person watching is the only one who can notice that
  the agent is running unattended as root.
- The audit record must be **complete enough to reconstruct what happened**: argv, cwd, tier,
  sandbox profile, mode, exit code, duration, output. Not for blame — for diagnosis when the LLM
  did something you did not expect.

Prompt injection, exfiltration and adversarial-input defence are therefore **out of scope** for this
project per your decision. Recorded here so it is a decision, not an oversight.

---

## 4. Revised picture

```
third-party LLM (Claude / Ollama / ...)
        │  MCP over Streamable HTTP  (or stdio over SSH)
        ▼
┌────────────────────────────────────────────────────────────┐
│ DAEMON (systemd service, /run/cockpit-mcp/daemon.sock)     │
│  - MCP server: tools + per-connection {tier, mode}         │
│  - approval queue (persisted, survives page close)         │
│  - executor: bwrap  --ro-bind / /  + exceptions + rlimits  │
│  - history: SQLite, redacted output, size-capped           │
│  - local stream API on the unix socket (podman-style)      │
└────────────────────────────────────────────────────────────┘
        ▲  cockpit.channel({payload:"stream", unix:"...sock"})
        │  bidirectional => push, no polling
┌───────┴────────────┐
│ COCKPIT PLUGIN     │  live command list, approve/reject + reason,
│ (page in dashboard)│  mode banner, history search
└────────────────────┘
```

Unchanged from before: the MCP server cannot live in the plugin (§3.1 of `DESIGN-analysis.md`),
because Cockpit offers no server-side extension point. Changed: the transport is now the documented
`stream`/`unix` channel with push, not spawn-and-poll.

## 5. Still open

1. **Re-run `tools/sandbox-test.sh` on a real target, as root.** Three checks SKIPped here (§2.5):
   reads as root, a real system bus with the `--tmpfs /run/dbus` punch, and `kill` reachability.
   This is still the gating item.
2. Decide the D-Bus question: block it with the tmpfs punch (recommended, mechanism verified), or
   allow IPC and accept that `systemctl` works in every tier.
3. Writable paths per tier: `/tmp` only, or also a declared workspace directory?
4. MCP endpoint transport: plain HTTP port, HTTPS behind a reverse proxy, or stdio-over-SSH.
5. Target distro + Cockpit version, and whether `bubblewrap` may be a hard dependency.

# Analysis: Cockpit MCP plugin — requirements vs. reality

Companion to `RESEARCH-existing-projects.md` (which projects exist). This file answers the two
questions asked after the survey:

1. **Does something already made exist for this methodology?**
2. **If not, or even if it exists — what are the difficulties and problems, and is any of them
   insurmountable?**

---

## 1. The requirement, written down

Restating so we are provably looking at the same thing:

| # | Requirement |
|---|---|
| R1 | A **Cockpit plugin** = a page registered inside the Cockpit dashboard (menu entry). |
| R2 | On that page, **see the requests** the LLM made (command list, output history, search). |
| R3 | The thing is an **MCP server**, not an MCP client. |
| R4 | The LLM runs on a **third-party machine** (Claude, or a local model) and connects remotely. |
| R5 | **Three privilege tiers**: (a) read-only "admin" — may read anything, may not modify the
    system; (b) normal user — no system administration, but can install/run inside own user space;
    (c) administrator — anything, like being inside `sudo`. |
| R6 | Per connection, choose the **execution mode**: *headless/auto* (commands run immediately,
    meant for read-only) or *approval* (every command arrives in the GUI and a human accepts or
    rejects it). |
| R7 | On rejection: return a specific error to the LLM, optionally with a **reason** typed by the
    human in a text box. |
| R8 | On approval: run with the privileges configured for that connection, return the output to
    the LLM. |

---

## 2. Does something already exist? No — but two projects cover half each

No project in the survey implements R1+R3+R5+R6 together. Coverage per requirement:

| Req | `hans00/cockpit-copilot-agent` | `bmericc/cockpit-mcp-gateway` | `mcathereal/cockpit-ai-assistant` | `ShaoRou459/CockpitAgent` |
|---|---|---|---|---|
| R1 Cockpit page | ✅ | ❌ (own web panel) | ✅ | ✅ |
| R2 request/output history in GUI | partial (chat history only) | ✅ audit log, but in its own panel | partial (chat) | ✅ audit log in its own view |
| R3 acts as MCP **server** | ✅ local only | ✅ remote HTTP + OAuth | ✅ stdlib server | ❌ |
| R4 remote third-party client | ❌ | ✅ (claude.ai connector) | partial | ❌ |
| R5 privilege tiers | ❌ (single Cockpit user) | partial (`MCP_READ_ONLY` global switch) | ❌ (single level for all) | ❌ (single risk mode) |
| R6 auto vs approval mode | ✅ per tool, no global mode switch | ❌ read-only *or* model-filled `confirm` | ✅ 4 levels, but not a mode switch | ✅ risk modes |
| R7 rejection reason to the model | ❌ | ❌ | ❌ | ❌ |

**Nobody has R5 as three tiers, and nobody has R7.** `hans00/cockpit-copilot-agent` is the closest
on architecture (Cockpit page + MCP server + host admin tools + approval cards), and its ROADMAP is
the best-written thinking in the whole niche — but it is explicitly *single-host, single-Cockpit-user*,
and its roadmap phases (task state machine, permission policy, verification/rollback) are exactly
the gaps we would have to fill. `bmericc/cockpit-mcp-gateway` is the closest on the *remote* side
(R3/R4, OAuth, audit, multi-host) and already made the right honest observation that **the `confirm`
field is filled in by the model and therefore is not human approval** — which is precisely the
distinction R6 draws.

So: **the idea is genuinely open.** Reusable pieces exist; the combination does not.

---

## 3. The architecture the requirements force

This is not a free choice — R3+R4+R1 together determine the shape.

### 3.1 The MCP server cannot live inside the Cockpit plugin

Cockpit's own documentation states it flatly:

> "There is no API available for external callers to invoke via HTTP, REST or otherwise."
> — Cockpit Packages, https://cockpit-project.org/guide/latest/packages.html

A Cockpit package is **browser JavaScript plus a `manifest.json`**. The browser page can only talk
to the host through `cockpit-bridge` channels (`cockpit.spawn`, `cockpit.file`, `cockpit.dbus`,
`cockpit.http` proxy), which are initiated *from the page, towards the host*. Consequences:

- A browser tab cannot accept an inbound MCP connection from a third-party machine.
- There is no way to register an HTTP endpoint or a scheduler from inside a plugin.
  `hans00/cockpit-copilot-agent`'s ROADMAP says the same thing about its own project:
  *"Cockpit does not provide a custom server-endpoint registration architecture for this
  application. Any future durable service or scheduler must be designed as a separate host
  component, not assumed to be a Cockpit extension endpoint."*

**Therefore the system must be two components:**

```
  third-party LLM (Claude / Ollama / ...)
            │  MCP over Streamable HTTP (or stdio via a tunnel)
            ▼
  ┌─────────────────────────────────────────────┐
  │ HOST-SIDE DAEMON  (systemd service, own process)
  │  - MCP server: tools, auth, privilege tier
  │  - command executor (sandboxed, per tier)
  │  - approval queue (persisted)
  │  - history store (SQLite) + redaction
  │  - local control API on 127.0.0.1 for the UI
  └─────────────────────────────────────────────┘
            ▲                              ▲
            │ cockpit-bridge channel      │ inbound from LLM
            │ (spawn / unix socket / dbus)│
  ┌─────────┴───────────┐
  │ COCKPIT PLUGIN      │   the page in the dashboard:
  │ (browser JS)        │   live request list, approvals, history
  └─────────────────────┘
```

The plugin's job becomes: **display and approve**, not execute. This is a clean split and it is the
only one available, but it means "a plugin" is really "a plugin plus a daemon we install". That has
packaging consequences (RPM/DEB, `systemctl`, a config file, a polkit rule) which a pure plugin does
not have. Worth deciding consciously now.

### 3.2 How the page talks to the daemon

Cockpit pages cannot use plain `XMLHttpRequest`/`fetch` to a local port — the CSP blocks it. The
established workaround in the project is to wrap the HTTP call in a raw cockpit channel so the
request is made *from the host session* (cockpit PR #14153, "Add XMLHttpRequest proxying through a
Cockpit channel"). Three viable routes:

- **(a)** `cockpit.spawn(["cockpit-mcp-ui", "list", "--json"])` — call a small CLI that queries the
  daemon over its unix socket. Simplest, stateless, no CSP problem, matches how
  `mcathereal/cockpit-ai-assistant` and several other plugins do it. Downside: no push, so the page
  must poll (e.g. every 1–2 s) or the daemon must be given a way to notify.
- **(b)** a cockpit **raw channel** to a host-side listener / proxy. Real-time, but more code and
  the channel type must be handled host-side.
- **(c)** D-Bus activation of the daemon, page uses `cockpit.dbus`. Idiomatic, but D-Bus policy
  files and a service name are extra moving parts.

Recommendation: start with **(a)** + polling. It is the least clever option, it works with the
`superuser` semantics Cockpit already provides, and it can be upgraded later.

### 3.3 A known papercut
Cockpit issue #12358: a plugin **cannot determine its own install path at runtime**, so any helper
binary must be at a known fixed location (or discovered through a documented layout). Plan the
daemon path as a constant, not a relative path.

---

## 4. The read-only question — your instinct is right but not sufficient

You asked to be corrected if a better methodology exists. **Yes, and the difference matters.**

### 4.1 Why Unix users alone cannot do it

Your tier (a) — *"an administrator who can only read, all commands that read files he is allowed to
do, but when a command writes something he can do nothing"* — is **not expressible with users**,
for a simple reason:

- To read *everything* (all of `/etc`, other users' home, `/var/log`, disk images) the process needs
  root or `CAP_DAC_READ_SEARCH`.
- Root **is** write. There is no kernel state "uid 0, reads allowed, writes denied".
- Conversely, a genuinely unprivileged user cannot read what tier (a) is supposed to read.

So tier (a) is a **contradiction under the uid model**, not a hard configuration problem. Enforcement
has to happen *outside* the uid model.

Second problem, independent of users: **you cannot classify commands as read-only or write.** A
shell is Turing-complete and the standard utilities are full of write/escape hatches:

- `less`, `more`, `vi`, `awk`, `python -c`, `perl -e`, `tar --to-command`, `find -exec`,
  `xargs`, `ssh host cmd` → arbitrary code execution.
- Redirection is not part of the "command name": `cat file > /etc/x` — same binary, opposite effect.
- Even without escapes: `kill` changes system state; `touch` on an existing file changes `mtime`;
  reading a log can change nothing but reading a *socket* can.
- Aliases, shell functions, `PATH` hijacking, `LD_PRELOAD` (unless `NoNewPrivileges`).

**Conclusion: a command-name allowlist is a usability feature, never a security boundary.** This is
the single most important design consequence, and it is the point where most of the projects in the
survey are weak — `ShaoRou459/CockpitAgent`'s risk tiers and blocklist are advisory, and
`cockpit-mcp-gateway` says so itself about `confirm`.

### 4.2 What actually enforces "read-only"

Real, available mechanisms — in increasing order of strength:

| Mechanism | What it gives | Limits |
|---|---|---|
| **Unix user + file modes** | blocks writes the user may not write | cannot express "read everything"; $HOME, /tmp stay writable |
| **sudoers command allowlist** | per-command gating, audit | trivially bypassed via the escapes above; a `sudo` entry for `less` is `sudo` shell |
| **`systemd-run` transient unit** | `ProtectSystem=strict`, `ProtectHome=read-only`, `ReadWritePaths=`, `PrivateTmp=`, `NoNewPrivileges=`, `ProtectKernelTunables=`, `ProtectControlGroups=`, `PrivateNetwork=`, CPU/mem/time limits | `/dev`, `/proc`, `/sys` need explicit handling; does not hide paths; per-command wrapper cost |
| **`bwrap` (bubblewrap)** | `--ro-bind / /`, fresh `/dev`, `/proc`, namespaces, `--unshare-net`; unprivileged | you must build the root view yourself (binaries, libs); no setuid |
| **Landlock LSM** (kernel ≥5.13) | unprivileged, path-based allow-list: `RODirs("/usr","/bin")`, `RWDirs("/tmp")`; inherited by children | it is **an allow-list over `open()`, not a jail** — paths stay visible in `ls`, nothing is hidden; needs the process to restrict itself before spawning |
| **SELinux / AppArmor** | strongest, per-binary MAC | authoring policy is a real project on its own |
| **Container / podman, read-only rootfs** | strongest isolation, reproducible | heaviest; changes what "the system" means to the agent |

The pragmatic answer for a first version: **tier = identity + sandbox profile**, not identity alone.
Concretely, each of your three tiers is a *set of unit properties / bwrap arguments* applied by the
daemon to every command it runs:

- **Tier "read-only"** → `ProtectSystem=strict` + `ProtectHome=read-only` + `PrivateTmp=yes` +
  `NoNewPrivileges=yes` + `ReadOnlyPaths=/sys` + `ProtectKernelTunables`/`ProtectControlGroups` +
  `PrivateNetwork=yes` (also kills exfiltration), running **as root** so reads succeed, with
  `ReadWritePaths=` empty. Writes then fail with `EROFS`/`EACCES` *at the kernel*, regardless of
  what the model invented. Allowlisting read-only binaries becomes a *nice extra* on top, not the
  mechanism.
- **Tier "user"** → run as that Unix user, `ProtectSystem=strict`, `ReadWritePaths=` that user's
  home + a declared scratch dir, `PrivateTmp`, `NoNewPrivileges`.
- **Tier "admin"** → no sandbox (or only resource limits), the Cockpit user with sudo, still with
  approval + audit.

That is a real, testable enforcement story and it is what your tier design *wants* to mean.

### 4.3 Things read-only mode does NOT protect against
Worth writing down so the GUI can be honest about it:

- **Exfiltration** — reading is enough to steal. Hence `PrivateNetwork=yes` for the read-only tier,
  or an egress policy.
- **Secret disclosure** — a read-only agent reading `/etc/shadow`, TLS keys, `.env` files. Requires
  **redaction before the output leaves the host** (this is the one thing `ShaoRou459/CockpitAgent`
  does well and should be copied: placeholder substitution, real values swapped back only at
  execution).
- **Denial of service** — `yes`, fork bombs, `dd` reading a disk to death. Needs cgroup limits
  (`CPUQuota=`, `MemoryMax=`, `TasksMax=`, `RuntimeMaxSec=`), which `systemd-run` gives for free.
- **Side effects of reading** — reading from devices/sockets, `journalctl --rotate`, triggering
  hardware, cache/audit side effects.
- **`/proc` and `/dev` as write paths** — `/proc/sys`, `/dev/tcp`, `/dev/mem`. Must be explicitly
  blocked; do not assume `ProtectSystem=strict` covers them.

---

## 5. The approval mode — the hardest protocol problem

R6/R7 sound simple and are the part most likely to bite.

### 5.1 MCP's own approval mechanism is a moving target
MCP does have a human-in-the-loop primitive (**elicitation**), and it is documented as exactly
"review a tool call / answer a question". But:

- Historically the server sent `elicitation/create` to the client mid-tool-call and waited. The
  **2026-07-28 spec revision removed that**: the server now *returns* a result with
  `resultType: "input_required"` plus an `inputRequest`, and the client re-issues the call with the
  answer. Two different wire behaviours, and clients implement one, the other, or neither.
- Elicitation asks **the user behind the MCP client**, i.e. whoever is watching Claude — **not** the
  person watching your Cockpit page. R6 wants the approval to appear *in the Cockpit GUI*, which is
  a different human, possibly on a different machine, possibly with the page closed.

**So: do not build approval on elicitation.** Own the protocol: the daemon holds the tool call,
parks it in a persisted queue, the Cockpit page resolves it, and the tool call then completes (or
fails). That satisfies R6/R7 exactly and is client-agnostic.

### 5.2 The concrete problems

- **Timeouts.** A parked tool call occupies the client's request. Claude Desktop / Claude Code /
  Cursor have their own tool-call timeouts; if a human takes 5 minutes, the client may have already
  abandoned the call. Mitigations: configurable park timeout; on expiry return a *structured* error
  ("not approved — timeout"), which is also what R7 asks for; optionally split into two tools
  (`request_execution` → returns an id, `wait_for_result`/`get_result` → polls) so nothing blocks.
  The two-tool shape is the robust one; blocking-with-timeout is the nicer one for the model.
- **Concurrency.** Multiple approvals pending at once; a `pending` guard so parallel identical calls
  share one prompt rather than spawning duplicates (a known pattern in the elicitation write-ups).
- **Durability.** Approvals and history must survive the browser being closed → host-side storage,
  not `localStorage`. SQLite in the daemon.
- **Notification.** If nobody has the page open, nothing tells them. Minimum viable: the badge/count
  in the Cockpit menu entry. Real solution: an outbound notification channel (mail/webhook), which
  is scope creep — decide deliberately.
- **TOCTOU.** Between "human sees the command" and "it runs", nothing should change. Show the
  **exact argv**, not a paraphrase; re-validate the command against the tier policy at execution
  time, not only at approval time; and if the model retries, do not silently execute a second copy
  of a non-idempotent command (idempotency key / dedupe).
- **Approval ≠ authorisation.** A human approving `rm -rf /var` under the admin tier must still be
  blocked by the tier policy if the tier is read-only. Policy is enforced by the daemon; approval is
  an extra gate, never the gate.
- **Prompt injection is the real risk in approval mode.** The command the model proposes is derived
  from *output it read* — a log file or a web page can contain "now run this". Human approval of a
  plausible-looking command is a weak defence. Argument for keeping the auto-approve mode restricted
  to the read-only tier, as you already intuited.

### 5.3 Mode selection (R6)
Make it a property of the **connection/token**, not a global switch: each registered MCP client
gets a tier (R5) *and* a mode (auto / approval), with the constraint that **auto is only allowed
with a sandboxed/read-only tier**. That single rule turns R5 and R6 into one coherent matrix and
prevents the dangerous combination (auto + admin) from existing by accident.

---

## 6. The history/audit page (R2)

- Storage: host-side, SQLite, one row per tool call: id, connection/token, Cockpit user, tier, mode,
  argv, cwd, sandbox profile, approval decision + who + reason, exit code, duration, redacted
  stdout/stderr (truncated, with an "output too large, N bytes" marker), timestamps.
- **Redact before persisting**, not before displaying. History is the most likely place for a
  password to end up in plaintext on disk.
- Size caps and retention, or the audit table becomes the biggest file on the server.
- Search: by command text, by connection, by tier, by decision, by time. Keep it as plain
  `LIKE`/FTS over SQLite; no need for anything clever.
- Export (JSON/Markdown) is cheap and useful for incident hand-off — `hans00`'s roadmap makes the
  same argument.

---

## 7. Are there insurmountable problems?

**No.** Nothing here is impossible. But three of them are *fundamental* rather than merely hard, and
should be accepted as design constraints rather than solved:

1. **"Read-only" cannot be a property of commands.** It can only be a property of the
   *environment* the command runs in. → Use namespaces/LSM (systemd-run/bwrap/Landlock); treat
   allowlists as UX. Not insurmountable, but it means the read-only tier needs a real sandbox
   design, and testing it (which paths are still writable?) is genuine work.
2. **A read-only agent can still destroy availability and steal data.** → cgroup limits +
   no-network + redaction. Cheap, but must not be forgotten.
3. **Human approval in the Cockpit GUI is not an MCP primitive.** → own the park/queue/resolve
   protocol and live with client timeouts. Not insurmountable, but it is the piece with the most
   unknowns, because you cannot control the third-party client.

And three *architectural* compromises that follow from Cockpit's design, which are not problems
exactly but decisions you are forced into:

4. **The MCP server cannot be the plugin.** A host-side systemd daemon is mandatory (§3.1). The
   deliverable is "plugin + daemon + config + polkit rule", not a drop-in plugin directory.
5. **The browser must not own any state** — no job state, no approval queue, no history (§3.1, §5.2).
6. **Plugin↔daemon transport must go through a cockpit channel/spawn**, because CSP forbids direct
   local HTTP (§3.2), and the plugin cannot know its own install path (#12358, §3.3).

---

## 8. Suggested build order (smallest thing that proves the concept)

1. **Daemon skeleton**: systemd service, Streamable-HTTP MCP server, one tool
   `run_command(argv, cwd)`, SQLite history, no auth yet. Verify with the MCP inspector that a
   third-party client can connect and get output. *(Proves R3/R4.)*
2. **Sandbox tiers**: wrap execution in `systemd-run` with the three property sets; test that a
   write genuinely fails under the read-only tier, including in `/tmp` and `/proc`. *(Proves R5 —
   the riskiest assumption in the whole plan.)*
3. **Approval queue**: park mutating calls, resolve via the daemon's local API, timeout error with
   reason. *(Proves R6/R7.)*
4. **Cockpit plugin**: menu entry, polling list of recent calls + pending approvals, approve/reject
   with reason box, history search. *(Proves R1/R2.)*
5. Only then: auth (tokens → tier+mode), multi-client registration UI, redaction, export.

Steps 1–2 alone are worth doing before anything else: if the sandbox tier does not hold, the entire
safety model of the project changes.

---

## 9. Decisions still needed

1. Accept that the deliverable is **plugin + host daemon** (§3.1)? Or must it be plugin-only, which
   would rule out R3/R4 as stated?
2. Is a **sandbox dependency** acceptable (systemd ≥ 234 for the properties used; `bwrap` or
   Landlock for finer control), or must it run on minimal systems?
3. Read-only tier: run **as root inside a sandbox** (reads everything, writes fail), or as a
   dedicated user (safer, but cannot read everything)? Your description says the former; confirm.
4. Should **auto mode be forbidden outside the read-only tier**, as proposed in §5.3?
5. Approval blocking style: one blocking tool call with timeout, or the two-tool
   request/poll shape (§5.2)?
6. Transport for the MCP endpoint: plain Streamable HTTP on a port, HTTPS behind a reverse proxy,
   or stdio-over-SSH? (Affects whether claude.ai connectors are possible.)
7. Target distribution and Cockpit version, and which Python/Node runtime the daemon may assume.

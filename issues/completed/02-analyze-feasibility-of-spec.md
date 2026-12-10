# 02 — Feasibility analysis of the user's specification

Status: **done** (analysis only, no code)

## What was asked
After the survey (issue 01) the user gave a concrete specification:

- R1 a Cockpit **plugin** = page inside the dashboard.
- R2 on that page, **see the requests** made, with output history.
- R3 the system must be an **MCP server**, not a client.
- R4 the LLM lives on a **third-party machine** and connects remotely.
- R5 **three privilege tiers**: read-only "admin" (reads anything, writes nothing), normal user
  (own user space only), administrator (like sudo).
- R6 two **execution modes** per connection: headless/auto (run immediately) vs approval
  (command appears in the GUI, human accepts or rejects).
- R7 on rejection, return a specific error to the LLM, optionally with a typed **reason**.
- R8 on approval, run with the configured privileges and return the output.

He asked: does something already exist for this methodology, and if not (or even if it does),
analyse the difficulties and say whether any of them is insurmountable. He explicitly invited
correction on his "use Unix users for read-only" idea.

## What was done
- Re-searched from two new angles: the Cockpit bridge/plugin extension constraints, and MCP's own
  human-in-the-loop semantics. Both turned out to be decisive.
- Result: **`DESIGN-analysis.md`** in the project root.

## Main findings
1. **No existing project matches.** Coverage table: `hans00/cockpit-copilot-agent` is closest on
   architecture (plugin + MCP server + admin tools + approvals) but single-host/single-user;
   `bmericc/cockpit-mcp-gateway` is closest on the remote side (OAuth, audit, multi-host) but has no
   Cockpit page. **Nobody implements R5's three tiers, and nobody implements R7** (rejection reason
   returned to the model).
2. **The MCP server cannot live inside the plugin.** Cockpit documents that there is no API for
   external callers over HTTP/REST; a package is browser JS + manifest, and channels are
   page→host only. A browser tab cannot accept an inbound MCP connection. → mandatory split into
   **host-side systemd daemon + Cockpit page that only displays and approves**.
3. **Plugin→daemon transport** must go through a cockpit channel/`spawn` because CSP forbids direct
   local HTTP (cockpit PR #14153). Recommendation: `cockpit.spawn` of a small CLI + polling.
   Also cockpit issue #12358: a plugin cannot discover its own install path at runtime.
4. **The user's read-only idea needs correcting** (as he invited): tier (a) "root that can only read"
   is a *contradiction* under the uid model — reading everything needs root, and root writes. And
   command classification can never be a security boundary because shell is Turing-complete
   (`less !sh`, `awk`, `find -exec`, redirection, `LD_PRELOAD`). Real enforcement = namespaces/LSM:
   `systemd-run` with `ProtectSystem=strict` + `ReadWritePaths` + `NoNewPrivileges` + `PrivateTmp` +
   `PrivateNetwork`, or `bwrap --ro-bind / /`, or Landlock (note: Landlock is an allow-list over
   `open()`, it does **not** hide paths). Tier = identity + sandbox profile, not identity alone.
5. **Read-only is not safe by itself**: exfiltration (hence no-network), secret disclosure (hence
   redaction before the output leaves the host), DoS (hence cgroup limits), `/proc` `/dev` write
   paths (must be blocked explicitly; `ProtectSystem=strict` does not cover them).
6. **Approval mode must not be built on MCP elicitation.** Elicitation asks the user behind the MCP
   client, not the person watching the Cockpit page; and the 2026-07-28 spec revision changed the
   wire behaviour (server returns `input_required` instead of sending `elicitation/create`), so
   client support is uneven. → own the protocol: park the call in a persisted queue, resolve from
   the page, complete or fail the tool call. Watch client timeouts; the robust shape is two tools
   (request/poll) instead of one blocking call.
7. **Nothing is insurmountable.** Three things are *fundamental* rather than hard and must be
   accepted as constraints: read-only is a property of the environment not of commands; read-only
   can still steal and DoS; human approval is not an MCP primitive.

## What is left
Seven decisions are listed at the end of `DESIGN-analysis.md` (§9). The most consequential are:
accepting "plugin + daemon" instead of plugin-only; whether a sandbox dependency is acceptable; and
whether the read-only tier runs as root inside a sandbox. Once answered, issue 03 can be the
daemon skeleton (build order in `DESIGN-analysis.md` §8), with the sandbox tier test first because
it carries the most risk.

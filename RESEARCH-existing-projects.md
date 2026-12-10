# Research: existing projects for "Cockpit + LLM over MCP"

First analysis, done as a survey. Every project found is listed, including the ones that
turn out to be **not** relevant, because the name "cockpit" is heavily overloaded and a
future reader needs to know why so many hits were thrown away.

Goal of the project (as stated by the user): a **plugin for the Cockpit dashboard** that lets
a **language model connect via the MCP protocol**, for server management.

Two different things can be meant by that, and the survey splits exactly along that line:

- **A)** a Cockpit plugin that puts a chat/agent UI *inside* the Cockpit web UI, talking to an LLM;
- **B)** an MCP *server* that exposes the Cockpit host (or the Linux host it manages) as MCP tools,
  so an *external* MCP client (Claude Desktop, Claude Code, Cursor, opencode, ...) can drive it.

Several projects do both.

---

## Group A — Cockpit plugins with an LLM inside the dashboard

### A1. `hans00/cockpit-copilot-agent` — **closest match to the stated idea**
- https://github.com/hans00/cockpit-copilot-agent
- License LGPL-2.1. ~5 stars, 3 open issues. Created 2026-02-11.
- Stack: TypeScript + React 18 + PatternFly, esbuild, standard Cockpit plugin layout
  (`src/manifest.json`, `Makefile`, `make devel-install`, RPM/Packit packaging, `.fmf` tests).
- Architecture (from `docs/ROADMAP.md`, which is unusually detailed):
  - `src/lib/agent.ts` — streaming chat with an iterative, bounded tool loop, approval prompts,
    cancellation.
  - `src/lib/mcp/mcp-server-local.ts` — **a local MCP server** with systemd, packages, disks,
    files, network, users, logs, shell and optional host-plugin tools.
  - `src/lib/mcp-client.ts` — **MCP client** supporting local, stdio and Streamable HTTP transports,
    with cached tool lists and bounded tool output.
  - `src/lib/history-store.ts` — per-user chat history in bounded chunks.
  - `src/llm-proxy.py` (`/usr/libexec/cockpit-copilot-agent-llm-proxy`) — host-side helper that
    adapts a custom OpenAI-compatible endpoint so arbitrary URLs do not need to be in the
    Cockpit manifest CSP. Explicitly documented as *not* a security boundary.
  - `file_write` makes timestamped backups under `/var/lib/cockpit-copilot-agent/backups/`.
- Settings/API key shared by all authorized host users (`/etc/cockpit/copilot-settings.json`,
  `/etc/cockpit/copilot.credentials.json`); chat history per user.
- ROADMAP is a full product plan: task lifecycle state machine, plan mode, permission policy,
  audit events, verification + rollback contracts, durable background jobs, profiles/runbooks,
  subagents, multi-host. Explicitly rejects IDE-style features and default YOLO autonomy.
- **Verdict: the strongest match.** It is the only project that (a) is a real Cockpit plugin,
  (b) already has MCP in *both* directions, (c) has host tooling that is host-administration
  shaped rather than shell-shaped, and (d) has a written architecture roadmap.
  Caveats: small/busy project, credentials are shared host-wide (author is honest about it),
  and much of the roadmap is still "Proposed".

### A2. `ShaoRou459/CockpitAgent` (installs as `cockpit-ai-agent`, repo also referenced as `CockpitServerAI`)
- https://github.com/ShaoRou459/CockpitAgent
- License: README badge says LGPL-2.1, GitHub metadata says GPL-3.0 — inconsistent, worth checking.
  ~4 stars, 3 open issues, 96 commits by the author. Created 2025-12-23.
- Stack: TypeScript + React 18 + PatternFly + xterm.js, esbuild. Prebuilt install via `install.sh`
  (system-wide to `/usr/share/cockpit/cockpit-ai-agent`, or `~/.local/share/...`). Also Arch
  PKGBUILD + RPM spec + Packit.
- Features: interactive browser terminal where every agent command is visible and the user can take
  over (e.g. type the sudo password); BYOK for OpenAI / Google Gemini / any OpenAI-compatible
  endpoint incl. Ollama; autonomous multi-step agent loop; risk modes
  (Paranoid / Cautious / Moderate / YOLO / Full YOLO); 4-level command risk classification
  (Low auto-run, Medium/High approval, Critical hard-blocked by a blocklist); automatic secret
  redaction with placeholder swap-back (`SECRET_1`) so credentials never leave the host;
  audit logging of every command.
- Architecture is `app.tsx` state + `ai-client.ts` (HTTP via curl) + `agent.ts` (orchestration &
  approvals) + `secrets.ts`, actions executed through `cockpit.spawn` / `cockpit.file`.
- **No MCP at all** — it is a bespoke tool-calling loop over a PTY/shell, not MCP.
- **Verdict: not an MCP match, but the best reference for the UI/safety half** (visible terminal,
  approval modal, secret redaction, risk tiers). A2 is the project A1's and A3's READMEs credit as
  the inspiration, so it is the "ancestor" of this niche.

### A3. `mcathereal/cockpit-ai-assistant` — MCP in both directions, deliberately advisory
- https://github.com/mcathereal/cockpit-ai-assistant
- License MIT. 0 stars, 0 forks. Created 2026-09-09. English + German README.
- Stack: deliberately **no build step** — plain `js/agent.js`, `js/setup.js`, `manifest.json`,
  CSS. Explicit policy: no npm deps, no CDN, `node --check` only.
- Focus is **KVM/libvirt** (positioned next to "Virtual Machines"), with 12 host tools
  (`virsh`, `journalctl`, `dmesg`, `df`, `ip` ...) as named functions with regex-validated
  arguments. No shell pipes, the LLM never sees a shell.
- Levels: `off` → `diagnose` → `advisory` (default) → `act`; `act` adds `vm_start`/`vm_shutdown`/
  `vm_stop`, each GUI-confirmed. Every function individually switchable.
- **MCP direction 1 (client):** register foreign MCP servers (Streamable HTTP + bearer token,
  token stored only in the browser), "Load tools", offer them to the model next to the 12 host tools.
- **MCP direction 2 (server):** `tools/mcp-host-server.py`, **Python standard library only**,
  publishes the same host tools as an MCP server; read-only by default, writes only with
  `AI_ASSISTANT_MCP_ALLOW_WRITE=1`; bearer token, 401 without it.
- Other: multi-chat threads with persistence, floating chat tile that survives navigation,
  image/vision support (`image_url`), redaction of IPs/Base64/`password=` before the LLM call,
  API key in a per-user server file `0600` (fallback `localStorage` + warning),
  spawn timeout 30 s, LLM timeout 120 s, chat FIFO of 24 messages.
- LLM profiles in the GUI: Ollama, vLLM, OpenRouter, DeepSeek, any OpenAI-compatible.
- **Verdict: strong architectural match for "MCP both ways inside a Cockpit plugin"**, and the
  simplest codebase to read (no build). But: no traction (0 stars), libvirt-specific tool set,
  and the tool authorship model (hand-written allowlist) does not scale to general admin.

### A4. `rsimai/cockpit-chat` — "Geeko AI Chat"
- https://github.com/rsimai/cockpit-chat
- License LGPL-2.1. 0 stars, 3 open issues. Created 2025-12-04.
- Cockpit module (React + TypeScript + PatternFly 6 + esbuild) that is essentially a **thin chat
  front-end for `mcphost` or `goose`**: the plugin spawns `application parameters <history>` and
  keeps `USER:`/`BOT:` prefixed conversation text.
- Features: conversation history, command history via arrow keys, show/clear history, busy state,
  dark/light theme.
- Known limitation, stated by the author: **no human-in-the-loop** — interactive approvals do not
  work, the backend must be set to "always allow tool usage"; the author advises not running the
  MCP tools as root and relying on a system prompt to forbid destructive actions.
- **Verdict: interesting as a pattern** (Cockpit UI as a front-end for an existing MCP-aware CLI),
  **but not a match** for a real plugin: the MCP handling lives entirely outside Cockpit, and the
  approval gap is a genuine safety hole.

### A5. `rsimai/mcphost-example-cockpit`
- https://github.com/rsimai/mcphost-example-cockpit
- Cockpit starter kit + a Go `mcphost` backend (`main.go`, `go.mod`, `mcphost.json`). Title says
  it outright: "Checking how to connect Cockpit to mcphost as a frontend".
- Requires local Ollama with a supported model (qwen2.5:3b hardcoded); connects to the backend
  through pipes kept alive; yes/no buttons appear for tool activity; optional log to
  `/tmp/mcp-go-debug.log`; Send button enabled only after a "ready" from the backend.
- **Verdict: a spike, not a product.** Useful only as proof that a Cockpit page can drive an MCP
  host process over pipes and render approvals. Same author as A4, so A4 is the cleaned-up version.

### A6. `Oday-alt/cockpit-ollama` — adjacent, in the wrong direction
- https://github.com/Oday-alt/cockpit-ollama
- Cockpit plugin to **manage an Ollama server** from the dashboard: server + systemd status with
  start/stop, model list (browse/search/delete), pull with progress bar, model info.
- **Verdict: not a match** — it is Cockpit as a GUI for an LLM runtime, not an LLM in Cockpit.
  Relevant only if the user also wants to run/manage the local model itself.

---

## Group B — MCP servers that use Cockpit as the host-access layer

### B1. `bmericc/cockpit-mcp-gateway` (repo slug is still `bmericc/rhel-mcp-gateway`) — **the most complete MCP-side match**
- https://github.com/bmericc/cockpit-mcp-gateway
- License GPL-3.0. 1 star, **6 open issues, 40 commits** — actively developed. Created 2026-10-06.
- Python 3.11, Docker/compose, images for amd64/arm64/armv7 on ghcr.io + Docker Hub, versioned
  releases, OpenSSF Scorecard, CI tests. Bilingual EN/TR.
- What it does: exposes **a fleet of Linux servers** to MCP clients (Claude etc.) through the
  Cockpit running on each. MCP endpoint `/mcp` (Streamable HTTP), legacy `/sse`.
- Connection order is a real design decision: **Cockpit direct → Cockpit over SSH tunnel → plain
  SSH fallback**, with a per-server connection check in the web panel and a warning when only
  SSH works.
- Auth is two-factor and Cockpit-native: login with a **Cockpit account** (no separate user DB)
  plus a gateway **access token** (`MCP_API_KEY`). Supports **OAuth 2.1** (dynamic client
  registration, PKCE, `/authorize`, `/token`, `/revoke`, hashed token storage, 1 h tokens,
  7-day renewal cap) and HTTP Basic. Works as a claude.ai custom connector.
- Admin: web panel to register servers, encrypted Cockpit passwords, shared SSH keys,
  outbound SOCKS5/HTTP proxy (default + per server) so remote firewalls allow one fixed egress IP,
  `TRUSTED_PROXIES` so `X-Forwarded-*` cannot be forged in the audit log, **audit log** with size
  cap, and `MCP_READ_ONLY=true` to disable every mutating tool — with the honest note that the
  `confirm` field is filled in by the model and therefore is **not** human approval.
- Tools: read server state, manage services/packages/firewall, run commands.
- **Verdict: best-in-class on the MCP server side**, and the only one that handles *multiple*
  hosts, auth, audit and fleet management seriously. But it has **no Cockpit UI plugin** — the
  LLM lives outside Cockpit, in the user's MCP client. Also: requires `sudo` for the Cockpit user
  on the targets, and the repo was clearly renamed from `rhel-mcp-gateway` so the old slug shows
  up in search results.

### B2. `mslacken/cockpit-mcp` — the interesting negative result
- https://github.com/mslacken/cockpit-mcp
- License MIT. 0 stars. Created 2026-10-09. Python 3.10+, packaged as a wheel with console
  scripts `cockpit-mcp`, `cockpit-bridge`, `cockpit-js-parser`, `cockpit-list-tools`.
- Author's own framing: *"This is more or less a vibe-coded project!"*
- Pipeline: `cockpit_list_tools.py` logs into a live Cockpit like a browser (WebSocket handshake +
  `manifests.json`) and downloads the page JS bundles → `cockpit_js_parser.py` walks the syntax tree
  with **python-tree-sitter + tree-sitter-javascript** and recovers every bridge-mutating call site
  (`cockpit.spawn`, dbus calls, proxy calls, file writes) as JSON records, carrying the `superuser`
  requirement, stdin payload and exact argv → `cockpit_mcp_server_ng.py` models/dedupes/renders →
  `cockpit_bridge.py` performs the calls over the cockpit-bridge session WebSocket, no browser.
- MCP tools: `cockpit_server`, `cockpit_overview`, `cockpit_parse`, `cockpit_records`,
  `cockpit_describe_record`, `cockpit_invoke`, `cockpit_refresh`. Mutating plans are shown first
  and only run with `confirm=true`.
- Rationale for static parsing over a hand-written recipe table (worth quoting): a recipe table only
  knows what its author transcribed; static parsing scales to **every** Cockpit package, stays in
  sync for free when Cockpit changes its commands, captures privilege/argv correctly, and has one
  less moving part. Trade-off stated as "honesty, not capability".
- **The crucial finding, in the author's words:** *"it turned out that the javascript bundles do not
  ship machine readable actions like `add_user` but are just wrapped around `useradd`, which is then
  executed on the host. So for an agent it doesn't make sense to call these commands through the
  cockpit, it's better to call them directly over `ssh` and the detection of available tools is
  better suited through a coding harness."*
- **Verdict: the idea is abandoned by its own author**, but this is the single most important
  technical input for our design decision. Cockpit is **not** a semantic API. There is no
  machine-readable catalogue of admin actions; the bundles contain raw shell command lines. Any
  "MCP server for Cockpit" that claims to expose curated actions is inventing that layer itself.
  The parser approach is still a viable (and novel) way to *discover* what a host can do.

---

## Group C — generic Linux/sysadmin MCP servers (no Cockpit, the alternative approach)

Listed because if Cockpit turns out to be a poor API layer (see B2), these are what you would use
instead. None of them knows about Cockpit.

| Project | Notes |
|---|---|
| `ranglust/linux-info-mcp` | MIT, Python. Read-only diagnostics over SSH, **79 tools across 18 modules** (files, `read_file`, `find_files`, `read_binary`, ...). |
| `lacs-project/sysknife` | Rust. Sysadmin via **typed actions instead of shell strings**, signed audit chain, human approval receipts. Closest philosophical match to "curated actions". |
| `rintaro-s/systerd-lite` | "AI-native Linux OS core", 200+ control tools: processes, security, containers, self-editing. Rated quality D, maintenance stale. |
| `wunderous/opute-host-agent` | 138 typed schema-checked tools (Incus, K3s, Helm, PostgreSQL/CloudNativePG, OCI registry, Cloudflare/Tailscale tunnels). Read-only until allowed; binds 127.0.0.1; bearer token or OAuth. |
| `Mohabdo21/linux-mcp` | Go. Real-time CPU/memory/disk/network/processes/Docker/systemd/security audit over STDIO. |
| `martindai/linux-mcp-server` | Spring Boot + Spring AI, shell execution on local or remote Linux hosts. |
| `guolisen/mcp_lcu_server` | Python, "MCP Linux Common Utility Server". |
| `tim00r/remote-terminal` | MCP server for remote Linux server management, Claude runs bash commands. |
| `xkiranj/linux-command-mcp` | Remote execution of Linux commands. |
| MCP SSH Manager (JS, ~553★) | Multiple SSH servers: commands, file transfer/rsync, DB dumps, backups, health monitoring, tunnels, per-server security modes. |
| `Blacksp1d3r/runner-mcp` | Alpha. Security-first: you declare the projects/operations that exist, the AI picks from bounded capabilities instead of supplying arbitrary shell/paths/service names. Alpha, "AIfordable". |
| `venkateswarisudalai/agentgate` | Governance control plane in front of any MCP-speaking agent: policy, approval, kill-switch, audit, rollback plan. Not a Cockpit thing, but the "safe prod access" pattern. |

Directory/index sources worth re-checking later: `opsmcp.dev` (grades IT/sysadmin MCP servers by
what tools can change and who maintains them), `mcpcheck.net/mcp-for/linux` (46 Linux servers),
`awesome-mcp.tools/category/command-line`, `TensorBlock/awesome-mcp-servers`,
`agenticdevops/awesome-devops-mcp`, `agentmods.dev/mcp/tag/homelab`.

---

## Group D — name collisions, explicitly rejected

Everything below matched the search but is **unrelated** to the Cockpit server dashboard. Recorded
so we do not waste a second search on them later.

Coding-agent "cockpits" (tmux/session dashboards for Claude Code / Codex, most with their own MCP
server, none about Linux administration): `alexjbarnes/cockpit`, `quaresc/cockpit`,
`cockpit-dev/cockpit` (Flutter E2E testing), `chutingyean/Agent-Cockpit` (research whiteboard),
`daronyondem/agent-cockpit`, `goodguy1963/Copilot-Cockpit` (VS Code), `shmuelix/claude-cockpit`
(kanban), `vinicius1209/cockpit`, `dofunc/subagent-cockpit-mcp`, `reybenbaq/projects-cockpit-mcp`,
`izzatum/claude-code-cockpit`, `earlyadopter/project-cockpit`, `Bloxperts/llm-cockpit` (Ollama UI),
`MrRolid/paperclip-board-cockpit`, `FlyCockpit/context` (dependency answers),
`cskwork/streamdeck-agent-cockpit`, `conductormcp.com`.

Products/commercial with the same word: `cockpit.vep.sh` (Cockpit by VEP), `cockpitai.dev`
(CockpitAI), `opencockpit.dev`, `aidash.dev`, `cockpit.codestz.dev`, `marcinparda/cockpit-api`
(budget/tasks/vikunja), `cockpilot.si`, `cobaltcockpit.dev`, `openITCOCKPIT/openITCOCKPIT-MCP-Server`
(Nagios-family monitoring), **Cockpit CMS** (headless CMS, vinkius.com writeups), **Cockpit ITSM**
(ITSM SaaS with OpenAI/Mistral/Anthropic/Ollama options), Cisco Modeling Labs MCP server.

---

## Summary table

| # | Project | Cockpit UI plugin | MCP server | MCP client | Multi-host | Maturity / traction |
|---|---|---|---|---|---|---|
| A1 | `hans00/cockpit-copilot-agent` | ✅ | ✅ local | ✅ stdio+HTTP | ❌ (planned) | small, very well documented |
| A2 | `ShaoRou459/CockpitAgent` | ✅ | ❌ | ❌ | ❌ | small, most user-visible |
| A3 | `mcathereal/cockpit-ai-assistant` | ✅ | ✅ stdlib | ✅ HTTP | ❌ | 0 stars, no build step |
| A4 | `rsimai/cockpit-chat` | ✅ | ❌ (external `mcphost`) | ✅ (via mcphost) | ❌ | 0 stars, no approvals |
| A5 | `rsimai/mcphost-example-cockpit` | ✅ | ❌ | ✅ | ❌ | spike |
| B1 | `bmericc/cockpit-mcp-gateway` | ❌ | ✅ HTTP+OAuth | – | ✅ | most complete MCP side, active |
| B2 | `mslacken/cockpit-mcp` | ❌ | ✅ stdio | – | ❌ | author abandoned the idea |
| A6 | `Oday-alt/cockpit-ollama` | ✅ | ❌ | ❌ | ❌ | wrong direction |

## Reading of the landscape

1. **The niche is real but tiny.** Only six projects put an LLM inside the Cockpit dashboard, all
   under ~5 stars, all created between 2025-12 and 2026-09. Nothing official from
   `cockpit-project`. No upstream discussion of an AI/MCP feature was found in the Cockpit repo.
2. **Nothing combines all three** of: Cockpit UI plugin, MCP in both directions, multi-host. A1 and
   B1 are the two halves of that combination and neither crosses over.
3. **The hard technical question is already answered, negatively:** Cockpit exposes no semantic
   action API (B2). So "expose Cockpit as MCP tools" is really "expose the Linux host as MCP tools,
   using Cockpit's auth/privilege/bridge as the transport" — which is exactly what B1 does.
4. **Safety is where the field is weakest.** A4 has no approval flow at all; A2/A3/B1 all reinvent
   their own risk tiers, blocklists and redaction. Only B1 has a real audit log, and only A1 has a
   written plan for verification and rollback.
5. **Reuse candidates for our own work:** B2's tree-sitter approach for *discovering* host actions;
   B1's connection-order (Cockpit → SSH tunnel → SSH) + OAuth + audit design; A1's tool decomposition
   (systemd/packages/disks/files/network/users/logs) and its ROADMAP; A2's redaction + risk tiers +
   visible terminal; A3's "no build step, stdlib only" plugin minimalism.

## Open questions for the user (needed before designing anything)

1. Do you want the LLM **inside the Cockpit web UI** (chat panel in the dashboard), or an **MCP
   server** that your external client (Claude/Cursor/...) connects to — or both?
2. Single host, or a fleet of servers?
3. Which model/provider: local (Ollama/vLLM) or cloud API? Must it work without internet?
4. Read-only observation, or may it change the host? What needs human approval?
5. Target distribution (Debian/Ubuntu/Fedora/RHEL) and Cockpit version.
6. Do you want to build on one of the above (fork A1 or A3), or start clean and borrow ideas?

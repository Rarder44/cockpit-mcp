# 02 — Structure

Nothing is built yet. Current contents are research/analysis documents and the tooling used to
produce them.

## Root

| File | What it is |
|---|---|
| `RESEARCH-existing-projects.md` | Survey of every existing project touching Cockpit + LLM/MCP, with a match analysis and the rejected name-collisions. |
| `DESIGN-analysis.md` | The user's spec (R1–R8) checked against reality: why the MCP server cannot live in the plugin, the privilege-tier problem, the approval-mode protocol problems. |
| `ANALYSIS-sandbox-and-transport.md` | Answers on transport (`stream`/`unix` channel, no polling), the read-only sandbox choice, and the **measured** test results. |

## `daemon/`

The host-side process. Phase 1: MCP endpoint, history, one tool.

| File | What it is |
|---|---|
| `main.py` | Entry point: config → database → control socket → MCP endpoint. Page-set settings (tier/mode, socket switch, token, and since issue 60 `writable_paths`) are re-applied over the config defaults at startup. `python3 -m daemon.main [config.ini]` |
| `config.py` | Reads `config.ini`; one assert per key with a message saying what to fix. `python3 daemon/config.py [file]` checks it without starting anything. |
| `db.py` | SQLite history. Inline SQL, `CREATE TABLE IF NOT EXISTS`, parameters everywhere. One lock guards all access because the HTTP server uses one thread per request. `connections` also carries the per-connection container permissions of issue 52 (`read_list`, `write_list`, `can_create`, added by ALTER on old databases) and the issue-67 grant columns (`extra_writable`, `docker_access`). `priv_requests` is the issue-67 privilege-request queue: own table, own lifecycle, deliberately NOT the calls history. |
| `executor.py` | `run()` → `Result(exit_code, output, duration_ms)`. Never raises. **Phase 1 runs unsandboxed**; the `tier` argument is already there for phase 2. |
| `mcp_http.py` | MCP over Streamable HTTP, by hand. Four methods; POST answered with plain JSON, no SSE stream (GET returns 405, which the spec allows). Four tools: `run_command`, `download_file`, `upload_file` (issue 51: content rides on stdin; uploads are gated to user/admin, the sandbox decides the folders for them), `request_privilege` (issue 67: no history row, no sandbox - it parks on the privilege queue and the outcome is a tool result). |
| `control.py` | Unix socket for the Cockpit page, one JSON object per line: `status`, `recent`, `get`, `search`, `pending`, `approve`, `reject`, `connections`, `add_connection`, `update_connection`, `revoke_connection`, `container_list`, `container_policy`, `set_container_policy`, `priv_requests`, `priv_decide`, `watch`. `watch` pushes events so the page never polls. `set_settings` persists the page's settings — tier/mode, the socket switch, and since issue 60 `writable_paths` (a list of strings, trimmed; no denylist: `/` goes through as the operator asks). Issue 64: a `writable_paths` change also re-applies the saved container policy (the shared filters carry the new bind allowlist) and drops every per-connection proxy so the next run rebuilds it. Issue 67: `priv_decide` applies the grant BEFORE waking the parked model thread, so the privilege is in effect when the model reads its outcome. Refuses to start if another daemon already answers on the socket. |
| `sandbox.py` | Turns a tier into the argv that contains the command. Raises `SandboxError` rather than weakening: no bubblewrap means the read-only tier refuses to run. Hides the Docker/Podman runtime sockets unless the operator enabled them on the page (issue 27); when enabled, binds the read-only proxy over `/run/docker.sock` (issue 44); punches the whole containerd directory in both states (issues 46, 49 — its shim sockets control containers); punches `/run/dbus` and `/run/cockpit-mcp` in every sandbox (issues 27, 45) and every `/run/user/*` dir (issue 63 — a rootless Docker socket at `/run/user/<uid>/docker.sock` was measured visible AND connectable from the sandbox); masks `/proc/sysrq-trigger` with /dev/null (issue 61). Drops the issue 61 capability family from the read-only sandbox (cap_kill plus SYS_ADMIN, SYS_MODULE, SETPCAP, MKNOD, RAWIO, SYS_BOOT): kept, they allowed remounting the ro root rw and mknodding raw device nodes — both measured escapes (issue 61). |
| `docker_ro_proxy.py` | Read-only relays for the exposed container sockets (issues 44, 48): one generic `Proxy` class (path + target + allowlist + name), a docker instance and a podman instance; allowlisted GET/HEAD go to the real daemon, everything else gets 403; one request per connection, pipelined bytes dropped. The podman listener only starts when a `podman.sock` service socket exists. Issue 52: `ContainerFilter` (read/write lists of container names, ids or compose projects + a create flag + a hidden set) and `sock_for()`/`close_for_connection()` — filtered connections get a per-connection proxy: the list answer is rewritten, non-listed containers 404, writes/exec/create are gated. Plus `apply_policy()`/`list_containers()` for the page's Docker policy section. Issue 54: the system policy's default is read-write (`default_rw` + an explicit read-only set `ro`); per-connection filters keep the restrictive default. Issue 56: `GET /images/<name>/json` (image inspect - what compose/pull ask first) follows the create/pull checkbox; the image list (`images/json`) stays unconditional. Issue 57: `GET /networks/<id>` (network inspect - compose's next step) is relayed through `scrub_network()`, which strips hidden containers from the answer's Containers map so they cannot leak; fail closed (502) if a hidden set exists and the body is not JSON. Issue 64: the create-time bind filter - `ContainerFilter.check_create()` inspects a create body (the writable-paths list, `bind_roots`, is the allowlist; subfolders count, named volumes pass) and refuses with 403 + a log line anything reaching the host outside it (binds outside the list, privileged, cap-add, devices outside the list — issue 66: devices UNDER the list are allowed, the operator's GPU rule — host namespaces, security-opt, sysctls, non-default runtime, volumes-from a container this proxy did not create); refuse, never strip. `apply_policy()` takes the list, `sock_for()` passes it to per-connection filters, `close_all_connections()` drops them when the gear list changes. |
| `approval.py` | The queue of parked calls, keyed by the history row id. The decision is written to `calls.approval`, so queue and history cannot drift. |
| `privilege.py` | Issue 67: the privilege-request queue and the grant. The model asks for a permission it lacks (`writable_path`, `docker_sockets`, `create_containers`, `container_read`, `container_write`); the request parks like an approval-mode command (same timeout), the page decides via `priv_decide`, and `apply_grant()` lands the grant on the CALLER's scope: a named connection's row (the issue-52 columns + `extra_writable`/`docker_access`) or, for the system token, system-wide (the issue-60 list, the issue-27 switch, the issue-52 policy — a container target resolves to full ids via the live list, an unresolvable one is stored as a name rule). Identical pending requests are deduplicated; bad arguments are refused before anything is parked. |

## `tests/`

Plain scripts, one feature each, fail fast, no framework. See `05-RUN-AND-TEST.md`.

| File | Feature |
|---|---|
| `test_history.py` | a command that ran is in the history, with its outcome and truncation |
| `test_mcp_tools.py` | an MCP client can handshake, list the tool, run a command, and get failures as results |
| `test_control_socket.py` | the page can read the history over the unix socket, a second daemon cannot steal the socket, and the socket is connectable by non-root (issue 19) |
| `test_writable_paths.py` | the writable-path exceptions (issue 60): set_settings echoes, trims and persists them, a tier-only change keeps them, `/` and an empty list are accepted, a non-list is refused (`python3 tests/test_writable_paths.py`, no root needed) |
| `test_daemon_log.py` | the daemon tees its output to `[daemon] log_path` (0644) so the page can show it; an old config.ini without the key still loads (issue 20) |
| `test_sandbox.py` | the tiers contain the command — **needs root** to mean anything; includes the issue 61 remount/mknod regression checks and the issue 63 user-runtime-dir punch |
| `test_user_name.py` | the dedicated sandbox account name resolves to a uid, with the legacy `user_uid` as fallback (`python3 tests/test_user_name.py`) |
| `test_docker_ro_proxy.py` | the read-only Docker proxy: allowlisted GETs relay, writes 403 and never reach the fake dockerd, pipelined smuggle dropped (issue 64 moved the smuggling probe to `images/create`: a create body is now inspected, unparseable = refused) (`python3 tests/test_docker_ro_proxy.py`, no root/docker needed) |
| `test_container_filter.py` | the per-connection container filter (issue 52): read list rewrites `containers/json` and 404s the rest, compose-project entries cover the group, write list gates lifecycle ops, exec-id and created-id bookkeeping, create flag gates run/pull, fail-closed on an unparseable list, `sock_for` cache; issue 64: the create-time bind filter (allowed/denied binds, subfolders, symlink escape, named volumes, each escape hatch refused, volumes-from, 403 + nothing forwarded) (`python3 tests/test_container_filter.py`, no root/docker needed) |
| `test_approval.py` | park, approve, reject with a reason, timeout |
| `test_privilege.py` | the privilege requests (issue 67) end to end on a temp db: park/decide/timeout, the system-scope grants (writable paths, sockets switch, create flag, per-container decisions with id resolution and the name-rule fallback), the connection-scope grants landing on their own columns, dedup, validation, and the real HTTP tool call (`python3 tests/test_privilege.py`, no root/docker needed — the container list is pinned) |
| `test_plugin_priv.js` | the privilege banner on the page (issue 67): hidden while nothing waits, spelled-out rows while something does, `priv_decide` on click, and it never touches the task-approval zone (`node tests/test_plugin_priv.js`) |
| `test_install_probe.js` | the daemon-down Install button's probe (issue 68): `test -f` through a spawn (hand-fired promises), first existing candidate wins, the user-local candidate is probed when cockpit.user() answers, and the "not found" message carries the release one-liner (`node tests/test_install_probe.js`) |
| `test_identity.py` | the token decides the tier; two clients, same command, different results |
| `test_integration.py` | the whole loop against the **real daemon**, no mocks |
| `test_plugin.js` | the page logic against a stubbed `cockpit` and DOM (`node tests/test_plugin.js`) |
| `test_update.js` | the page's auto-update logic (check, button state, install — issue 30: no banner, the button installs) against a stubbed spawn — no network, nothing installed (`node tests/test_update.js`) |
| `test_system_token.py` | the whole system has ONE Bearer token (shown again, regenerable) and system-wide tier/mode that persist (`python3 tests/test_system_token.py`) |
| `test_generate_install.sh` | the release artifacts: zip entries, VERSION/REPO injection, pure installer contents (`bash tests/test_generate_install.sh`) |
| `test_daemon_install.sh` | install.sh puts the daemon where `-m daemon.main` finds it (daemon/ subdir, not flat), refreshes an existing install instead of skipping it, restarts the service, and is valid POSIX sh (`bash tests/test_daemon_install.sh`) |

## `plugin/`

The Cockpit page. No build step — copy the directory and it works.

| File | What it is |
|---|---|
| `manifest.json` | Registers the page in the dashboard under the label **MCP**, requires Cockpit >= 265. |
| `version.js` | `VERSION` / `UPDATE_REPO` constants. Always `"dev"`/empty in the repo; injected by `tools/generate_install.sh` at release time. A dev copy never offers an update. |
| `index.html` | The page (issue 24 layout, updated in issue 25): top bar (status dot, branding, the system TOKEN box with copy/regenerate, the MCP ADDRESS box with copy, search, reload, the updates BUTTON which carries its own state text — blue "Install update vN" and a second click installs, issue 30), the PRIVILEGE-REQUEST banner (issue 67: yellow, 36px triangle-with-exclamation icon, visible ONLY while a request waits — it sits under the top bar and shares nothing with the task-approval zone), a small settings panel pinned to the right border area of the screen with the two system dropdowns (tier, mode) — a gear between the filesystem label and its dropdown opens the writable-paths window (issue 60: textarea, one path per line, Save/Cancel) — and a Docker/Podman socket switch with a danger line under it (issue 27, layout reworked in issue 31: commands full width like the Monlog page, panel floats in the right margin), a failure-only banner, the commands table (each row carries a small date and time column next to the command), approvals, collapsed daemon log, install log. The MCP clients card (issue 52's per-connection named tokens) was added and then REMOVED at the operator's request — it must not come back; the container policy lives in the Docker section of the settings. The yellow update banner is gone too. |
| `app.js` | One `stream` channel to the daemon's unix socket. The commands table is oldest-first and stays pinned to the bottom (unless the operator scrolled up); rows expand into cards with the full command/output and copy buttons; per-row delete; approvals show tier/mode chips left and accept/refuse right, plus Approve all / Deny all for the whole queue (issue 26). Issue 67: `privReqs` is a separate map with its own events (`priv_pending`/`priv_resolved`), its own connect-time fetch (`priv_requests`) and its own banner renderer (`renderPriv`); decisions leave as `priv_decide`, never as `approve`/`reject`, so the two zones cannot leak into each other. Issue 68: the daemon-down Install button probes the package directories with `test -f` through `cockpit.spawn` — NOT `cockpit.file().read()`, which on the cockpit Python bridge RESOLVES on a missing file and proved nothing; first existing candidate wins, and the "installer not found" message carries the release curl one-liner when UPDATE_REPO is known. Settings dropdowns send `set_settings`; the token box reads/regenerates via `token`/`regenerate_token`; the address box is filled from the `settings` response's `mcp_url` (0.0.0.0 is swapped for the page hostname); the Docker/Podman switch (`#set-docker`) rides with `set_settings` and shows a danger line when on (issue 27) — the WHOLE block (checkbox + danger line + policy section) hides at the read-write/admin tier, where the switch is bypassed anyway, and the checkbox state is kept for the round trip (issue 59); when on, the Docker policy section appears under it (issue 52 UI): General (create flag) + Containers (live list grouped by compose project, hidden/read/read-write dropdowns, apply-to-all); containers with no saved decision show read-write selected because that IS their state (issue 54), and a refresh button re-fetches the list — display only, the daemon's default needs no GUI round-trip — plus a 3s auto-poll while the section is open (issue 55): armed only while the switch is on, and re-rendering happens only when the content changed, so the marquees never restart. Also: install offer when the daemon is down, GitHub update check — its state (green up-to-date / yellow checking / blue update) lives in the button itself. Issue 60: `syncPathsUi()` is the single source of truth for the gear's visibility (read-only and user tiers; admin hides it and closes the window), `writablePaths` mirrors the settings reply, and Save sends `set_settings` with ONLY `writable_paths` so tier/mode/socket are kept. NOTE: the MCP clients handlers are commented out — the operator does not want per-client names; the daemon-side commands remain for CLI use. |
| `style.css` | The whole look (issue 23): CSS variables, cards on a soft grey background, sticky table header, alternating rows, state chips. |
| `install.sh` | Installs the daemon: package manager detection, dependencies, directories, config, systemd unit (written with `systemctl restart`, never a no-op `start`), and the daemon code in `/usr/share/cockpit-mcp-daemon/daemon/` — copied from the sibling `daemon/` when there is one (release zip, source tree), otherwise downloaded from the latest release EVERY time, so updates really refresh the daemon (issue 21). POSIX `sh`, no bash. `--dry-run` for testing. |
| `icon.svg` | The menu icon referenced by the manifest. |

## `tools/`

| Script | Purpose |
|---|---|
| `extract-rpm.py` | Extract an RPM without root and without `cpio`/`bsdtar`: `rpm2cpio` piped into a small newc reader. Fedora pads to a 4-byte boundary, not newc's 2. `python3 tools/extract-rpm.py <rpm> <outdir>` |
| `sandbox-test.sh` | Verifies the read-only bwrap sandbox: write blocking, the private `/proc` view (issue 53), unix-socket connect (the D-Bus hole) with a control case, the `/proc/<pid>/root` escape probes, resource limits. `BWRAP=/path/to/bwrap tools/sandbox-test.sh`. Must be run by `bash` (uses arrays) and, for meaningful results, as root. |
| `remote-sandbox-test.sh` | Runs the suite on the target container over ssh: installs bubblewrap/python3/bash, uploads the suite, runs it as root. `tools/remote-sandbox-test.sh` |
| `probe-proc-write.sh` + `probe-proc-remote.sh` | Which bwrap option actually stops root writing through `/proc`. The payload half is scp'd because heredocs do not survive sshpass. `tools/probe-proc-write.sh` |
| `probe-capkill-remote.sh` | Tests whether `CAP_KILL` can be dropped while keeping read access. Victim must be owned by a **different** uid, else `kill` succeeds anyway. `tools/probe-capkill-remote.sh` (needs `libcap-utils`, `setpriv`) |
| `probe-killfix-remote.sh` | Measured the fix for the signal hole (issues/sandbox-can-signal-root-host-processes.md): four variants side by side, won by `--unshare-pid`. `tools/probe-killfix-remote.sh` |
| `probe-remount-remote.sh` | Measures the issue 61 escape (remount rw with CAP_SYS_ADMIN kept), the mknod raw-device hole, the fix's cap gate, the nested-user-ns trick, sysrq-trigger, and the deployed state on the target. Payload rides as base64 so it works with sshpass OR ssh-run.py. `tools/probe-remount-remote.sh` (as root on the target) |
| `wt-persist-remote.sh` | Runs the LLM's persistence script (issue 61 evidence: direct write, docker bind-mount fallback) against the current sandbox: control outside must succeed, both write paths inside the read_only tier must fail and leave no marker. `tools/wt-persist-remote.sh [/path/file]` |
| `wt-write-remote.sh` | Runs the LLM's write-path kit (issue 61 evidence) against the current sandbox: wt-env (read-only context: view, ns ids, device nodes, fs health, docker) outside and inside, then wt-write (direct, sed -i, container-bind, readback, remount by mountpoint, remount by device path) as control outside and probe inside the read_only tier — every write/remount probe must fail and leave no dot-file. `tools/wt-write-remote.sh [/path/dir]` |
| `probe-recipe-remote.sh` | Verifies the final read-only argument list, including that the `--tmpfs /run/dbus` punch must be conditional. Run as root on the target. |
| `generate_install.sh` | Builds the release artifacts in `dist/`: `install.sh` (pure installer, only its VERSION/REPO lines change per release) and `cockpit-mcp-vN.zip` (plugin + daemon + config, VERSION/UPDATE_REPO injected). Port of cockpit-avahi's tool. `bash tools/generate_install.sh [-V N] [-R owner/repo]` |
| `remote.env` / `remote.env.example` | Credentials for the remote test/probe scripts (HOST/PORT/USER/PASS). The real `remote.env` is gitignored; the example is the template to copy. |
| `remote-status.sh` | Runs a command on the target as root for diagnostics (default: cockpit-mcp service status + journal). `tools/remote-status.sh "systemctl status cockpit-mcp"` |
| `ssh-run.py` | sshpass substitute (no sshpass on this box): runs a command over ssh feeding the password from `tools/remote.env` via a pty. `python3 tools/ssh-run.py "hostname"` (issue 35) |
| `mcp-timing-test.py` | Launches K MCP commands at once and measures each answer time mechanically, token read from the local db. `python3 tools/mcp-timing-test.py` on the Cockpit host (approval-latency audit) |

## `.github/workflows/`

| File | What it is |
|---|---|
| `release.yml` | On every push to `main`: version = last GitHub release + 1 (via `gh api` with the `CI_PAT` secret), skipped when `plugin/`, `daemon/` and `config-DEFAULT.ini` did not change, then runs `generate_install.sh` and publishes the release `vN` with `install.sh` + `cockpit-mcp-vN.zip`. |

## `issues/`

| File | State |
|---|---|
| `_current.MD` | Name of the issue being worked on. |
| `completed/01-survey-existing-projects.md` | Done — the survey. |
| `completed/02-analyze-feasibility-of-spec.md` | Done — feasibility of R1–R8. |
| `completed/03-answers-sandbox-and-transport.md` | Done — transport, sandbox, auto-mode decisions. |
| `completed/04-run-sandbox-tests.md` | Done on an unprivileged container — three checks needed a real target. |
| `completed/05-run-tests-as-root-on-target.md` | Done — 21 PASS / 1 FAIL / 2 SKIP as root; two design assumptions corrected. |
| `06-self-installing-daemon.md` | Superseded — implemented as phase 6 (see `completed/13-phase6-self-install.md`). |
| `15-auto-update-from-github.md` | Auto-update from GitHub releases (port of cockpit-avahi's mechanism): workflow + generate_install.sh + page banner. |

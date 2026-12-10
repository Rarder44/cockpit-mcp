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
| `main.py` | Entry point: config → database → control socket → MCP endpoint. `python3 -m daemon.main [config.ini]` |
| `config.py` | Reads `config.ini`; one assert per key with a message saying what to fix. `python3 daemon/config.py [file]` checks it without starting anything. |
| `db.py` | SQLite history. Inline SQL, `CREATE TABLE IF NOT EXISTS`, parameters everywhere. One lock guards all access because the HTTP server uses one thread per request. |
| `executor.py` | `run()` → `Result(exit_code, output, duration_ms)`. Never raises. **Phase 1 runs unsandboxed**; the `tier` argument is already there for phase 2. |
| `mcp_http.py` | MCP over Streamable HTTP, by hand. Four methods; POST answered with plain JSON, no SSE stream (GET returns 405, which the spec allows). |
| `control.py` | Unix socket for the Cockpit page, one JSON object per line: `status`, `recent`, `get`, `search`. Approve/reject arrive in phase 3. |

## `tests/`

Plain scripts, one feature each, fail fast, no framework. See `05-RUN-AND-TEST.md`.

| File | Feature |
|---|---|
| `test_history.py` | a command that ran is in the history, with its outcome and truncation |
| `test_mcp_tools.py` | an MCP client can handshake, list the tool, run a command, and get failures as results |
| `test_control_socket.py` | the page can read the history over the unix socket |

## `tools/`

| Script | Purpose |
|---|---|
| `extract-rpm.py` | Extract an RPM without root and without `cpio`/`bsdtar`: `rpm2cpio` piped into a small newc reader. Fedora pads to a 4-byte boundary, not newc's 2. `python3 tools/extract-rpm.py <rpm> <outdir>` |
| `sandbox-test.sh` | Verifies the read-only bwrap sandbox: write blocking, "exact view" of the host, unix-socket connect (the D-Bus hole) with a control case, resource limits. `BWRAP=/path/to/bwrap tools/sandbox-test.sh`. Must be run by `bash` (uses arrays) and, for meaningful results, as root. |
| `remote-sandbox-test.sh` | Runs the suite on the target container over ssh: installs bubblewrap/python3/bash, uploads the suite, runs it as root. `tools/remote-sandbox-test.sh` |
| `probe-proc-write.sh` + `probe-proc-remote.sh` | Which bwrap option actually stops root writing through `/proc`. The payload half is scp'd because heredocs do not survive sshpass. `tools/probe-proc-write.sh` |
| `probe-capkill-remote.sh` | Tests whether `CAP_KILL` can be dropped while keeping read access. Victim must be owned by a **different** uid, else `kill` succeeds anyway. `tools/probe-capkill-remote.sh` (needs `libcap-utils`, `setpriv`) |
| `probe-recipe-remote.sh` | Verifies the final read-only argument list, including that the `--tmpfs /run/dbus` punch must be conditional. Run as root on the target. |

## `issues/`

| File | State |
|---|---|
| `_current.MD` | Name of the issue being worked on. |
| `completed/01-survey-existing-projects.md` | Done — the survey. |
| `completed/02-analyze-feasibility-of-spec.md` | Done — feasibility of R1–R8. |
| `completed/03-answers-sandbox-and-transport.md` | Done — transport, sandbox, auto-mode decisions. |
| `completed/04-run-sandbox-tests.md` | Done on an unprivileged container — three checks needed a real target. |
| `completed/05-run-tests-as-root-on-target.md` | Done — 21 PASS / 1 FAIL / 2 SKIP as root; two design assumptions corrected. |
| `06-self-installing-daemon.md` | **Open** — the plugin must install the daemon itself on first run. Nothing implemented yet. |

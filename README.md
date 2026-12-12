# cockpit-mcp

A [Cockpit](https://cockpit-project.org) plugin that lets a language model run commands on a Linux
host over [MCP](https://modelcontextprotocol.io), with the operator in control of what it may touch.

The plugin adds a page to the Cockpit dashboard. Behind it, a daemon acts as an **MCP server**: an
assistant running elsewhere — Claude, or a local model — connects to it and works on the host. The
page shows every command the model asked for and its output, and in approval mode a human decides.

```
external LLM  --MCP-->  daemon (systemd service)  <--unix socket--  Cockpit page
                        - MCP server                  stream channel   - command list
                        - tier/mode per client        (bidirectional,  - approve/reject
                        - bwrap sandbox executor      so push,          - history search
                        - SQLite history               no polling)     - mode banner
                        - approval queue
```

## What it gives you

- **Three privilege tiers.** `read_only` runs as root inside a bubblewrap sandbox: it can read
  anything on the host but writes fail with `EROFS` from the kernel, `CAP_KILL` is dropped, and the
  sandbox gets its own PID namespace so host processes cannot be signalled at all. `user` runs as
  a dedicated system account (`cockpit-mcp`, created by the installer): no supplementary groups,
  and the only writable place is its own home — never the operator's personal files.
  `admin` is unsandboxed.
- **Container sockets stay hidden unless the operator enables them on the page** (issue 27). When
  enabled, the sandbox's `/run/docker.sock` is not the real socket but a **read-only proxy** owned
  by the daemon (issue 44): GET requests on an allowlist (ps, images, logs, inspect, events, …)
  are relayed, everything else gets a 403 without reaching Docker, and pipelined smuggle attempts
  are dropped. Your own `docker` CLI on the host is unaffected. Podman is masked **per entry**
  even when enabled (issue 48): whatever squats in `/run/podman` — measured: netavark's
  `nv-proxy.sock`, a private-protocol socket no proxy can filter — stays hidden; only a real
  `podman.sock` service socket gets the same read-only treatment, and only if the podman service
  exists. The **containerd** directory is punched in both states (issues 46, 49): it has no
  read-only proxy, and full containerd control — including the per-container shim sockets under
  `s/` — would be worse than the filtered Docker API. The daemon's
  own control socket directory is punched inside every sandbox (issue 45): it carries the Bearer
  token and the approve/reject controls without authentication, and sandboxed commands have no
  need for it.
- **Per-connection container permissions** (issue 52). Each registered MCP client can be limited
  to a subset of containers, by name, id (prefix) or compose project (the whole group). Three
  privileges per token: a **read** list (the model only sees those containers — the list answers
  only with them, everything else looks like it does not exist), a **write** list (lifecycle ops,
  `docker cp` and exec on those containers only), and a **create** flag (run/pull-style
  operations that are not scoped to one container). Filtered clients get their own proxy socket;
  a token with empty lists keeps seeing everything, as before. `events` passes through unfiltered
  on purpose. Containers that appear AFTER the connection starts — e.g. created by the model with
  the create flag, before the page knows about them — get full read-write by default; only the
  containers that already existed are held to the lists. The page controls this through the
  Docker/Podman policy section (per-container hidden / read / read-write + the create flag);
  the per-token mechanism stays on the daemon side for CLI use, with no page UI (the operator
  does not want per-client names). The SYSTEM policy (the page's) has one more rule (issue 54):
  a container with NO saved decision is read-write — that is the standard, right after creation
  and forever; an explicit read or hidden decision wins from the moment it is set. Enforcement
  lives in the daemon alone; the page only displays and records decisions (the list auto-refreshes
  every 3s while the section is open, with a button for on-demand re-fetching; nothing about
  rights waits for the page either way).
- **Two execution modes.** `auto` runs commands immediately. `approval` parks each one until a human
  decides on the page, with an optional typed reason that goes back to the model verbatim.
- **A complete history.** Every command, its arguments, tier, mode, decision, exit code and output,
  searchable from the page.
- **File transfer.** Two more MCP tools: `download_file` (any tier — the sandbox decides what is
  readable) and `upload_file` (user/admin only; the tier's sandbox decides the folders, and
  read_only is refused because its writable folders are ephemeral scratch). Issue 51.
- **Per-client identity.** A token decides a client's tier and mode; the token is shown once and
  never stored.

Containment comes from the mount view, **not** from classifying commands. That is deliberate: a shell
is Turing-complete, so no allowlist survives `less !sh`. Every option in the sandbox argument list was
measured on real hardware; see `ANALYSIS-sandbox-and-transport.md`.

## Install

One line, from the latest GitHub release:

```sh
curl -fsSL https://github.com/Rarder44/cockpit-mcp/releases/latest/download/install.sh | sudo bash
```

Notes:

- `sudo` must apply to **bash**, not to `curl` — `sudo curl … | bash` does not work, because the `bash` on the right of the pipe still runs as your normal user.
- `install.sh` is a small, pure installer (no embedded data): it downloads the `cockpit-mcp-vN.zip` asset **of the same release the script was taken from** and installs it. Internet access is required at install time.

## Installing from a clone

The plugin has **no build step** — copy the `plugin/` directory into a Cockpit package directory:

```bash
sudo cp -r plugin /usr/share/cockpit/cockpit-mcp
```

Then open the **MCP** page in Cockpit. If the daemon is not installed, the page offers an
**Install** button; pressing it runs `install.sh` as root, which installs `bubblewrap`, creates the
directories and config, writes the systemd unit and starts the daemon. Nothing is installed silently
on page load.

To do it by hand instead:

```bash
sudo plugin/install.sh
cp config-DEFAULT.ini config.ini      # then edit
python3 -m daemon.main config.ini
```

## Updating

Every push to `main` runs `.github/workflows/release.yml`, which publishes a GitHub release
`vN` (N = previous + 1) with two assets: `install.sh` and `cockpit-mcp-vN.zip`. The page checks
the releases of `Rarder44/cockpit-mcp` at startup (and on demand with **Check for updates**); when
a newer version exists a banner offers **Install**, which downloads the release `install.sh` and
runs it as root — it refreshes the plugin, the daemon code and restarts the service, keeping your
`config.ini` and history. Repository copies carry `VERSION = "dev"` and never offer an update; the
constants in `plugin/version.js` are injected by `tools/generate_install.sh` at release time.

## Configuration

`config-DEFAULT.ini` documents every key. The ones that matter:

| key | default | notes |
|---|---|---|
| `http_bind` / `http_port` | `127.0.0.1` / `8765` | loopback by default — with `require_token = false` anyone who can reach the port gets the default tier |
| `default_tier` / `default_mode` | `read_only` / `approval` | what a connection with no token gets |
| `writable_paths` | `/tmp` | changing this changes what "read-only" means |
| `require_token` | `false` | turn it on before exposing the endpoint beyond the local machine |

## Tests

Plain scripts, no framework, one feature each, stopping at the first failure.

```bash
python3 tests/test_history.py         # the command is recorded with its outcome
python3 tests/test_mcp_tools.py       # an MCP client can handshake and run a command
python3 tests/test_file_tools.py      # the download/upload tools through the tier sandbox
python3 tests/test_docker_ro_proxy.py # the read-only container proxies
python3 tests/test_container_filter.py # the per-connection container filter (issue 52)
python3 tests/test_user_name.py       # the dedicated sandbox account resolves
python3 tests/test_sandbox.py         # the tiers contain the command   (needs root)
python3 tests/test_approval.py        # park, approve, reject, timeout
python3 tests/test_control_socket.py  # the page can read the history
python3 tests/test_identity.py        # the token decides the tier
python3 tests/test_integration.py     # the whole loop, real daemon, no mocks
node    tests/test_plugin.js          # the page logic, against a stubbed cockpit
```

`tests/test_sandbox.py` only means something **as root**: as a normal user file permissions already
block most writes and the checks pass for the wrong reason.

```bash
tools/remote-run-tests.sh             # sync to a target host and run everything there
tools/sandbox-test.sh                 # the original sandbox measurements
```

## Reading order for the design

- `ROADMAP.md` — what was built, in what order, and what is deliberately not built.
- `RESEARCH-existing-projects.md` — every existing project in this niche, and why none of them fit.
- `DESIGN-analysis.md` — the requirements checked against reality, including why the MCP server
  cannot live inside the plugin.
- `ANALYSIS-sandbox-and-transport.md` — the measurements behind the sandbox, including two
  assumptions that turned out to be wrong.
- `.AGENTIC_PROGRAMMING/` — overview, structure, how to run and test.
- `issues/` — one file per task, with how each was solved.

## Known limitations

- The approval wait blocks the model's tool call, so a client with a short timeout may abandon it.
  The request/poll shape is the fallback if that happens in practice.
- `--ro-bind / /` drags in every host mount. Verified on a clean container, not on a host with nfs,
  overlayfs or other containers' volumes.
- The systemd unit is written but has not been run under systemd.
- The page has not been rendered inside a real Cockpit; its logic is tested against a stub.
- Redaction of secrets before they reach the history is **not** implemented, by operator decision.

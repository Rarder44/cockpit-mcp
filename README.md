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
- **Container sockets stay hidden unless the operator enables them on the page.** When enabled, the
  sandbox's `/run/docker.sock` is not the real socket but a **read-only proxy** owned by the daemon:
  GET requests on an allowlist (ps, images, logs, inspect, events, …) are relayed, everything else
  gets a 403 without reaching Docker, and pipelined smuggle attempts are dropped. Your own `docker`
  CLI on the host is unaffected. Podman is masked **per entry** even when enabled: whatever squats
  in `/run/podman` — like netavark's `nv-proxy.sock`, a private-protocol socket no proxy can filter
  — stays hidden; only a real `podman.sock` service socket gets the same read-only treatment, and
  only if the podman service exists. The **containerd** directory is punched in both states: it has
  no read-only proxy, and full containerd control — including the per-container shim sockets under
  `s/` — would be worse than the filtered Docker API. The daemon's own control socket directory is
  punched inside every sandbox: it carries the Bearer token and the approve/reject controls without
  authentication, and sandboxed commands have no need for it.
- **Per-connection container permissions.** Each registered MCP client can be limited to a subset
  of containers, by name, id (prefix) or compose project (the whole group). Three privileges per
  token: a **read** list (the model only sees those containers — the list answers only with them,
  everything else looks like it does not exist), a **write** list (lifecycle ops, `docker cp` and
  exec on those containers only), and a **create** flag (run/pull-style operations that are not
  scoped to one container). Filtered clients get their own proxy socket; a token with empty lists
  keeps seeing everything, as before. `events` passes through unfiltered on purpose. Containers
  that appear AFTER the connection starts — e.g. created by the model with the create flag, before
  the page knows about them — get full read-write by default; only the containers that already
  existed are held to the lists. The page controls this through the Docker/Podman policy section
  (per-container hidden / read / read-write + the create flag). The system policy has one more
  rule: a container with NO saved decision is read-write — that is the standard, right after
  creation and forever; an explicit read or hidden decision wins from the moment it is set.
  Enforcement lives in the daemon alone; the page only displays and records decisions (the list
  auto-refreshes every 3s while the section is open, with a button for on-demand re-fetching;
  nothing about rights waits for the page either way).
- **Two execution modes.** `auto` runs commands immediately. `approval` parks each one until a
  human decides on the page, with an optional typed reason that goes back to the model verbatim.
- **A complete history.** Every command, its arguments, tier, mode, decision, exit code and output,
  searchable from the page.
- **File transfer.** Two more MCP tools: `download_file` (any tier — the sandbox decides what is
  readable) and `upload_file` (user/admin only; the tier's sandbox decides the folders, and
  read_only is refused because its writable folders are ephemeral scratch).
- **Per-client identity.** A token decides a client's tier and mode; the token is shown once and
  never stored.

Containment comes from the mount view, **not** from classifying commands. That is deliberate: a
shell is Turing-complete, so no allowlist survives `less !sh`.

## Install

One line, from the latest GitHub release:

```sh
curl -fsSL https://github.com/Rarder44/cockpit-mcp/releases/latest/download/install.sh | sudo bash
```

Notes:

- `sudo` must apply to **bash**, not to `curl` — `sudo curl … | bash` does not work, because the
  `bash` on the right of the pipe still runs as your normal user.
- `install.sh` is a small, pure installer (no embedded data): it downloads the `cockpit-mcp-vN.zip`
  asset **of the same release the script was taken from** and installs it. Internet access is
  required at install time.

The plugin has **no build step** — if you prefer, copy the `plugin/` directory into a Cockpit
package directory (`sudo cp -r plugin /usr/share/cockpit/cockpit-mcp`) and open the **MCP** page in
Cockpit. If the daemon is not installed, the page offers an **Install** button; pressing it runs the
installer as root, which installs `bubblewrap`, creates the directories and config, writes the
systemd unit and starts the daemon. Nothing is installed silently on page load.

## Updating

The page checks the project's GitHub releases at startup (and on demand with **Check for updates**);
when a newer version exists a banner offers **Install**, which downloads the release installer and
runs it as root — it refreshes the plugin, the daemon code and restarts the service, keeping your
`config.ini` and history.

## Configuration

`config-DEFAULT.ini` documents every key. The ones that matter:

| key | default | notes |
|---|---|---|
| `http_bind` / `http_port` | `0.0.0.0` / `8765` | listens on every interface so the address the page shows works from the LAN; set `http_bind = 127.0.0.1` to keep the endpoint on this machine only |
| `require_token` | `true` | every MCP client must present the token from the page's token box — keep it on whenever the endpoint is reachable beyond the local machine |
| `default_tier` / `default_mode` | `read_only` / `approval` | what a connection with no token gets |
| `writable_paths` | `/tmp` | changing this changes what "read-only" means |

## Known limitations

- The approval wait blocks the model's tool call, so a client with a short timeout may abandon it.
- `--ro-bind / /` exposes every host mount to the sandbox (read-only); hosts using nfs, overlayfs
  or other containers' volumes may behave differently.
- Redaction of secrets before they reach the history is not implemented.
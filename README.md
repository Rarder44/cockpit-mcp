# cockpit-mcp

A [Cockpit](https://cockpit-project.org) plugin that lets a language model run commands on a Linux
host over [MCP](https://modelcontextprotocol.io), with the operator in control of what it may touch.
An assistant connects to a daemon on the host; the page shows every command and, in approval mode,
a human decides.

## What it does

- **Three privilege tiers** — `read_only` (bubblewrap sandbox: reads the host, writes fail),
  `user` (a dedicated account, writable only in its own home), `admin` (unsandboxed).
- **Container access off by default** — when enabled it is a read-only, filtered Docker/Podman
  proxy (never the real socket), and you can restrict which containers the model may touch.
- **Approval mode** — each command can wait for a human approve/reject on the page.
- **Privilege requests** — when the model needs a permission it lacks (write to a folder, the
  container sockets, creating containers, access to one container), it can ask; a yellow banner
  on the page shows the request and you accept or decline. Grants apply to the requesting
  connection only.
- **Full history** — every command, output, tier and decision, searchable on the page.
- **File transfer** — `download_file` / `upload_file`, scoped by tier.

## Install

```sh
curl -fsSL https://github.com/Rarder44/cockpit-mcp/releases/latest/download/install.sh | sudo bash
```

## Configuration

`config-DEFAULT.ini` documents every key. The ones that matter:

| key | default | notes |
|---|---|---|
| `http_bind` / `http_port` | `0.0.0.0` / `8765` | `127.0.0.1` to keep the endpoint local |
| `require_token` | `true` | clients present the token from the page |
| `default_tier` / `default_mode` | `read_only` / `approval` | for connections with no token |
| `writable_paths` | `/tmp` | what "read-only" may still write. Editable on the page (the gear next to the filesystem dropdown, issue 60); the page's value persists in the database and wins over this file. Since issue 64 these paths are also the only host folders a created container may bind-mount (subfolders included, issue 64) or pass through as a device (issue 66) |
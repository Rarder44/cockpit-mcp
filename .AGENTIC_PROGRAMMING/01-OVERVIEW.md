# 01 — Overview

## What this is

A Cockpit plugin plus a host-side daemon. The plugin registers a page in the Cockpit dashboard. The
daemon is an **MCP server**: a language model running somewhere else connects to it over MCP and runs
commands on this host. The page shows every command the model asked for, its output, and lets a human
approve or reject what needs approving.

Two controls, chosen per connection:

- **tier** — what the command is allowed to touch: read-only (root in a sandbox, reads anything,
  cannot write or signal), user (own uid, own space writable), admin (unsandboxed).
- **mode** — `auto` (run immediately) or `approval` (a human decides on the page, with an optional
  typed reason returned to the model).

## Why it is two components and not just a plugin

Cockpit offers no server-side extension point: a package is browser JavaScript plus a manifest, and
its channels only go page → host. There is no API for external callers over HTTP, and a browser tab
cannot accept an inbound connection. So the MCP server has to be a separate host process, and the
plugin becomes the view and the approval surface. Consequence: the deliverable is a plugin **plus** a
systemd service, config and an installer — which is why Phase 6 makes the plugin install the daemon
itself on first use.

## How the pieces talk

```
external LLM  --MCP-->  daemon (systemd service)  <--unix socket--  Cockpit page
                        - MCP server                  stream channel   - command list
                        - tier/mode per token         (bidirectional,  - approve/reject
                        - bwrap sandbox executor      so push,          - history search
                        - SQLite history               no polling)     - mode banner
                        - approval queue
```

The socket channel is the same mechanism `cockpit-podman` uses for `podman.socket`.

## How commands are contained

The read-only tier is a bubblewrap bind-mount sandbox running as root: the host's own root is bound
read-only, so writes fail with `EROFS` from the kernel rather than from any classification of the
command. Reads of anything on the host still work. `/proc` is a PRIVATE procfs (with the PID
namespace shared, host processes are neither signalable nor visible from inside): the old
read-only bind of the host `/proc` exposed `/proc/<pid>/root`, a door into the host's read-write
view that sandbox root could walk through — the measured escape of issue 53. `/proc/sys` is
re-bound read-only on top, because a bare fresh procfs lets root write the host sysctl.

The exact argument list and the reasons each option is there are measured, not guessed — see
`ANALYSIS-sandbox-and-transport.md` §2.4 and §2.5. Three of them were forced by findings: the
private `/proc` plus the `/proc/sys` re-bind close the issue 53 escape without reopening the
measured sysctl hole, and the D-Bus punch must be conditional because bwrap aborts when a
mountpoint does not exist.

## How the model asks for more (privilege requests, issue 67)

A restriction the model hits (read-only, hidden sockets, no container rights) does not have to be
a dead end: the `request_privilege` tool parks a request for the operator, who sees it in a yellow
banner (triangle icon, own zone, hidden when nothing waits) and accepts or declines. Five kinds —
write access to a folder, exposing the Docker/Podman sockets, creating containers, read and
read-write access to one container or a compose project — each maps to an existing enforcement
point, so no new containment concept exists. The grant lands on the caller's scope only: a named
connection's row, or system-wide for the system token. The request times out like an approval if
nobody answers, and the model is told plainly what happened.

## Where to read next

- `ROADMAP.md` — what to build, in what order, and what is already settled.
- `RESEARCH-existing-projects.md` — every existing project in this niche and why none fits.
- `DESIGN-analysis.md` — the requirements (R1–R8) checked against reality.
- `ANALYSIS-sandbox-and-transport.md` — transport choice and the measured sandbox results.
- `issues/` — one file per task; `_current.MD` names the one being worked on.
- `tools/` — the scripts that produced and verify the measurements.

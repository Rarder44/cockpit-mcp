# 52 — Per-connection container permissions (read / write / create)

## Goal
The operator decides, PER CONNECTION (token), which containers the model may see and work on.
A compose project is just a group: an entry in the lists may be a container name, a container id
(prefix allowed) or a compose project name (all its containers). The model then only sees that
subset "as if the others did not exist", and cannot accidentally modify containers it was not
given.

Agreed with the operator:
- Three privileges per connection: **read** (list), **write** (list), **create** (boolean).
  - read: the model may LOOK at the listed containers (and only those).
  - write: everything read gives, plus lifecycle ops on the listed containers: start/stop/
    restart/kill/pause/rename/resize/rm, `docker cp`, and **exec** (exec inside an allowed
    container is explicitly part of write - operator confirmed).
  - create: `docker run`/`compose up`/`pull`-style operations that are not scoped to one
    existing container: create container, pull image, create network, create volume. Separate
    privilege because a created container could mount host paths.
- `events` passes through untouched even with a filter active: the operator does not care that
  other container names leak there.
- Empty read list = no filter = current behavior (sees everything). This is the default for
  existing connections.

## Design

### DB (db.py)
`connections` gains three columns, added by ALTER for old databases (CREATE TABLE IF NOT EXISTS
never touches an existing table):
- `read_list`  TEXT   comma-separated entries, NULL/empty = no filter
- `write_list` TEXT   same syntax
- `can_create` INTEGER 0/1

New `update_connection(con, id, read_list, write_list, can_create)`; `add_connection` and
`connections()` carry the fields too.

### The filter (docker_ro_proxy.py)
One generic engine, both APIs (docker labels `com.docker.compose.project`, podman
`io.podman.compose.project`):

- **Matching**: fetch the real daemon's `GET containers/json?all=1` lazily (cached ~5s per proxy)
  and build id -> {names, compose project}. An entry matches a container if it equals a full or
  short id (prefix, docker-style), equals a Name (leading "/" stripped), or equals one of the
  container's compose project labels.
- **Read filter active** (read_list non-empty):
  - `containers/json`: buffer the response, parse the JSON array, keep only matching entries,
    re-send with Content-Length + Connection: close. The ONE buffered path; everything else
    keeps streaming raw.
  - `containers/<id>/...` (any GET the current allowlist has): id not in the list -> 404 with a
    docker-style body `{"message": "No such container: <id>"}` - it must look like the container
    does not exist.
  - everything else (`info`, `version`, `images/json`, `networks`, `volumes`, `events`,
    `system/df`, ...): passes through as today.
- **Write** (write_list non-empty, implies read): GET/HEAD as above, PLUS for a container in the
  write list: any method/path scoped to that container id (start/stop/restart/kill/rm/exec/cp/
  rename/resize...). The exec dance needs one trick: `POST /containers/<id>/exec` is checked and
  allowed, its small JSON response (`{"Id": ...}`) is parsed to REMEMBER the exec id, and
  `POST /exec/<eid>/start` is allowed only for a remembered exec id.
- **Create** (can_create=1): additionally allow `POST containers/create` (the new container id
  from the response is remembered so lifecycle ops on IT work), `POST images/create`,
  `POST networks/create`, `POST volumes/create`. can_create=0 with a filter active -> 403.
- No filter at all: exactly today's behavior (GET/HEAD allowlist, everything else 403).

### Wiring: one proxy socket per filtered connection
The shared `docker-ro.sock` cannot know WHO is calling. So:
- `docker_ro_proxy.get_for_connection(cfg, api, conn)` returns a Proxy for that connection
  (path `docker-ro-<conn_id>.sock` / `podman-ro-<conn_id>.sock` next to the control socket),
  created on demand and cached by (api, conn id). Connections WITHOUT a filter share the
  existing global proxies.
- `control.py` invalidates the cache (`close_for_connection(id)`) when the lists change, so the
  next command gets a proxy with the new lists.
- `sandbox.build()` gains a `conn=None` parameter: when the checkbox is on and conn carries a
  filter, it binds the per-connection socket over `/run/docker.sock` (and over `podman.sock`);
  fail-closed as today (proxy dead -> /dev/null mask).
- `executor.run()` passes `conn` through; `mcp_http._identity()` returns the connection row
  (not just the name) so the lists reach the sandbox. The system token and `require_token=off`
  keep passing `conn=None` (no filter).

### Page (plugin/)
The per-client registration UI was removed in an earlier redesign (see 02-STRUCTURE), so this
re-adds it, extended. In the settings panel area: a connections section listing name/tier/mode,
an add form (name, tier, mode - the token shows once as today), and per connection: read list,
write list (text inputs, comma-separated) + a "may create containers/images" checkbox + revoke.
New control commands: `add_connection` gains the lists, new `update_connection`.

## Steps
1. [x] issue written, design agreed with the operator
2. [x] db.py: columns + ALTER migration + update_connection + add/connections carry the fields
      (verified: an old-schema db migrates on connect(), lists round-trip)
3. [x] docker_ro_proxy.py: the filter engine (ContainerFilter), per-connection factory + cache
      + close_for_connection. Filtered proxies: reads still inside the API allowlist, writes
      scoped by the filter, exec-id and created-id bookkeeping, containers/json rewritten
      (502 fail-closed on an unparseable list). events passes through on purpose.
4. [x] sandbox.py: conn parameter, sock_for() per api, per-connection bind (fail-closed to mask)
5. [x] executor.py + mcp_http.py: _identity() returns the connection row, passed to the executor
6. [x] control.py: add_connection with lists, update_connection cmd, cache invalidation
      (tests: test_container_filter.py 30/30, test_docker_ro_proxy 19/19, test_identity 18/18)
7. [x] plugin/: MCP clients card in main (list, add with the one-time token, read/write inputs +
      create checkbox + Save, revoke); test_plugin.js extended (61/61)
8. [x] tests: tests/test_container_filter.py - 30 checks against a fake dockerd that knows the
      container API (read rewrite, 404s, groups, write gate, exec-id/created-id tracking, create
      gate, fail-closed, sock_for cache)
9. [x] docs: README, 02-STRUCTURE, 05-RUN-AND-TEST
10. [ ] commit+push, operator updates, live verify

## Follow-up (same session, operator request): the policy UI in the settings panel
The operator re-described the UI: the tier dropdown becomes "filesystem" (labels read-only /
read-write (was admin) / user, values unchanged); the Docker/Podman checkbox stays independent,
unchecked = exactly today's behaviour; CHECKED = a section appears below with two boxes:
- General: the create flag ("create containers, pull images"). Removal is NOT a separate switch:
  it counts as read-write on the container itself, chosen per container below.
- Containers: the live list from the daemons, grouped by compose project (project name on top,
  container names below), one dropdown per container (hidden / read / read-write), and an
  "apply to all" dropdown at the top.

Backend: the policy is system-wide, stored in the settings table ("container_policy":
{"create": bool, "decisions": {full_id: hidden|read|rw}}). The SHARED proxies get a
ContainerFilter built from it (apply_policy): hidden ids win over everything (404, dropped from
the list rewrite), "rw" ids go to the write list, the create flag gates create/pull. Unmarked
containers keep the old behaviour (visible, read-only). Per-connection proxies (issue 52 lists)
carry their own filters and are untouched. New control commands: container_list, container_policy,
set_container_policy (sanitised: only known decision values). ContainerFilter gained a `hidden`
set; _entries() now accepts a list as well as a comma-separated string (apply_policy builds one).

Open question for the operator: "user must be access exclusively to everything that is the whole
file system" - the user tier's behaviour was NOT changed (own home only); only the labels moved.

## Follow-up (same session): the MCP clients card is removed for good
Operator: "This stuff must not exist, you must not reinsert it. I don't want to give the client a
name." The card, its handlers and its CSS are gone from the page (commented out in app.js per the
project's disabled-code rule, with the reason). The page no longer asks for `connections` at
connect time; test_plugin checks that. The daemon-side commands (connections, add_connection,
update_connection) and the db columns remain - harmless, usable from a CLI if ever needed - but
nothing on the page offers them again. The per-container policy in the Docker section is THE way
to limit containers now.

Also in the same round: the commands table gained small date + time columns (day-month and
hour:min:sec, full stamp as the title), and the filesystem/mode selects sit next to their labels.

## Notes and risks
- The docker CLI resolves names client-side through `containers/json`, so with a read filter a
  name lookup of a hidden container naturally fails - the filter covers both ids and names
  without extra work.
- Buffering `containers/json` is safe: the array is small. If parsing fails (a proxy bug or an
  unexpected shape), fail-closed: forward nothing, answer 502 and log - never leak the raw list.
- Podman's `containers/<id>/inspect` and docker's `/json` are the same "container-scoped read"
  rule; the podman allowlist also has pods, which stay unfiltered (a pod is not a container).

## Resolution notes
- One design correction while implementing: the plain GET-only allowlist refused every write path
  BEFORE the filter could see it, so for filtered proxies the allowlist only guards reads (the
  filter checks it itself); writes are decided by the filter alone.
- The filter resolves names/ids through a hidden `containers/json?all=1` against the real daemon
  (cached 5s per proxy), so both the docker CLI (which resolves names client-side) and raw API
  calls with names are covered.
- Two bookkeeping ids are remembered per proxy: exec instances created under an allowed container
  (`/exec/<id>/start` is not container-scoped) and containers created with the create flag (so
  their start/stop and reads work even though the operator never listed them).
- `docker attach` would break (the proxy never reads from the client after the request, by
  design), but `docker exec` uses exec-create + exec-start, which stream fine. Not a regression:
  the unfiltered proxy refused every write anyway.
- Local suites after the change: test_container_filter 30/30, test_docker_ro_proxy 19/19,
  test_plugin 61/61, test_identity 18/18, test_control_socket 18/18, test_system_token 20/20,
  test_history 10/10. Live verification pending the next host update.

## Follow-up (same session, operator request): new containers default to full access
The lists protect the containers that ALREADY existed. A container that appears after the
connection's filter starts - the model created it with compose/run, the page has not been
refreshed - must be fully usable, read AND write, by default. Mechanism: a per-proxy BASELINE,
the set of container ids at the first successful map fetch. A container in the map but not in
the baseline is "new": read_ok/write_ok return True and containers/json keeps it. A container
the map never showed at all is forwarded too - the real daemon stays the authority on what
exists (a typo'd name just gets its own 404). Unreachable map = fail closed, as before.
Limitation noted: the baseline is re-captured on daemon restart, so a container created before
a restart counts as existing (not in any list -> protected). test_container_filter: 36 checks.
## Closed
The "live verification pending" note above predates rounds 53-57. The per-connection filter
(read/write lists, create flag, hidden set) was exercised live repeatedly since: the operator's
create / read / hidden / exec decision tests (issues 54, 56, 57) all ran on updated daemons and
held. Core built + tested (filter suite, now 65 checks). Moving to completed.

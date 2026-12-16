# 67 — Privilege requests: the model asks the operator for the permission it lacks

## Request

When the connection runs under a restriction (read-only tier, no writable paths, Docker sockets
hidden, no container rights), the LLM may need something it does not have: create a container,
write to a specific folder, SEE a container that is invisible to it right now (from the logs),
then write to it. Instead of failing, it asks the operator for exactly that privilege; the
operator accepts or declines on the page; an accepted grant takes effect for later commands.

Operator's words (2026):

- "if I'm in read-only mode or I haven't granted privileges to certain items, I'd like the LLM
  to be able to make a privilege request, so that I can accept or decline the possibility of
  adding a specific folder to the exclusions with respect to Read Only, or that it can ask me
  to be able to enable Docker Compose, the creation of containers, or a higher level of access,
  i.e. read or write access to a single container or a group of containers."
- The authorization zone must NOT look like the task-approval zone ("they could get confused
  and therefore I might grant an authorization or permission that is too high").
- Hidden completely when no request exists; when one arrives: "a little banner" with a yellow
  color, "a little triangle and a fairly large exclamation mark, I'd say 30-40 pixels".

## Design decisions (taken while planning, 2026)

1. **Five request kinds**, each mapping to an existing enforcement point (no new containment
   concept is invented):
   - `writable_path` (arg: `path`)   — write access to a folder; the read-only exception list.
   - `docker_sockets`               — expose the Docker/Podman sockets to the sandbox.
   - `create_containers`            — create containers / pull images.
   - `container_read` (arg: `target`)  — read access to one container or a compose project.
   - `container_write` (arg: `target`) — read-write access to one container or a project.
   `target` is a container name, an id prefix (docker-style, >= 4 chars) or a compose project
   name — the same vocabulary the issue-52 lists and the proxy filter already speak.
   No tier-escalation kind: the operator's "higher level of access" means container access.
2. **Blocking with the approval timeout** (`approval_timeout_sec`, default 120s): the tool call
   parks like an approval-mode command; the reply says granted / declined (+ reason) / timeout.
   Same mechanism the operator already knows, and the model gets a definitive answer without
   polling. Timeout = the model may ask again later.
3. **Grant scope = the caller.** A named connection's request grants to THAT connection row
   (the issue-52 columns); the system token's (or no-token default) request grants system-wide
   (the settings the page's panel controls). This keeps one client's grant from leaking into
   another client, and matches how the operator actually works (one system token).
   - system `writable_path`  → cfg list + settings table + apply_policy + close_all_connections
     (exactly the issue-60 set_settings branch).
   - system `docker_sockets` → cfg["expose_container_sockets"]=True + settings.
   - system `create_containers` / `container_read` / `container_write` → the system container
     policy (decisions keyed by full container id, resolved via list_containers(); an
     unresolvable target is stored as a NAME rule, which _match() honours at enforcement).
   - connection scope → `extra_writable` (new JSON column), `docker_access` (new int column),
     `can_create`, `read_list`, `write_list` append; the per-connection proxy cache is dropped
     (close_for_connection) so the next run rebuilds it.
4. **A docker_access grant with the global switch off** exposes the sockets to that connection
   through the SHARED proxy (system-policy rights): the sandbox's expose test becomes
   `switch OR conn.docker_access`, and _filtered() is untouched (no lists = shared proxy).
5. **Dedup:** an identical pending request (same connection, kind, target, path) is not created
   twice; the model waits on the existing one.
6. **The UI is a separate yellow banner** under the top bar, visible only while at least one
   request waits. 36px triangle-with-exclamation SVG icon, explicit "Approve"/"Decline" words,
   the kind spelled out, the model's reason quoted, and where the grant would apply. It shares
   no buttons, no ids, no colors-scheme with the "Waiting for your decision" card below.
7. Privilege requests are NOT recorded in the calls history table: own table `priv_requests`,
   own events (`priv_pending`/`priv_resolved`), own socket commands (`priv_requests`,
   `priv_decide`). The daemon log carries every decision.

## Plan

### daemon

- `db.py`: new table `priv_requests` (id, created_at, connection, conn_id, tier, kind, target,
  reason, status pending/approved/declined/timeout, decided_at, note) + the issue-52-style ALTER
  migration adding `extra_writable TEXT` and `docker_access INTEGER DEFAULT 0` to `connections`.
  Helpers: add_priv_request (with the dedup check), get_priv_request, priv_pending,
  set_priv_decision, add_conn_privilege (the per-connection grant SQL), conn_extra_writable.
- `privilege.py` (new): KINDS table, a small park/resolve Queue (approval.py's pattern, own
  instance — its wait() reads a different table), `request()` (validate → insert → broadcast
  `priv_pending` → wait → read the row back), `apply_grant()` (the scope-aware grant, called by
  control.py's priv_decide; returns the note that goes to the model).
- `control.py`: `{"cmd":"priv_requests"}` → pending rows for the page's connect-time fetch;
  `{"cmd":"priv_decide","id":N,"decision":"approved"|"declined","reason":...}` → apply_grant on
  approval, set the row, wake the parked thread, broadcast `priv_resolved`.
- `mcp_http.py`: fourth tool `request_privilege` (enum schema for kind, path/target/reason);
  identity first, then privilege.request(); the outcome is a tool RESULT (isError on
  declined/timeout), never a protocol error.
- `sandbox.py`: the writable binds become cfg paths + the caller's extra_writable; the expose
  test becomes `cfg switch OR conn.docker_access`.
- `docker_ro_proxy.py`: sock_for() passes cfg paths + conn extra paths as bind_roots (the
  create-time bind allowlist must see the granted paths too).

### plugin

- `index.html`: `#priv-banner` (hidden) right below the top bar: header with the 36px
  triangle+bang SVG and a warning line, `#priv-list` for the request rows.
- `app.js`: `privReqs` map; on connect send `{cmd:"priv_requests"}`; events `priv_pending` /
  `priv_resolved` / kind `priv_requests`; `renderPriv()` shows the banner only when non-empty;
  click handlers send `priv_decide`.
- `style.css`: `.priv-banner` yellow (var(--warn-bg) family, amber border), `.priv-icon` 36px,
  rows with chips + Approve/Decline buttons (the existing .appr-ok/.appr-no look, reused so the
  two zones stay visually consistent in their BUTTONS but separated in their CONTAINERS).

### tests

- `tests/test_privilege.py` (new): the whole daemon-side feature on a temp db — request parks,
  page sees it, approve applies the grant (system scope: writable_paths grows; create flag;
  container decision), decline marks it, timeout marks it, connection scope writes the row,
  dedup works. No root, no docker needed (list_containers fails soft: the name-rule fallback).
- `tests/test_plugin_priv.js` (new): the banner logic against the stubbed DOM — hidden at
  start, shown on priv_pending with kind+reason+buttons, priv_decide sent on click, hidden
  again on priv_resolved.

### docs

- 02-STRUCTURE.md: the new file, the new socket commands, the new tool, the new columns.
- 01-OVERVIEW.md: one paragraph on the privilege-request flow.
- 05-RUN-AND-TEST.md: the two new tests.

## Resolution

Done. Implemented exactly as planned above; the notes below are what a future debugger needs.

- The grant is applied by `control.py`'s `priv_decide` BEFORE `privilege.QUEUE.resolve()` wakes
  the parked thread: when the model reads its outcome the privilege is already in effect. The
  timeout path is the mirror image: the parked thread itself writes the timeout row and
  broadcasts, so a decision arriving after the timeout is refused as stale ("no pending
  privilege request"), never applied twice.
- `priv_requests.target` is one column for both values: the path for `writable_path`, the
  container for the read/write kinds, NULL for the two flag kinds. Dedup is (connection, kind,
  target) among PENDING rows only.
- System-scope container grants resolve the target against `list_containers()` (running AND
  stopped, `?all=1`): id prefix / name / compose project. Nothing matches (gone container, or
  no daemon answering) -> the rule is stored under the NAME in the policy decisions; the filter's
  `_match()` honours names and projects at enforcement time, and the model is told the rule is
  "by name". A container the operator had marked HIDDEN and the model asks to read: the new
  "read" decision simply replaces it in the decisions map, so hidden stops applying.
- Connection-scope `docker_sockets` needs no new proxy semantics: the sandbox expose test is
  now `switch OR conn.docker_access`, and a connection without lists still gets the SHARED proxy
  (system-policy rights) - verified with a stubbed bwrap that the proxy socket is bound when the
  grant is present and masked (fail-closed) when the proxy is not running.
- The per-connection proxies' `bind_roots` are now the system writable paths PLUS the
  connection's `extra_writable`, so a granted path is also bind-mountable in a created container
  (the issue-64 rule keeps holding).
- The page fetches `{cmd:"priv_requests"}` on connect (like `pending`), so a request that
  arrived while the page was closed is on the banner at load.
- Tests: `tests/test_privilege.py` (46 checks, incl. the real HTTP tool call: 401 without a
  token, granted/declined payloads, isError contract) and `tests/test_plugin_priv.js` (16
  checks). `tests/test_mcp_tools.py` was updated: the tool list is four now.
- Two decisions worth remembering if this is revisited: the request BLOCKS the model for up to
  `approval_timeout_sec` (the operator may later prefer a fire-and-forget variant), and the
  banner sits under the top bar rather than next to the approvals card - the operator asked for
  "just below that part" and instant visibility won; moving it is a one-line HTML change.
## Production verification (2026-12-16, operator-approved, live daemon)

All five scenarios exercised against the running daemon with the operator approving/declining
each request on the page:

- A timeout -> proper `timeout` result to the model.
- B writable_path -> Decline (`declined`, nothing applied) and Approve (granted, system scope,
  write proved live); revoked via the gear afterwards, write blocked again.
- C docker_sockets -> Approve, `docker ps` worked from the sandbox.
- D create_containers -> Approve, `docker pull` worked; deletion stayed policy-blocked (issue 52:
  removal is a read-write op on a container, the create flag does not grant it).
- E container_read, target `unsloth` -> matched the `unsloth-intel` container via its COMPOSE
  PROJECT label and stored the decision on the container id: exactly the documented target
  semantics (name / id prefix / compose project).

Two semantics worth remembering:

- A `container_read` grant RESTRICTS: the system policy default is read-write (issue 54), so an
  explicit read decision takes a fully-operable container down to visible-but-not-writable.
  Writes to a read container get a fabricated 404 "No such container" (docker_ro_proxy.py:440),
  not a 403 - the write path sees the container as nonexistent.
- The grant with no matching container stores the rule BY NAME (the no-match path); it applies
  when a matching container appears. Valid for composes not deployed yet.

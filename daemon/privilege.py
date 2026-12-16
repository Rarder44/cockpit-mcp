"""Privilege requests: the model asks the operator for a permission it lacks (issue 67).

Not command approvals (approval.py): those answer "may I run THIS command", once; these answer
"may I HAVE this permission", and an accepted one stays granted to the caller. The two zones are
kept apart on every layer - own table, own queue, own events, own socket commands, own UI - so
the operator never confuses the two and grants too much by accident.

The model parks here exactly like an approval-mode command and the page decides; the grant
itself is applied by the page's decision handler (control.py `priv_decide`), so it happens once,
before the parked thread is woken to read the outcome.

Scope of a grant is the caller's: a named connection's request grants inside that connection's
row (the issue-52 columns + the new ones), the system token's (or the no-token default) grants
system-wide (the issue-60 writable paths, the issue-27 socket switch, the issue-52 policy).
"""
import json
import threading
import time

from . import db, docker_ro_proxy

# What the model may ask for. Every kind maps to an EXISTING enforcement point - no new
# containment concept is invented here: writable_path is the issue-60 exception list,
# docker_sockets the issue-27 switch, create_containers/container_read/container_write the
# issue-52/54 container machinery. The strings are the tool's enum; the page spells them out.
KINDS = {
    "writable_path":     "write access to a folder (the read-only exception list)",
    "docker_sockets":    "expose the Docker/Podman sockets to the sandbox",
    "create_containers": "create containers and pull images",
    "container_read":    "read access to one container or a compose project",
    "container_write":   "read-write access to one container or a compose project",
}
_NEEDS_PATH = ("writable_path",)
_NEEDS_TARGET = ("container_read", "container_write")

# What a decision can be. Stored in priv_requests.status. "granted" is the model-facing word for
# "approved" (the page keeps the command-approval vocabulary); a timeout is nobody's decision.
TIMEOUT = "timeout"


class Queue:
    """Same shape as approval.Queue, over priv_requests rows: one condition variable for all
    parked requests. wait() reads the row back from its own table when it wakes."""

    def __init__(self):
        self._cond = threading.Condition()
        self._waiting = {}   # row_id -> created_at

    def pending(self):
        """Row ids currently waiting, oldest first."""
        with self._cond:
            return sorted(self._waiting.items(), key=lambda kv: kv[1])

    def park(self, row_id):
        with self._cond:
            self._waiting[row_id] = time.time()
            self._cond.notify_all()

    def resolve(self, row_id):
        """Wake the parked request. True if it was waiting; False means it already gave up
        (timeout) - the decision still stands, the caller is just not there to be told."""
        with self._cond:
            waiting = row_id in self._waiting
            self._waiting.pop(row_id, None)
            self._cond.notify_all()
        return waiting

    def wait(self, row_id, timeout):
        """Block until resolved or timed out. Returns the row's status, or TIMEOUT."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while row_id in self._waiting:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            if row_id in self._waiting:
                # nobody answered in time: say so rather than wait for ever
                self._waiting.pop(row_id, None)
                self._cond.notify_all()
                return TIMEOUT
        row = db.get_priv_request(db.CON, row_id)
        return row["status"] if row else TIMEOUT


QUEUE = Queue()


def validate(kind, path, target):
    """(ok, error). Checked before anything is parked: a malformed request must never reach the
    operator's screen. Errors are data, like everywhere else."""
    if kind not in KINDS:
        return False, f"kind must be one of {sorted(KINDS)}"
    if kind in _NEEDS_PATH:
        if not isinstance(path, str) or not path.strip():
            return False, "writable_path needs a non-empty 'path'"
        if not path.strip().startswith("/"):
            return False, f"the path must be absolute, got {path!r}"
    if kind in _NEEDS_TARGET:
        if not isinstance(target, str) or not target.strip():
            return False, (f"{kind} needs a non-empty 'target': a container name, an id prefix "
                           "or a compose project name")
    return True, None


def request(ctx, tier, conn_name, conn_row, kind, path, target, reason):
    """One privilege request, end to end: validate, park, wait for the page, report.
    Returns (row_id, status, note), where status is granted/declined/timeout/invalid - the
    model-facing words. Never raises: a refusal is a result, not a crash."""
    ok, err = validate(kind, path, target)
    if not ok:
        return -1, "invalid", err
    # the value rides in one column: the path for writable_path, the container for the read/write
    # kinds, nothing for the two flag kinds
    value = path.strip() if kind in _NEEDS_PATH else \
            (target.strip() if kind in _NEEDS_TARGET else None)
    conn_id = conn_row.get("id") if conn_row else None
    row_id = db.add_priv_request(ctx["con"], conn_name, conn_id, tier, kind, value, reason)
    if row_id < 0:
        return -1, "invalid", "the request cannot be recorded in the database"
    row = db.get_priv_request(ctx["con"], row_id)
    if row and row["status"] != "pending":
        # a duplicate of a request already decided (it moved while we were asking): the model
        # gets that old outcome instead of waiting on a decision that already happened
        return row_id, _model_status(row["status"]), row["note"]
    QUEUE.park(row_id)
    from . import control   # lazy: control imports this module
    control.broadcast({"event": "priv_pending", "id": row_id, "connection": conn_name,
                       "conn_id": conn_id, "tier": tier, "kind": kind, "target": value,
                       "reason": reason,
                       "scope": "connection" if conn_row else "system"})
    print(f"[privilege] request {row_id} parked from {conn_name} ({tier}): "
          f"{kind} {value or ''}".rstrip())
    timeout = int(ctx["cfg"].get("approval_timeout_sec", 120))
    status = QUEUE.wait(row_id, timeout)
    if status == TIMEOUT:
        note = "not granted: nobody answered in time"
        db.set_priv_decision(ctx["con"], row_id, TIMEOUT, note)
        control.broadcast({"event": "priv_resolved", "id": row_id, "decision": TIMEOUT,
                           "note": note})
        print(f"[privilege] request {row_id} timed out")
        return row_id, TIMEOUT, note
    row = db.get_priv_request(ctx["con"], row_id) or {}
    return row_id, _model_status(row.get("status", TIMEOUT)), row.get("note")


def _model_status(status):
    """"approved" is the page's word; the model is told "granted"."""
    return "granted" if status == "approved" else status


def apply_grant(ctx, row):
    """Apply an approved privilege request; returns the note that goes to the model and the page.
    Never raises: a grant that cannot be applied is a note, not a crash."""
    cfg, con = ctx["cfg"], ctx["con"]
    kind, target = row["kind"], row["target"]
    if row["conn_id"]:
        # connection scope: the grant stays inside the caller's row (issue 52 columns + the new
        # ones). The cached per-connection proxies are dropped so the next run rebuilds them.
        ok = db.add_conn_privilege(con, row["conn_id"], kind, target)
        docker_ro_proxy.close_for_connection(row["conn_id"])
        if not ok:
            return "the grant could not be recorded on the connection"
        return {
            "writable_path": f"added {target} to the connection's writable paths",
            "docker_sockets": "the Docker/Podman sockets are now exposed to this connection",
            "create_containers": "this connection may create containers and pull images",
            "container_read": f"read access granted to '{target}'",
            "container_write": f"read-write access granted to '{target}'",
        }.get(kind, "granted")
    if kind == "writable_path":
        # system scope: the issue-60 list, exactly what the gear window edits. The create-time
        # bind allowlist (issue 64) is the same list, so the policy is re-applied with it.
        paths = list(cfg.get("writable_paths") or [])
        if target not in paths:
            paths.append(target)
        cfg["writable_paths"] = paths
        db.set_setting(con, "writable_paths", json.dumps(paths))
        _save_policy(con, _policy(con), cfg)
        docker_ro_proxy.close_all_connections()
        return f"added {target} to the writable paths"
    if kind == "docker_sockets":
        cfg["expose_container_sockets"] = True
        db.set_setting(con, "expose_container_sockets", "true")
        docker_ro_proxy.close_all_connections()
        return "the Docker/Podman sockets are now exposed to the sandbox"
    if kind == "create_containers":
        pol = _policy(con)
        pol["create"] = True
        _save_policy(con, pol, cfg)
        return "creating containers and pulling images is now allowed"
    # container_read / container_write: the system policy's per-container decisions
    decision = "read" if kind == "container_read" else "rw"
    pol = _policy(con)
    decisions = dict(pol.get("decisions") or {})
    ids = _match_containers(target)
    if ids:
        for cid in ids:
            decisions[cid] = decision
        note = f"{decision} access to {len(ids)} container(s) matching '{target}'"
    else:
        # nothing on the host matches right now (gone, or no daemon answers): store the rule by
        # NAME - the filter's _match() honours names and compose projects when it enforces
        decisions[target.lstrip("/")] = decision
        note = (f"no container matching '{target}' is on this host right now: the rule is stored "
                f"by name and applies when one appears")
    pol["decisions"] = decisions
    _save_policy(con, pol, cfg)
    return note


def _policy(con):
    """The saved system container policy as a dict; corrupt or missing is {} (the pattern the
    daemon has used for the policy everywhere: a corrupt policy must not stop anything)."""
    try:
        pol = json.loads(db.get_setting(con, "container_policy") or "{}")
    except Exception:
        pol = {}
    return pol if isinstance(pol, dict) else {}


def _save_policy(con, pol, cfg):
    """Persist and re-apply the policy, cleaning it the same way set_container_policy does."""
    decisions = {str(k): v for k, v in (pol.get("decisions") or {}).items()
                 if v in ("hidden", "read", "rw")}
    clean = {"create": bool(pol.get("create")), "decisions": decisions}
    db.set_setting(con, "container_policy", json.dumps(clean))
    docker_ro_proxy.apply_policy(clean, cfg.get("writable_paths"))


def _match_containers(target):
    """Full ids of every container (running or stopped) whose id prefix, name or compose project
    is the target. [] when no daemon answers - the caller then falls back to the name rule."""
    t = target.strip().lstrip("/")
    if not t:
        return []
    try:
        conts = docker_ro_proxy.list_containers()
    except Exception:
        conts = {}
    ids = []
    for api in ("docker", "podman"):
        for c in conts.get(api) or []:
            cid = c.get("id") or ""
            names = c.get("names") or []
            proj = c.get("project") or ""
            if cid == t or (len(t) >= 4 and cid.startswith(t)) or t in names or (proj and t == proj):
                ids.append(cid)
    return ids
"""Command history in SQLite. Inline SQL, parameters everywhere, no ORM.

Every command the daemon runs gets one row here, and this table is what the Cockpit page shows.
Output is stored truncated: a journal dump must not become the biggest file on the host.

The HTTP server handles each request in its own thread, and a sqlite3 connection may only be used by
the thread that opened it. One database per process, so one lock guards all of it.
"""
import json
import os
import sqlite3
import sys
import threading
import time

_LOCK = threading.Lock()

# One database per process, reached from anywhere (the approval queue, the control socket) without
# threading a connection through every layer. Set by connect().
CON = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  REAL    NOT NULL,
    connection  TEXT    NOT NULL DEFAULT 'default',
    tier        TEXT    NOT NULL,
    mode        TEXT    NOT NULL,
    argv        TEXT    NOT NULL,
    cwd         TEXT,
    approval    TEXT    NOT NULL DEFAULT 'pending',
    reason      TEXT,
    exit_code   INTEGER,
    duration_ms INTEGER,
    output      TEXT,
    output_bytes INTEGER NOT NULL DEFAULT 0,
    truncated   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS calls_created ON calls (created_at DESC);

-- Which MCP clients may connect, and what they are allowed to do. The token itself is never
-- stored: only its sha256. It is shown once, when it is created.
-- issue 52: read_list/write_list are comma-separated container names, ids (prefix) or compose
-- project names; empty read_list = no filter. can_create unlocks run/pull-style operations.
CREATE TABLE IF NOT EXISTS connections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    token_hash  TEXT    NOT NULL,
    tier        TEXT    NOT NULL,
    mode        TEXT    NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1,
    created_at  REAL    NOT NULL,
    read_list   TEXT,
    write_list  TEXT,
    can_create  INTEGER NOT NULL DEFAULT 0
);

-- System-wide settings (issue 24): the page's tier/mode dropdowns and the single Bearer token.
-- The token is stored in plaintext ON PURPOSE: the page shows it again so the operator can copy
-- it. The db lives under /var/lib/cockpit-mcp, readable only by the user the daemon runs as.
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Privilege requests (issue 67): the model asks the operator for a permission it lacks; the
-- operator decides on the page. Own table on purpose: these are NOT command approvals, and the
-- two zones must never be confused. conn_id is the connections row of the caller (NULL for the
-- system token / the no-token default, whose grants apply system-wide).
CREATE TABLE IF NOT EXISTS priv_requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  REAL    NOT NULL,
    connection  TEXT    NOT NULL DEFAULT 'default',
    conn_id     INTEGER,
    tier        TEXT    NOT NULL,
    kind        TEXT    NOT NULL,
    target      TEXT,
    reason      TEXT,
    status      TEXT    NOT NULL DEFAULT 'pending',
    decided_at  REAL,
    note        TEXT
);
CREATE INDEX IF NOT EXISTS priv_status ON priv_requests (status);
"""

_INSERT_CALL = (
    "INSERT INTO calls (created_at, connection, tier, mode, argv, cwd, approval) "
    "VALUES (?, ?, ?, ?, ?, ?, 'pending')"
)
_UPDATE_CALL = (
    "UPDATE calls SET exit_code=?, output=?, output_bytes=?, truncated=?, "
    "duration_ms=?, approval=?, reason=? WHERE id=?"
)


def connect(path):
    """Open (and create if needed) the history database. Returns None on failure, reason logged."""
    try:
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        con = sqlite3.connect(path, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.executescript(SCHEMA)
        con.commit()
        # issue 52 migration: CREATE TABLE IF NOT EXISTS never touches an existing table, so the
        # three new columns are added by hand on old databases.
        have = [r["name"] for r in con.execute("PRAGMA table_info(connections)")]
        # issue 67: extra_writable holds the JSON list of paths a granted privilege request added
        # for THIS connection; docker_access marks the sockets as exposed to it alone.
        for col, ddl in (("read_list", "TEXT"), ("write_list", "TEXT"),
                         ("can_create", "INTEGER NOT NULL DEFAULT 0"),
                         ("extra_writable", "TEXT"),
                         ("docker_access", "INTEGER NOT NULL DEFAULT 0")):
            if col not in have:
                con.execute(f"ALTER TABLE connections ADD COLUMN {col} {ddl}")
        con.commit()
        global CON
        CON = con
        return con
    except Exception as e:
        print(f"[db] cannot open {path}: {e}", file=sys.stderr)
        return None


def record(con, argv, cwd, tier, mode, connection="default"):
    """Insert a pending call. Returns the row id, or -1."""
    try:
        with _LOCK:
            cur = con.execute(_INSERT_CALL,
                              (time.time(), connection, tier, mode, json.dumps(argv), cwd))
            con.commit()
            return cur.lastrowid
    except Exception as e:
        print(f"[db] cannot insert call: {e}", file=sys.stderr)
        return -1


def finish(con, row_id, exit_code, output, duration_ms, max_bytes,
           approval="approved", reason=None):
    """Store the outcome of a call. Returns True on success."""
    if output is None:
        output = ""
    full = len(output.encode("utf-8", "replace"))
    stored, truncated = output, 0
    if full > max_bytes:
        # keep the head: the interesting part of a command is usually at the start
        stored = output.encode("utf-8", "replace")[:max_bytes].decode("utf-8", "replace")
        truncated = 1
    try:
        with _LOCK:
            con.execute(_UPDATE_CALL,
                        (exit_code, stored, full, truncated, duration_ms, approval, reason, row_id))
            con.commit()
        return True
    except Exception as e:
        print(f"[db] cannot update call {row_id}: {e}", file=sys.stderr)
        return False


def set_approval(con, row_id, approval, reason=None):
    """Record a human decision on a parked call. Returns True on success."""
    try:
        with _LOCK:
            con.execute("UPDATE calls SET approval=?, reason=? WHERE id=?",
                        (approval, reason, row_id))
            con.commit()
        return True
    except Exception as e:
        print(f"[db] cannot set approval on {row_id}: {e}", file=sys.stderr)
        return False


def get(con, row_id):
    """One call as a dict, or None."""
    try:
        with _LOCK:
            r = con.execute("SELECT * FROM calls WHERE id=?", (row_id,)).fetchone()
        return dict(r) if r else None
    except Exception as e:
        print(f"[db] cannot read call {row_id}: {e}", file=sys.stderr)
        return None


def delete(con, row_id):
    """Remove one call from the history. True if a row went, False if there was none."""
    try:
        with _LOCK:
            cur = con.execute("DELETE FROM calls WHERE id=?", (row_id,))
            con.commit()
        return cur.rowcount > 0
    except Exception as e:
        print(f"[db] cannot delete call {row_id}: {e}", file=sys.stderr)
        return False


def recent(con, limit=50):
    """Newest calls first, as a list of dicts. Returns [] on failure."""
    try:
        with _LOCK:
            rows = con.execute("SELECT * FROM calls ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        print(f"[db] cannot list calls: {e}", file=sys.stderr)
        return []


def search(con, pattern, limit=50):
    """Calls whose argv contains the pattern. Returns [] on failure."""
    try:
        with _LOCK:
            rows = con.execute("SELECT * FROM calls WHERE argv LIKE ? ORDER BY id DESC LIMIT ?",
                               (f"%{pattern}%", limit)).fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        print(f"[db] cannot search calls: {e}", file=sys.stderr)
        return []


def get_setting(con, key):
    """One system setting, or None. Errors are data: log and return None."""
    try:
        with _LOCK:
            r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None
    except Exception as e:
        print(f"[db] cannot read setting {key}: {e}", file=sys.stderr)
        return None


def set_setting(con, key, value):
    """Write one system setting. Returns True on success."""
    try:
        with _LOCK:
            con.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            con.commit()
        return True
    except Exception as e:
        print(f"[db] cannot write setting {key}: {e}", file=sys.stderr)
        return False


def add_connection(con, name, token, tier, mode, read_list=None, write_list=None, can_create=0):
    """Register a client. Returns the row id, or None. The token is stored only as a hash."""
    import hashlib
    try:
        h = hashlib.sha256(token.encode()).hexdigest()
        with _LOCK:
            cur = con.execute(
                "INSERT INTO connections (name, token_hash, tier, mode, enabled, created_at, "
                "read_list, write_list, can_create) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (name, h, tier, mode, time.time(), read_list, write_list, int(bool(can_create))))
            con.commit()
            return cur.lastrowid
    except Exception as e:
        print(f"[db] cannot add connection {name}: {e}", file=sys.stderr)
        return None


def update_connection(con, conn_id, read_list, write_list, can_create):
    """Set the container permissions of one registration (issue 52). Returns True on success."""
    try:
        with _LOCK:
            con.execute("UPDATE connections SET read_list=?, write_list=?, can_create=? WHERE id=?",
                        (read_list, write_list, int(bool(can_create)), conn_id))
            con.commit()
            return True
    except Exception as e:
        print(f"[db] cannot update connection {conn_id}: {e}", file=sys.stderr)
        return False


def lookup_token(con, token):
    """The enabled connection whose token this is, or None."""
    if not token:
        return None
    import hashlib
    h = hashlib.sha256(token.encode()).hexdigest()
    try:
        with _LOCK:
            r = con.execute("SELECT * FROM connections WHERE token_hash=? AND enabled=1", (h,)).fetchone()
        return dict(r) if r else None
    except Exception as e:
        print(f"[db] cannot look up token: {e}", file=sys.stderr)
        return None


def connections(con):
    """Every registration, without any secret. Returns [] on failure."""
    try:
        with _LOCK:
            rows = con.execute("SELECT id, name, tier, mode, enabled, created_at, "
                               "read_list, write_list, can_create "
                               "FROM connections ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        print(f"[db] cannot list connections: {e}", file=sys.stderr)
        return []


def revoke_connection(con, conn_id):
    """Disable a registration. Returns True on success."""
    try:
        with _LOCK:
            con.execute("UPDATE connections SET enabled=0 WHERE id=?", (conn_id,))
            con.commit()
        return True
    except Exception as e:
        print(f"[db] cannot revoke connection {conn_id}: {e}", file=sys.stderr)
        return False


def connection_count(con):
    try:
        with _LOCK:
            return con.execute("SELECT COUNT(*) FROM connections").fetchone()[0]
    except Exception:
        return 0


# ===== privilege requests (issue 67) =====

def add_priv_request(con, connection, conn_id, tier, kind, target, reason):
    """Insert a pending privilege request. An identical PENDING request (same connection, kind,
    target, reason) is not created twice: its id comes back instead, so the model waits on the
    one already on the operator's screen. Returns the row id, or -1."""
    try:
        with _LOCK:
            dup = con.execute(
                "SELECT id FROM priv_requests WHERE status='pending' AND connection=? "
                "AND kind=? AND target IS ? AND reason IS ?",
                (connection, kind, target, reason)).fetchone()
            if dup:
                return dup["id"]
            cur = con.execute(
                "INSERT INTO priv_requests (created_at, connection, conn_id, tier, kind, target, "
                "reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (time.time(), connection, conn_id, tier, kind, target, reason))
            con.commit()
            return cur.lastrowid
    except Exception as e:
        print(f"[db] cannot insert privilege request: {e}", file=sys.stderr)
        return -1


def get_priv_request(con, row_id):
    """One privilege request as a dict, or None."""
    try:
        with _LOCK:
            r = con.execute("SELECT * FROM priv_requests WHERE id=?", (row_id,)).fetchone()
        return dict(r) if r else None
    except Exception as e:
        print(f"[db] cannot read privilege request {row_id}: {e}", file=sys.stderr)
        return None


def priv_pending(con):
    """Every pending privilege request, oldest first, as dicts. Returns [] on failure."""
    try:
        with _LOCK:
            rows = con.execute("SELECT * FROM priv_requests WHERE status='pending' "
                               "ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        print(f"[db] cannot list privilege requests: {e}", file=sys.stderr)
        return []


def set_priv_decision(con, row_id, status, note=None):
    """Record the operator's decision (or the timeout). Returns True on success."""
    try:
        with _LOCK:
            con.execute("UPDATE priv_requests SET status=?, note=?, decided_at=? WHERE id=?",
                        (status, note, time.time(), row_id))
            con.commit()
        return True
    except Exception as e:
        print(f"[db] cannot set decision on privilege request {row_id}: {e}", file=sys.stderr)
        return False


def add_conn_privilege(con, conn_id, kind, value):
    """Apply one approved grant to a connection row (issue 67's connection scope). kind: one of
    writable_path / docker_sockets / create_containers / container_read / container_write.
    Returns True on success; an unknown kind or a missing row is False, logged, never raised."""
    try:
        with _LOCK:
            if kind == "writable_path":
                r = con.execute("SELECT extra_writable FROM connections WHERE id=?",
                                (conn_id,)).fetchone()
                if r is None:
                    return False
                try:
                    paths = json.loads(r["extra_writable"] or "[]")
                except Exception:
                    paths = []
                if not isinstance(paths, list):
                    paths = []
                if value not in paths:
                    paths.append(value)
                con.execute("UPDATE connections SET extra_writable=? WHERE id=?",
                            (json.dumps(paths), conn_id))
            elif kind == "docker_sockets":
                con.execute("UPDATE connections SET docker_access=1 WHERE id=?", (conn_id,))
            elif kind == "create_containers":
                con.execute("UPDATE connections SET can_create=1 WHERE id=?", (conn_id,))
            elif kind in ("container_read", "container_write"):
                col = "read_list" if kind == "container_read" else "write_list"
                r = con.execute(f"SELECT {col} FROM connections WHERE id=?", (conn_id,)).fetchone()
                if r is None:
                    return False
                entries = _entries((r[0] or "").split(","))
                e = value.strip().lstrip("/")
                if e and e not in entries:
                    entries.append(e)
                con.execute(f"UPDATE connections SET {col}=? WHERE id=?",
                            (", ".join(entries), conn_id))
            else:
                print(f"[db] unknown privilege kind {kind!r}", file=sys.stderr)
                return False
            con.commit()
            return True
    except Exception as e:
        print(f"[db] cannot grant {kind} to connection {conn_id}: {e}", file=sys.stderr)
        return False


def _entries(parts):
    """A comma list entry by entry, cleaned (same vocabulary as the page's text inputs)."""
    return [p.strip().lstrip("/") for p in parts if p.strip()]


def conn_extra_writable(conn):
    """The granted writable paths of a connection row, as a list. The row may be None, the column
    may be NULL or corrupt: [] in every one of those cases (a grant must never break a run)."""
    if not conn:
        return []
    try:
        paths = json.loads(conn.get("extra_writable") or "[]")
    except Exception:
        return []
    return [p for p in paths if isinstance(p, str) and p.strip()] if isinstance(paths, list) else []

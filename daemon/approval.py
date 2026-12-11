"""The approval queue: a parked tool call waits for a human on the Cockpit page.

Why not MCP elicitation: it asks the user behind the MCP client, not the person watching the Cockpit
page, and its wire behaviour changed in the 2026-07-28 revision. So we own the protocol: the call is
parked here, the page resolves it, and the call then completes or fails. See DESIGN-analysis.md §5.1.

The decision lives in the `calls` table, not here. The queue only holds "which calls are still
waiting", so the queue and the history cannot drift apart.
"""
import threading
import time

from . import db

# What a decision can be. Stored in calls.approval.
AUTO = "auto"
APPROVED = "approved"
REJECTED = "rejected"
TIMEOUT = "timeout"


class Queue:
    """One condition variable for all parked calls. The scale does not justify anything finer."""

    def __init__(self):
        self._cond = threading.Condition()
        self._waiting = {}   # row_id -> created_at

    def pending(self):
        """Row ids currently waiting, oldest first."""
        with self._cond:
            return sorted(self._waiting.items(), key=lambda kv: kv[1])

    def resolve(self, row_id, decision, reason=None):
        """Record a human decision and wake the call that is parked on it. Returns True if it was
        waiting; False means the caller already gave up (timeout) or the id was wrong."""
        with self._cond:
            waiting = row_id in self._waiting
            self._waiting.pop(row_id, None)
            self._cond.notify_all()
        db.set_approval(db.CON, row_id, decision, reason)
        return waiting

    def wait(self, row_id, timeout):
        """Block until resolved or timed out. Returns (decision, reason)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while row_id in self._waiting:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            if row_id in self._waiting:
                # nobody answered in time. Say so plainly rather than running it.
                self._waiting.pop(row_id, None)
                self._cond.notify_all()
                return TIMEOUT, None
        row = db.get(db.CON, row_id)
        if row is None:
            return TIMEOUT, None
        return row["approval"], row["reason"]

    def park(self, row_id):
        with self._cond:
            self._waiting[row_id] = time.time()
            self._cond.notify_all()


QUEUE = Queue()


def decide(ctx, row_id, argv, cwd, tier, mode):
    """Run the mode. Returns (decision, reason).

    auto  -> the command runs, the decision is recorded as auto.
    approval -> park until the page answers; the caller acts on what comes back.
    """
    if mode != "approval":
        return AUTO, None

    QUEUE.park(row_id)
    from . import control
    control.broadcast({"event": "pending", "id": row_id, "argv": argv, "cwd": cwd, "tier": tier,
                       "mode": "approval", "timeout_sec": ctx["cfg"]["approval_timeout_sec"]})
    print(f"[approval] call {row_id} parked, waiting up to "
          f"{ctx['cfg']['approval_timeout_sec']}s: {' '.join(argv)}")

    decision, reason = QUEUE.wait(row_id, ctx["cfg"]["approval_timeout_sec"])
    if decision == TIMEOUT:
        db.set_approval(db.CON, row_id, TIMEOUT, None)
        print(f"[approval] call {row_id} timed out")
    else:
        print(f"[approval] call {row_id} -> {decision} {reason or ''}".rstrip())
    control.broadcast({"event": "resolved", "id": row_id, "decision": decision, "reason": reason})
    return decision, reason

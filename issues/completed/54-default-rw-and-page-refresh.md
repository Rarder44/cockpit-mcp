# 54 — no decision = read-write (the operator's default rule), plus display + refresh

## The rule (operator, 2026-12-12, after the create test)
- A container with NO saved decision is READ-WRITE. That is the standard, right after creation
  and forever: "if it isn't set anywhere, if nothing is written anywhere, it's read write."
- An explicit decision wins from the moment it is set: read (visible, not writable), hidden
  (invisible, untouchable), rw (same as the default, but explicit).
- The GUI is never essential for enforcement: the daemon decides, immediately, at the proxy.
  The page only displays and records decisions. ("If a container isn't in your list with the
  permission, it's read write.")

## What changes
1. DAEMON: the system policy filter gains an explicit read-only set + a default-rw mode.
   apply_policy: decisions {cid: hidden|read|rw} -> hidden list, ro list, rw list (kept for
   compatibility), default_rw=True. write_ok: hidden -> no; ro -> no; else -> YES (default).
   Per-connection filters (issue 52 lists) keep their restrictive default - this rule is the
   SYSTEM policy's.
2. PAGE: a container with no saved decision shows READ-WRITE selected (it used to show "read",
   which contradicted the actual rights - the operator saw this and asked). No daemon change
   needed for this: "no decision" is now simply "read-write", everywhere.
3. PAGE: a refresh button next to the container list, so a container created by the model can be
   seen (and decided on) without reloading the page. The operator first asked for polling; the
   gap worry ("15 seconds of a gap") is answered by the fact that the GUI gates nothing - a
   button is honest, polling pretends to be automatic. Button chosen.

## Why the old "new container" machinery stays
The baseline/"new = full access" logic (issue 52 follow-up) becomes redundant for the system
filter (the default covers it) but stays: per-connection filters still use it, and it is harmless.

## Steps
1. [x] issue written with the rule
2. [x] daemon: ContainerFilter ro set + default_rw; apply_policy builds them; tests (filter 62)
3. [x] page: dropdown default = read-write for undecided containers; refresh button; tests
      (plugin 69). The operator chose the button over polling: the gap worry is answered by
      the fact that the GUI gates nothing.
4. [x] docs in sync (README policy paragraph, 02-STRUCTURE docker_ro_proxy + app.js lines)
5. [~] live check round 1 (operator updated, 2026-12-12 ~19:50): two containers created with no
     decisions - BOTH fully writable by default (the rule works). Operator then marked test-b
     "read" on the page; the saved policy confirms it (read straight from history.db - the file
     is readable in the tier, the documented read-anything design). BUT the decision did not
     take effect: test-b stayed writable. Bug: the "new container = full access" shortcut came
     BEFORE the explicit-decision checks, so a decision on a container created after the
     baseline was ignored - violating the operator's rule "if I change it, then from that moment
     on it will be read-only". Fixed: write_ok now checks the ro set (and created_ids) before
     the "new" state; hidden still wins over everything. Filter tests 65 (3 new).
     Round 2 pending: operator updates, then test-b must be read-only (writes 404, still
     visible + readable) and test-a (undecided) must stay writable.
6. [ ] operator updates the daemon; round-2 live check as above; then move to completed/
## Resolution (round 2, 2026-12-12, after the write_ok ordering fix)
Live check on the host, both containers up:
- test-b (marked READ): exec refused, stop refused - but logs work and it stays visible in ps.
  Visible + readable, not operable: exactly the rule.
- test-a (NO decision): write inside works, stop+start work. No decision = read-write.
- ps shows both (read does not hide; only hidden hides).
The earlier round-1 bug (decision ignored on new containers) is fixed: explicit decisions now
outrank the new/created shortcuts, hidden outranks everything. Done - moving to completed/.

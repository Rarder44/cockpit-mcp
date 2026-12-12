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
5. [ ] operator updates the daemon; live check: create a container with NO decisions saved and
       verify it is writable immediately, and that marking it read/hidden takes effect at once
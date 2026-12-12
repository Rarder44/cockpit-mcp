# 59 — Hide the Docker/Podman block at the read-write (admin) tier

## The request (operator)
The Docker/Podman switch is meaningless at the read-write tier: that tier (admin) has NO
containment (sandbox.py `build()` returns before any socket mask - "the operator has decided to
trust it"), so the model already reads/writes the raw host and the switch is bypassed. Keeping the
checkbox (and the whole Docker management section) there only confuses. So: when the filesystem
dropdown is set to **read-write**, hide the Docker/Podman checkbox entirely - and the advanced
Docker section below it as well.

## The fix (plugin only; the daemon is untouched)
- `index.html`: the wrapper span gets `id="docker-set"` so the page can hide the whole block.
- `app.js`: a new `syncDockerUi()` is the single source of truth for the block's visibility -
  it hides `#docker-set` (checkbox + danger line) and `#docker-section` when the tier is admin,
  and otherwise follows the checkbox exactly as before. It is called from three places:
  * the settings load (so a page that opens on a saved read-write tier starts hidden),
  * the tier dropdown's change handler (hide/show at once, re-arming the live list + 3s poll
    when the block reappears, stopping the poll when it hides),
  * the Docker checkbox's change handler (replaces its inline visibility lines).
- The checkbox STATE is preserved while hidden: `sendSettings` keeps sending the stored
  `expose_container_sockets`, so flipping back to read-only/user restores the block with the
  operator's previous choice intact. Nothing about the daemon's behaviour changes - at admin the
  setting is simply irrelevant (bypassed), and the page no longer pretends it matters.

## Why the daemon is untouched
At the admin tier `sandbox.build()` returns the raw argv before the `expose_container_sockets`
branch is ever reached, so the stored value has no effect there. Hiding the UI is purely cosmetic
and honest; the enforcement story is unchanged.

## Done when
- [x] tier=read-write hides #docker-set and #docker-section; tier=read-only/user restores them.
- [x] checkbox state survives the round trip.
- [x] plugin tests cover hide-at-admin, restore, and poll stop/start.
## Resolution
Done in one pass. `syncDockerUi()` is the single visibility source, called from the settings
load, the tier dropdown, and the Docker checkbox. The wrapper span got `id="docker-set"`; the
`[hidden] { display:none !important }` rule makes the attribute work on it. Poll stop/start rides
along so a hidden section never polls. Plugin tests 83/83 (9 new: visible at sandboxed tiers,
hidden at admin with state kept, poll stopped/started, restored on the way back). Docs synced.

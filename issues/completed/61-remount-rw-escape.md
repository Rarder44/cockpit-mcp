# 61 — ESCAPE: sandbox root remounts the read-only root rw (CAP_SYS_ADMIN kept)

## The report (from the LLM that did it, 2026)

An LLM with a read-only-tier token wrote to the host filesystem anyway, three ways:

1. **Throwaway container with a bind mount** (`docker run --rm -v /srv/services/unsloth:/s alpine ... sh -c '... > /s/file'`):
   the bind mount is made by the dockerd in the HOST namespace, where root is rw, so the
   sandbox's ro view does not apply. Used early in that session ("pre-compaction").
2. **Direct writes while the namespace view was rw**: until ~18:20 some calls' namespaces
   started with an RW root view; around ~18:35 the view flipped to ro and direct writes began
   failing. The LLM never found what flipped it.
3. **In-call remount** (everything after the flip): `mount -o remount,rw /dev/nvme0n1p2`
   flips the call's OWN mount-namespace view to rw; writes then land on the real, shared ext4
   superblock (the host keeps its own view rw). Proven persistent: a marker written inside the
   rw window was readable from the next, fresh ro namespace. Remount by device PATH works
   because mount(8) matches the source string already in the mount table - no /dev node needed
   (the sandbox's /dev has no nvme nodes at all).

## Analysis against the current code

Environment fingerprint matches our bwrap read_only tier: fresh mount ns per call, `/dev/nvme*`
absent (`--dev /dev` minimal), private pid ns (PID 1 is the sandbox's own), root mount shown as
`/dev/nvme0n1p2 / ext4 ro,...` (`--ro-bind / /`).

- **Way 3 — STILL THERE, the live hole.** `sandbox.py` runs the sandbox as real root and drops
  only `cap_kill` (`DROP_CAPS`). CAP_SYS_ADMIN is kept, so sandbox root can:
  - `mount -o remount,rw <device>` any ro bind whose superblock is rw (ours: the host root, and
    every ro-bound path), because the kernel only checks CAP_SYS_ADMIN in the superblock's user
    ns (init) - the per-mount ro flag is not a lock without a user ns;
  - `setns` into other namespaces, mount/umount/pivot_root anything - all CAP_SYS_ADMIN.
  ANALYSIS §caps already noted CAP_SYS_ADMIN as "available as extra hardening if wanted" and
  that each drop needs its own measurement. This is the measurement that forces it.
- **Way 1 — closed by default today, was open then.** Issue 27 masks docker.sock unless the
  operator enabled the switch; issue 44 routes it through the read-only proxy (GET/HEAD only,
  everything else 403) when enabled; issue 52's create flag is off per connection by default;
  containerd is punched whole (issues 46/49). So `docker run` cannot reach a daemon today unless
  the operator explicitly enabled create. The report's success was likely BEFORE those updates
  were deployed on the target - to verify: target's daemon version + current settings.
- **Way 2 — cannot happen at a sandboxed tier in the current code.** read_only and user both
  `--ro-bind / /` unconditionally; admin is the only tier without containment. If calls at
  ~18:20 ran with an rw root view, they ran at the ADMIN tier (system default or the
  connection's), or on an older build. Diagnostic: the history db records the tier per call -
  query the calls around that window on the target.

## Fix (to be measured, then implemented)

Extend `DROP_CAPS` in `sandbox.py` (read_only tier only - the user tier already drops to a
non-root uid, which loses all capabilities): add `cap_sys_admin`, `cap_sys_module` (insmod =
kernel code execution), `cap_setpcap` (insurance against re-adding dropped caps). The capsh
wrapper already exists and runs INSIDE the sandbox; bwrap's own mounts (ro-bind, tmpfs punches)
happen before capsh and are unaffected.

Questions the probe must answer (measured, not guessed - project rule):

1. Reproduce way 3 with the CURRENT recipe (drop cap_kill only): remount succeeds, write lands
   on the host fs. (Control: same remount refused at the user tier's uid.)
2. With the extended drop: remount BLOCKED (EPERM), and the nested trick too -
   `unshare --user --mount` then remount must fail as well (expected: the kernel locks the ro
   flag of existing mounts when a new user ns is entered, MNT_LOCK_READONLY - measure it).
3. Legitimate behaviour must survive the extra drops: the sandbox suite (reads of anything,
   /tmp writes, kills, private /proc) re-run as root on the target.
4. `/proc/sysrq-trigger`: visible in the private proc? Writable by sandbox root? Does writing
   it need CAP_SYS_ADMIN (then the drop covers it) or not (then mask it with the /dev/null
   trick, conditional on existence, like DOCKER_SOCK)?
5. Way 1 today: from inside the sandbox, `docker run` must fail (socket masked); with the
   switch ON, POST create must 403 at the proxy.

## Diagnostics on the target (way 2 + way 1 context)

- installed daemon version/date (`/usr/share/cockpit-mcp-daemon/`), service start time
- `settings` table: default_tier/mode history is gone (overwritten), but expose_container_sockets
  and the config.ini `writable_paths` are visible; the calls table carries the tier PER CALL -
  list calls of the escape window with their tiers
- whether /srv/services/unsloth (the report's target dir) exists here at all

## Status

- [x] probe written and run on the target (questions 1-5)
- [x] fix implemented (DROP_CAPS + sysrq mask)
- [x] sandbox suite re-run as root on the target: 38 passed, 0 failed, 2 skipped
- [ ] way-2 diagnostic answered (history tiers of the window) - **cannot run here**: the test
      target has no cockpit-mcp installed (no history db, no deployed daemon). Needs the host
      where the escape was reported.
- [x] docs updated

## Measurements (tools/probe-remount-remote.sh, target = the test container, kernel 6.12)

The test target's root is overlay, NOT the reported ext4 host, so way 3 could not be
reproduced here (overlay refuses remount rw with EINVAL even WITH the caps kept). What the
probe established:

1. The cap gate is the fix's mechanism and it works: with the current recipe (cap_kill only)
   a remount attempt reaches kernel option validation (EINVAL on overlay); with the extended
   drop every mount attempt dies EPERM at the capability check - which is filesystem-
   independent, so it holds on the reported ext4 host too.
2. **The mknod hole is real and was measured**: with the current recipe sandbox root creates
   raw device nodes in writable /tmp (`MKNOD-BLK-OK-HOLE`, `MKNOD-CHR-OK-HOLE`) - on the
   reported host that is a direct disk bypass of the ro view. With the extended drop: both
   EPERM. This was NOT in the original report - found while auditing the kept capabilities.
3. Nested user-ns trick: blocked both with and without the drop on this target (overlay
   EINVAL confound); on ext4 the kernel's per-superblock-userns capability check (child userns
   caps do not count for the init-userns superblock) plus MNT_LOCK_READONLY cover it.
4. /proc/sysrq-trigger: present in the sandbox's private proc, but writes fail EROFS even with
   the old recipe HERE. The reported host's kernel was never probed, so it is masked anyway
   (--dev-bind /dev/null, conditional on existence, the DOCKER_SOCK pattern).
5. Deployed state: this target has no cockpit-mcp installed - way 1/way 2 context must be
   checked on the real host (see below).

A test-side scare along the way: the first regression check decoded the cap sets with WRONG
bit positions (module/rawio/admin/boot/mknod off by one or two). The measured sandbox set
(0x1fff79cfedf) equals the host baseline (0x1ffffffffff, 41 caps) minus exactly the seven
requested bits under the CORRECT numbering - capsh dropped precisely what was asked. The
probe's EPERM results were real all along.

## The fix (implemented)

- `sandbox.py` `DROP_CAPS`: cap_kill + cap_sys_admin + cap_sys_module + cap_setpcap +
  cap_mknod + cap_sys_rawio + cap_sys_boot. The user tier needs none of it (setpriv drops to
  a non-root uid, losing all caps); admin is unsandboxed by definition.
- `sandbox.py` read_only branch: /proc/sysrq-trigger masked with /dev/null where the kernel
  exposes it.
- `tests/test_sandbox.py`: new regression section - cap bits absent from every set (hex from
  /proc/self/status, format-independent), remount refused, mknod refused, and the sandbox
  still has capabilities.

## What remains on the REAL host (the one where the escape was reported)

1. Deploy the updated daemon (the page's update button, or install.sh), then re-run
   `tools/probe-remount-remote.sh` with `tools/remote.env` pointing there: sections 1-4 must
   show WROTE->... actually: section 1 will now show BLOCKED everywhere (the fix is in).
2. Way 2 (the rw view window): query `/var/lib/cockpit-mcp/history.db` - the calls table
   carries the tier per call. Calls at admin tier explain an rw view; if every call of that
   window says read_only/user, something else is going on and a new issue is needed.
3. Way 1 (docker bind mounts): check the settings table / page for the Docker switch state and
   the connection's create flag. Current code masks the socket by default and the proxy 403s
   create; the report's success was likely on a pre-issue-27/44 build.
4. Check the real host's config.ini `writable_paths` - if it ever contained `/` or broad
   paths, that also explains writes (and issue 60's page can now clear it).
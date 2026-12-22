# 43 — user tier home not writable: ProtectHome=read-only shadows it

## Symptom (live, 2026-12-12)
User tier (uid 1000): everything correct except "own home writable" — `touch /home/<user>/.t`
fails with EROFS. The operator confirmed /home is writable on the host at the same time.

## Diagnosis (measured, not theorised)
1. Host init mount table (`/proc/1/mountinfo` read from a read_only sandbox): **there is no /home
   mount at all** — /home is a plain directory on the rw root (259:2). The earlier "host /home is
   mounted ro" conclusion was WRONG; it was read from inside the sandbox namespace, not the host's.
2. The sandbox's mountinfo shows two entries the recipe never asked for:
   `259:2 /home -> /home ro` and `259:2 /root -> /root ro`, stacked on the ro-bound /.
3. They are inherited: the systemd unit ships `ProtectHome=read-only`, so the DAEMON's own mount
   namespace has /home and /root ro-bound. bwrap copies the daemon's mount tree (unshare without
   emptying), so every sandbox inherits those ro binds.
4. The user tier's `--bind /home /home` then resolves the source path THROUGH the inherited ro
   bind (innermost mount wins) and copies its ro flag. The sandbox cannot remount it rw: the ext4
   superblock belongs to the init userns.

## Fix
`plugin/install.sh`: drop `ProtectHome=read-only` from the unit. The daemon does not need home
protection — the sandbox recipe is the security boundary, and ProtectHome actively breaks the
user tier's promised feature. install.sh rewrites the unit on every run, so the next update
picks it up (or: `sudo sed -i '/ProtectHome/d' /etc/systemd/system/cockpit-mcp.service &&
sudo systemctl daemon-reload && sudo systemctl restart cockpit-mcp`).

## Verify after deploy
User tier: `touch /home/<user>/.t && rm /home/<user>/.t` must succeed; `mountinfo` must show a single
rw /home entry; shadow still blocked; /tmp still writable.
## Resolved (2026-12-12)
After the update: user tier (uid 1000) — `touch /home/<user>/.mcp-test` OK, mountinfo shows a single
`259:2 /home -> /home rw` entry (master:1, straight from the host group, no ProtectHome shadow),
shadow still blocked, /tmp writable, /etc EROFS, own child killable. Moved to completed.

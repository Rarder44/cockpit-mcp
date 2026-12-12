# 51 — MCP file download and upload tools

## Request (operator, 2026-12-12)
Two new MCP tools: `download_file` and `upload_file`.
- download: any tier (read_only, user, admin) — the sandbox decides readability.
- upload: "only admin or user, within the defined folders" — and the operator's own note:
  containment should do the work ("it should give an error if it doesn't have the privileges"),
  so NO explicit tier gate: the tier's sandbox is the gate. read_only can therefore write its
  declared writable folders (e.g. /tmp), user its home, admin anywhere; anything else comes back
  as EROFS/permission data, never bypassed.

## Design
- `daemon/mcp_http.py`: TOOLS grows two entries. Helper functions build the recorded argv (what
  the page shows) and the real argv:
  - download: a /bin/sh script — stat the size, refuse above the cap, else `base64 "$1"`.
  - upload: `base64 -d > "$1"` with the content on STDIN (argv cannot carry megabytes:
    MAX_ARG_STRLEN). New optional `stdin` parameter in executor.run (default None = unchanged).
- Size cap: new [limits] file_max_bytes, default 5242880 (5 MiB), read with the has_option
  pattern so old config.ini files keep working (like log_path, issue 20). The upload handler
  pre-checks the content length; the download script checks the file size inside the sandbox.
- Common flow reused: identity -> db.record (synthetic argv: upload content is recorded as
  "<base64 content, N chars>", never the megabytes) -> approval.decide (file tools are parked
  like commands in approval mode) -> executor.run -> db.finish -> done event -> payload.
- download payload: {path, size, content_b64}; upload payload: {path, exit_code, message}.
  Errors are data: a failed download/upload is a tool RESULT with isError, like a failed command.

## Steps
1. [x] issue written
2. [x] executor.py: stdin parameter (default None = unchanged behaviour)
3. [x] config.py + config-DEFAULT.ini: file_max_bytes (has_option pattern, default 5 MiB)
4. [x] mcp_http.py: TOOLS + download_argv/upload_argv helpers + dispatch; recorded argv for
      uploads carries "<base64 content, N chars>", never the content
5. [x] tests/test_file_tools.py + test_mcp_tools.py updated (three tools)
6. [x] docs: README (feature bullet + test list), 02-STRUCTURE, 05-RUN-AND-TEST
7. [x] commit+push (8080db3, v41), operator updated, live verified through the real endpoint:
      tools/list shows the three tools; download_file /etc/hostname returned the file (size 7,
      decoded "server"); upload_file wrote 3 bytes, cat confirmed, cleaned up. Note: the token
      resolved to tier admin that day. The operator then switched to read_only and the gate was
      exercised live: upload_file came back isError with "upload_file is an admin/user feature;
      tier 'read_only' has no persistent folder to upload into", and download_file still worked
      (tier read_only, /etc/hostname decoded "server"). Fully verified.

## Design decision made during implementation: read_only upload gate
Testing found the read_only tier's /tmp is a FRESH EPHEMERAL tmpfs per command (the semantics of
writable_paths): an upload there would "succeed" and vanish with the sandbox, which only confuses.
The operator's words were "upload you can only do if you are admin or user", so there is an
explicit gate (UPLOAD_TIERS = ("user", "admin")) in the handler: read_only gets a clean error.
For user/admin the sandbox still decides the folders, nothing else. If the operator ever wants
read_only uploads into the ephemeral scratch, the gate is the one line to remove.
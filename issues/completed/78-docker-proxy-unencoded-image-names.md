# Issue 78: the proxy rejects unencoded image names (slashes), breaking compose

## The report (operator, live against the sandbox-exposed socket)
> The MCP server's docker API access layer rejects request paths that contain an unencoded image
> name (i.e., slashes inside a path segment) — but the official Docker CLI always sends image
> names unencoded, which is exactly what docker compose needs to resolve images.

Reproduction, same request two ways through the sandbox's `/var/run/docker.sock`:

```
GET /v1.57/images/ghcr.io%2Fcaozhiyuan%2Fcopilot-api%3Alatest/json   -> 200 (one segment: %2F is not a slash)
GET /v1.57/images/ghcr.io/caozhiyuan/copilot-api:latest/json         -> 403 {"message": "method/path not allowed"}
```

The CLI's wire traffic (captured): `GET /v1.57/images/ghcr.io/caozhiyuan/copilot-api:latest/json?manifests=1`
— raw slashes AND a query string. This one call is what makes `docker compose up` die with
"unable to get image 'ghcr.io/...'": compose/pull asks image inspect FIRST (issue 56), and for any
multi-segment name the proxy 403s it.

## Where the bug is
`docker_ro_proxy.py`, `_IMG_INSPECT`:

```python
_IMG_INSPECT = re.compile(r"^/(?:v\d+(?:\.\d+)*/)?images/([^/]+?)/json$")
```

`[^/]+?` forbids slashes in the name segment. An encoded name (`%2F`) is one segment and matches;
the CLI's raw slashes make the path multi-segment, `_IMG_INSPECT` misses, the request falls through
to `self.allowed.match(bare)` (ALLOWED_PATH has no image-inspect entry - issue 56 deliberately
gates inspect on `can_create`, which only exists in a filter), and the deny is 403 "method/path
not allowed". The query string is NOT a second problem: `authorize()` receives `bare` (the path
with `?...` already stripped), so `?manifests=1` never reaches the regex.

The real Engine has no such rule and tolerates unencoded names (its router matches the remainder);
the 403 is the proxy's, per-connection-filter variant (`_json_reply` shape confirms the filter
path, not the shared unfiltered proxy).

## The fix (planned)
- `_IMG_INSPECT`: the name group becomes `(.+)` - slashes allowed, `$` anchor keeps it honest
  (`/images/json` - the LIST - still cannot match: after `images/` there is no `/json` tail left).
- While there: add the optional `(?:libpod/)?` prefix the sibling regexes (`_CIDS`, `_EXEC_*`)
  already carry - podman's image inspect is `/v4.0/libpod/images/<name>/json` and was missed the
  same way. Same gate (can_create), zero regression risk: a path that does not match stays 403.
- The shared UNFILTERED proxy stays strict (no image inspect at all): issue 56 gates inspect on
  `can_create`, a filter-less proxy has no checkbox concept - fail closed, as designed.
- Tests (test_docker_ro_proxy.py, image-inspect section): unencoded multi-segment name passes with
  create on (fake sees the exact path incl. `?manifests=1`), 403s with create off, the encoded
  form still passes, the LIST stays unconditional.

## The operator's audit list - classified (no code change unless the operator says so)
- `POST /images/<name>/tag` (even encoded) - BLOCKED BY DESIGN: the write section of
  `authorize()` has no tag case; tagging changes the image store. Question for the operator:
  gate it on the create/pull checkbox, or keep it refused?
- `POST /containers/<id>/commit` -> 404 "page not found" - NOT the proxy: that body is
  gorilla/mux's route-not-found from the REAL daemon (the proxy's own 404 is a JSON
  {"message": "No such container: ..."}). Most likely the test omitted the /v1.x prefix, which
  the daemon requires. With the prefix, commit rides the normal container-write gate (write_ok).
- `GET /containers/<id>/export` - not on ALLOWED_PATH (json|logs|stats|top|archive only). Note the
  oddity: `archive` IS allowed (issue 44: host root can read the overlay dirs anyway) and archive
  can read any path inside the container, so export adds nothing new - probably an oversight in
  the list, but it is the operator's call.
- `GET /images/<name>/get` (save), `/images/load` - not on the lists: image-store reads/writes.
  Same question as tag: allow under create, or keep refused?
- `docker exec` - BY DESIGN (issue 52): gated on the write list / new / created-by-this-proxy.
  "read-only proxy: method/path not allowed" was the shared filter-less proxy answering POST;
  with a filter it is the write gate.
- create-body `CapAdd` / `SecurityOpt` - BY DESIGN (issue 64): refused outright, never stripped.
  CapDrop is fine because the filter only refuses CapAdd.
- bind sources resolved through symlinks against the writable paths - BY DESIGN (issue 64,
  `_bind_ok`): docker's bind follows the source's symlinks, so both sides go through realpath.

## Done when
- [x] `_IMG_INSPECT` accepts unencoded multi-segment names (docker) and the libpod prefix (podman).
- [x] tests: unencoded passes with create on (query string included), 403 with create off,
      encoded still passes, list unconditional.
- [x] 02-STRUCTURE.md updated.
- [ ] operator decides on the audit questions (tag / load / save / export).

## How it was solved
One regex: `_IMG_INSPECT`'s name group went from `([^/]+?)` to `(.+)`, plus the optional
`(?:libpod/)?` prefix the sibling regexes already carry. Everything else was verification that
the rest of the machine keeps its shape:
- the LIST (`/images/json`) cannot match the new regex (no `/json` tail left after `images/`) and
  stays unconditional via ALLOWED_PATH - checked by hand and by the existing tests;
- the query string was never a second problem: `authorize()` gets `bare` (path without `?...`),
  and the forwarded request keeps it - the fake dockerd test asserts the exact CLI path WITH
  `?manifests=1`;
- the gate is unchanged: inspect follows `can_create` (issue 56) - create on passes both
  encodings, create off 403s both, the fake saw nothing when refused;
- the shared unfiltered proxy stays strict (no inspect): issue 56 gates inspect on the checkbox,
  a filter-less proxy has none - fail closed.
Tests: test_docker_ro_proxy.py 52/52 (6 new issue-78 checks), test_container_filter.py 101/101.

## Open question for the operator (the audit list, no code changed)
`POST /images/<name>/tag`, `/images/load`, `GET /images/<name>/get` (save) and
`GET /containers/<id>/export` are all refused today and all ride the same question: image-store /
bulk reads and writes - allow them under the create/pull checkbox, or keep them refused?
(`commit` was NOT refused by the proxy: "404 page not found" is the real daemon's route miss,
most likely a missing /v1.x prefix; with the prefix commit rides the normal write gate.)
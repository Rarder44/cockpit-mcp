# 38 — Approved command stuck at "output loading…"

## Symptom (operator)
Approving a command left its expanded row showing "output loading…" forever. Collapse + reopen
made the output appear.

## Cause
The output of a row is fetched only inside the EXPAND CLICK handler (onRowAction), and only when
the id is already in `calls`. A row expanded while still PENDING never triggers that path: when
the resolved event lands and the call arrives in the history, it is rendered expanded with
`detailData[id]` missing and nothing ever asks for it. Collapse/re-expand re-runs the click path
(now the id is in `calls`) — hence the workaround.

## Fix
`renderCalls()` asks for the output of every expanded row that is in the history and has no
detail yet, once per row (a `detailRequested` guard so repeated renders do not spam "get").
The click path stays as it is.

## Done-Solved: renderCalls now fetches the output of every expanded history row that has no detail yet,
guarded by detailRequested (once per row); delete cleans the guard too. New test section:
expand-while-pending sends no get, the history render does, output appears without a click.
test_plugin 50/50.

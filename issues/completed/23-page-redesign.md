# 23 — Page redesign: commands table in the centre, approvals below, modern look

Status: **completed**

## What the operator asked
- Centre of the screen: THE list of all commands, one row per command, table-like:
  - col 1: the little arrow that expands a card with the complete command;
  - col 2: wide column, the command, truncated when too long;
  - col 3: the return status (how the command came back);
  - buttons: a delete button per row ("for now that's enough");
  - alternating row colours; the list is always scrolled to the bottom (newest last), scrolling
    up shows the whole history.
- Below the table: the incoming commands (approvals), each with the type on the LEFT (tier/mode:
  approval vs auto), the command compacted like the table, expandable to the full output, and on
  the RIGHT the checkmark/cross to accept or refuse.
- Small copy buttons on the expanded cards: copy the command, copy the output.
- The old "Registered clients" block in the middle is confusing (the operator does not know what
  "name" means): move it out of the way (collapsible, at the bottom) and explain it. Commands are
  stateless, several MCP servers may connect at once - that stays.
- Overall: complete graphical review, modern, pretty, functional, space used properly.

## Plan
1. daemon: issue 22 first (delete).
2. index.html + style.css rewritten around: header (title, status chip, search, refresh,
   updates), commands table (sticky header, alternating rows, expand cards, copy buttons,
   delete), approvals block, collapsible "MCP clients" at the bottom, daemon log.
3. app.js: render oldest-first, keep scrolled to bottom (unless the operator scrolled up to
   read), expand state per row (fetch output on first expand), delete sends {cmd:"delete"},
   approvals render with tier/mode badge left + approve/reject right, copy helper.
4. tests/test_plugin.js updated to the new structure; test_control_socket.py for issue 22.

## How it was solved
- issue 22 gave the daemon `{"cmd": "delete"}` first.
- index.html + style.css rewritten: top bar with a status dot, cards on a soft grey background,
  sticky table header, alternating row colours, chips for state (exit code, tier, mode).
- app.js: `renderCalls()` oldest-first, pinned to the bottom via a `dataset.atBottom` flag on
  `#calls-scroll` (scroll-up-to-read keeps its place); expand fetches the output once
  (`detailData`); delete is optimistic and sends `{cmd:"delete"}`; copy buttons use
  `navigator.clipboard` with the button as feedback; approvals render tier/mode chips on the
  left and checkmark/cross on the right, reason box inside the expanded card.
- "MCP clients" (the old registrations block) moved to the bottom as a collapsible `<details>`
  with a plain-language explanation of name/token/tier/mode, since commands are stateless.
- Tests: test_plugin.js 34/34 (new checks: tier chip on approval rows, expand-fetches-output,
  delete sends delete, dot-down), test_update.js 21/21, test_control_socket.py 18/18.
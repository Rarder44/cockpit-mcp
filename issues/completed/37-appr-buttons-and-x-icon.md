# 37 — Approvals buttons overflow; delete icon becomes an X

## Problems (operator)
1. In "Waiting for your decision", the ✓ and ✕ buttons sit too far right and the ✕ sticks out
   beyond the table edge. CSS problem.
2. The per-row delete button in the Commands log is a little hand (🗑 renders as a hand in the
   console font). It must be an X.

## Cause
1. `.col-act` is 2.6rem wide (sized for ONE small button in the commands table). The approvals
   rows put TWO buttons (✓ ✕) in that cell: ~3.5rem of buttons in a 2.6rem column, so they
   overflow the cell and the card. The approvals list has no thead, so its rows can use their
   own grid template.
2. app.js draws the delete button with the trash-emoji \ud83d\udd91, which some fonts render as
   a hand.

## Plan
- `plugin/style.css`: `.approvals .row` gets its own wider last column (4.4rem);
  `.col-cmd` gets `overflow: hidden` so a long nowrap chip can never push past the card.
- `plugin/app.js`: the delete button character becomes ✕ (\u2715), same as the reject chip.
- tests: test_plugin.js unchanged if it does not assert the emoji (checked); run it anyway.

## Done-Solved: .approvals .row grid widened (last column 4.4rem, status 9rem), .col-cmd overflow
hidden, delete button now \u2715 (X). test_plugin 47/47.

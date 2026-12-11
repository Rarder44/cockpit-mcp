# 34 — Classic loading spinner instead of the gear

## Request
The gear symbol in the installing button looks off-center/ugly. Use the classic one: an
incomplete circle spinning around itself.

## Done
-Solved: `<span class="spinner">` (empty) instead of the ⚙ character; `.spinner` is a ring
with one open quarter (border + transparent side), 1s linear rotate. test_update.js updated
to look for "spinner"; 15/15 and 41/41 pass.

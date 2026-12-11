# 30 — The update button installs; no more yellow banner

## Request
The "v" button (btn-check-ver) checks for updates and turns blue "update vN" when there is one.
Change it so the blue button says "Install update vN" and a second click on the SAME button starts
the installation. The yellow "New version N available" banner (with its Install/Later buttons)
is removed.

## Plan
- `plugin/app.js`:
  - `renderUpdate()`: when `update` is set the button text becomes "Install update vN" (blue);
    the whole `update-banner` block at the end of the function is deleted.
  - `attachEvents()`: `btn-check-ver` click → if `update` is set call `installUpdate()`,
    else `checkUpdate()`. The `update-banner` click listener is deleted.
  - comments mentioning the banner adjusted.
- `plugin/index.html`: delete the `#update-banner` div and its comment.
- `plugin/style.css`: delete the `.update-banner` rules (kept short reason comment).
- `tests/test_update.js`: banner assertions replaced with button assertions
  (button says "Install update v12", clicking it installs, after install the button is green again).

## Done-Solved: btn-check-ver click now does `update ? installUpdate() : checkUpdate()`; the blue state
says "Install update vN"; #update-banner div, its CSS block and its click handler are gone.
test_update.js rewritten around the button (14/14), test_plugin.js still 41/41.

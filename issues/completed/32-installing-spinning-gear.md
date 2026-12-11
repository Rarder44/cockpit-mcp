# 32 — "installing" + spinning gear in the update button while it installs

## Request
When the blue "Install update vN" button is clicked and the installation runs, the button text
must become "installing" with a spinning gear inside the button.

## Plan
- `plugin/app.js`: new `installing` flag. `installUpdate()` sets it (and no longer uses
  `checkStatus` for the installing text); cleared on success and on failure. `renderUpdate()`
  renders the installing state FIRST: "installing" + a spinning gear span, keeping the blue
  `upd-new` class so it still reads as the update button.
- `plugin/style.css`: `.spin` keyframes (rotate 360deg, 1s linear infinite), gear font-size.
- `tests/test_update.js`: right after the install click, the button says "installing" with the
  spinner and is still blue; the existing "green again after install" check stays.

## Done-Solved: `installing` flag in app.js; renderUpdate renders it first ("installing" +
<span class=spin> gear &#9881;, still blue upd-new); .spin/@keyframes spin in style.css.
One catch found by the test: nested double quotes in innerHTML — single-quoted the string.
test_update.js 15/15, test_plugin.js 41/41.

# 74 — The privilege banner's Approve/Decline buttons live under the settings panel

## Operator report (2026-12-16, live test of issue 67)

"The yellow bar that shows up is correct, and it's in the right place too, but it overflows
under the settings menu on the right, and I think the buttons are underneath it." The request
parked, the banner appeared - but the operator could not click Decline.

## Root cause

`#priv-banner` is a direct child of `<body>` (index.html:49), NOT inside `<main>` (which starts
at :133). `main` reserves `margin: .8rem 19.75rem 0 1rem` - the right margin IS the border area
where the fixed `.side-menu` (settings panel, `position: fixed; z-index: 20`, issue 31) lives.
The banner only has `margin: .8rem 1rem 0`, so it spans the full body width; its right edge -
where `.priv-from { margin-left: auto }` pushes the from-text and the `.priv-actions` buttons -
runs under the z-index-20 panel. The buttons are there, invisible and unclickable.

(The daemon-down `#banner` has the same geometry but is left-aligned content - its Install
button was clickable in the issue-68/69 flow; only the priv banner's right-aligned actions are
affected. Fix that block only.)

## Fix

- plugin/style.css: `.priv-banner` gets the same right-border clearance as `main`
  (`margin: .8rem 19.75rem 0 1rem`) plus the same narrow-screen media query (`max-width: 64rem`
  -> `margin-right: 1rem`, where the side-menu is static anyway). Same numbers as main's rule:
  19.75rem clears the 18.25rem panel plus a gap.
- tests/test_plugin_priv.js: a regression check that the rule is present (CSS layout cannot be
  exercised by the DOM stubs; the grep guard at least catches an accidental removal).

## Resolution

(to be filled in when done)
## Resolution

`.priv-banner` now carries main's clearance: `margin: .8rem 19.75rem 0 1rem` (the right margin
IS the side-menu border area, issue 31) plus `@media (max-width: 64rem) { margin-right: 1rem }`
where the panel is static. tests/test_plugin_priv.js: 2 grep guards (the rule + the media
query), 18 checks green; test_plugin.js 94 green. The operator confirms with the eyes after the
page update - CSS layout is not testable through the DOM stubs.

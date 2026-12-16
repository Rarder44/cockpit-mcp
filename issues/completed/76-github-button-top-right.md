# 76 - GitHub button in the toolbar

## What the operator asked for
A small square button in the top right of the screen, next to the Reload button (on its right),
with the GitHub logo; clicking it opens the project's GitHub page in a new tab.

## Plan
- `plugin/index.html`: an `<a id="btn-github" ... target="_blank" rel="noopener">` right after
  `#refresh` (before the version button), carrying the GitHub mark as an inline SVG. An anchor,
  not a button: the new tab is native behaviour (middle-click and copy-link work too), no JS
  needed, and cockpit's CSP does not restrict navigation. Repo URL from `git remote`:
  https://github.com/Rarder44/cockpit-mcp. The SVG path comes from the canonical simple-icons
  github.svg (fetched, not typed from memory - a wrong path draws a broken logo).
- `plugin/style.css`: `.btn-github` - small square. The global `box-sizing: border-box` (line 24)
  makes width = height = 2.1rem match the Reload button's height; padding 0, SVG centred with
  flex; `fill: currentColor` so it follows the .btn colour and the hover accent for free.
- Test: `tests/test_plugin_github.js` - a static guard, same regex style test_plugin_priv.js
  uses: the anchor sits after #refresh, href points at the repo, target=_blank + rel=noopener,
  and the square rule is present in style.css.

## Done when
- The button shows between Reload and the version button, square, with the GitHub mark.
- Click opens https://github.com/Rarder44/cockpit-mcp in a new tab.
- The guard test passes; the existing plugin tests still pass.
## How it was solved
- `plugin/index.html`: `<a id="btn-github">` inserted right after `#refresh` (before the version
  button), href = the repo URL from `git remote`, target=_blank rel=noopener, title/aria-label
  "cockpit-mcp on GitHub", the simple-icons mark as inline SVG (fetched from the canonical
  source, not typed - a wrong path would draw a broken logo).
- `plugin/style.css`: `.btn-github` (2.1rem square, padding 0, flex-centred; the global
  border-box makes width = height the real size) + `.btn-github svg` (1.05rem, fill:
  currentColor so the .btn hover accent carries the mark).
- Anchor rather than button: the new tab is native (middle-click / copy-link work), no JS, and
  cockpit's CSP does not restrict navigation.
- `tests/test_plugin_github.js`: 6 static checks, green; the existing plugin tests (94 + 24 +
  18 + 12) still pass.

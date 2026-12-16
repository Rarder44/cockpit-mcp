/*
 * One feature: the GitHub icon button in the toolbar (issue 76) - a small square link next to
 * Reload that opens the project's GitHub page in a new tab.
 *
 *   node tests/test_plugin_github.js
 *
 * Static guard: the button is plain HTML/CSS (an anchor, no JS), so there is nothing to run -
 * the checks read the page source, same regex style as the CSS half of test_plugin_priv.js.
 */
"use strict";
const fs = require("fs");
const path = require("path");

let passed = 0, failed = 0;
function check(name, cond, detail) {
    if (cond) { console.log("  PASS  " + name); passed++; }
    else {
        console.log("  FAIL  " + name + " " + (detail === undefined ? "" : JSON.stringify(detail)));
        console.log("\nSUMMARY: stopping at the first failure");
        process.exit(1);
    }
}

const html = fs.readFileSync(path.join(__dirname, "..", "plugin", "index.html"), "utf8");

// ===== the anchor: present, between Reload and the version button =====
const iRefresh = html.indexOf('id="refresh"');
const iGithub = html.indexOf('id="btn-github"');
const iVer = html.indexOf('id="btn-check-ver"');
check("the GitHub button sits right after Reload, before the version button",
      iRefresh >= 0 && iGithub > iRefresh && iVer > iGithub,
      { iRefresh, iGithub, iVer });

const anchor = html.match(/<a id="btn-github"[^>]*>/);
check("it is an anchor with the repo URL",
      anchor && /href="https:\/\/github\.com\/Rarder44\/cockpit-mcp"/.test(anchor[0]),
      anchor && anchor[0]);
check("and opens in a new tab, safely",
      anchor && /target="_blank"/.test(anchor[0]) && /rel="noopener"/.test(anchor[0]),
      anchor && anchor[0]);

// the mark itself: an inline SVG with path data inside the anchor (no external image)
const aStart = html.indexOf('id="btn-github"');
const aEnd = html.indexOf("</a>", aStart);
const inner = html.slice(aStart, aEnd);
check("the GitHub mark is inline SVG with a path",
      /<svg[^>]*viewBox="0 0 24 24"[^>]*>/.test(inner) && /<path d="M12 /.test(inner),
      inner.slice(0, 120));

// ===== the square rule in the CSS =====
const css = fs.readFileSync(path.join(__dirname, "..", "plugin", "style.css"), "utf8");
const rule = css.match(/\.btn-github \{[^}]*\}/);
check(".btn-github is a small square (border-box: width = height, no padding)",
      rule && /width: 2\.1rem/.test(rule[0]) && /height: 2\.1rem/.test(rule[0]) && /padding: 0/.test(rule[0]),
      rule && rule[0]);
const svgRule = css.match(/\.btn-github svg \{[^}]*\}/);
check("the mark fills with currentColor so the hover accent works",
      svgRule && /fill: currentColor/.test(svgRule[0]),
      svgRule && svgRule[0]);

console.log("\nSUMMARY: " + passed + " passed, " + failed + " failed");
process.exit(failed ? 1 : 0);
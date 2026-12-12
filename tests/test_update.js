/*
 * One feature: the page's auto-update logic (check, button state, install) against a stubbed
 * cockpit. Since issue 30 the update state lives in the button itself: blue "Install update vN",
 * a second click installs. There is no banner anymore.
 *
 *   node tests/test_update.js
 *
 * The stub answers the GitHub API call with a canned release. Nothing touches the network and
 * nothing is installed: we check the argv the page would spawn.
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

let passed = 0;
function check(name, cond, detail) {
    if (cond) { console.log("  PASS  " + name); passed++; }
    else {
        console.log("  FAIL  " + name + " " + (detail === undefined ? "" : JSON.stringify(detail)));
        console.log("\nSUMMARY: stopping at the first failure");
        process.exit(1);
    }
}

// ===== a DOM small enough to read (same as test_plugin.js) =====
function el(id) {
    return {
        id: id, innerHTML: "", textContent: "", className: "", hidden: true, value: "",
        listeners: {},
        addEventListener: function (t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
        fire: function (t, e) { (this.listeners[t] || []).forEach(function (f) { f(e || {}); }); },
        closest: function () { return null; },
        setAttribute: function () {}, title: "", disabled: false,
    };
}
const nodes = {};
function get(id) { return nodes[id] || (nodes[id] = el(id)); }

// ===== what the page spawned, and what the stub answers =====
const spawns = [];
const spawnOpts = [];
let releaseBody = JSON.stringify({
    tag_name: "v12",
    assets: [{ name: "install.sh", browser_download_url: "https://example.test/install.sh" }],
});
let releaseFails = false;
let hangSpawn = false;   // il caso issue 18: la promise non si risolve mai

function responder(argv, opts) {
    spawns.push(argv);
    spawnOpts.push(opts);
    if (hangSpawn) return new Promise(function () {});   // non settle, mai
    if (argv[0] !== "curl") return Promise.resolve("installer output");
    if (releaseFails) return Promise.reject(new Error("no network"));
    // The check hits the API; the download writes to a file.
    if (argv.indexOf("-o") >= 0) return Promise.resolve("");
    return Promise.resolve(releaseBody);
}

const sandbox = {
    console: console,
    Promise: Promise,
    document: { getElementById: get, querySelector: function () { return null; } },
    setTimeout: setTimeout,
    clearTimeout: clearTimeout,
    cockpit: { channel: function () { return { valid: true, addEventListener: function () {}, send: function () {}, close: function () {} }; }, spawn: responder },
};
let reloadCalls = 0;   // issue 50: clicking the post-install button reloads the page
sandbox.location = { reload: function () { reloadCalls++; } };
sandbox.window = sandbox;
vm.createContext(sandbox);

// A "released" copy: version.js as generate_install.sh would have injected it.
const versionSrc = fs.readFileSync(path.join(__dirname, "..", "plugin", "version.js"), "utf8")
    .replace('var VERSION = "dev"', 'var VERSION = "9"')
    .replace('var UPDATE_REPO = ""', 'var UPDATE_REPO = "Rarder44/cockpit-mcp"');
vm.runInContext(versionSrc, sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "app.js"), "utf8"), sandbox);

const API = "https://api.github.com/repos/Rarder44/cockpit-mcp/releases/latest";

async function main() {
    await new Promise(function (r) { setTimeout(r, 10); });   // let main() settle

    console.log("=== at startup it checks the GitHub releases of UPDATE_REPO");
    // The page also tails the daemon log at startup (issue 20); this test is about the update
    // spawns, so only those are counted.
    const curlSpawns = spawns.filter(function (a) { return a[0] === "curl"; });
    check("one curl spawn was made", curlSpawns.length === 1, spawns);
    check("with curl against the releases API",
          curlSpawns[0][2] === API, curlSpawns[0]);

    console.log("=== a newer release turns the button into the install button (issue 30)");
    check("the button says install update with the version",
          get("btn-check-ver").textContent === "Install update v12"
              && /upd-new/.test(get("btn-check-ver").className),
          get("btn-check-ver").textContent + " / " + get("btn-check-ver"));

    console.log("=== Install downloads the release installer and runs it as root");
    spawns.length = 0; spawnOpts.length = 0;
    // il pulsante e' ora sia check sia install: si ri-clicca (issue 30)
    get("btn-check-ver").fire("click");
    // issue 32: while the installer runs the button is blue "installing" + spinning gear
    check("the button says installing with a spinning gear while installing",
          /installing/.test(get("btn-check-ver").innerHTML)
              && /spinner/.test(get("btn-check-ver").innerHTML)
              && /upd-new/.test(get("btn-check-ver").className),
          get("btn-check-ver").innerHTML + " / " + get("btn-check-ver").className);
    await new Promise(function (r) { setTimeout(r, 10); });
    check("it downloaded to the cache file",
          spawns[0][0] === "curl" && spawns[0][2] === "https://example.test/install.sh"
              && spawns[0][spawns[0].length - 1] === "/tmp/cockpit-mcp-update-latest.sh", spawns[0]);
    // sh, not bash: the installer is POSIX and hosts without bash must update too (issue 21).
    check("it ran the cached installer with sh", spawns[1][0] === "sh"
          && spawns[1][1] === "/tmp/cockpit-mcp-update-latest.sh", spawns[1]);
    check("the install asks for root, try-style",
          spawnOpts[1] && spawnOpts[1].superuser === "try", spawnOpts[1]);
    check("the installer output is shown", /installer output/.test(get("install-log").textContent),
          get("install-log").textContent);
    // issue 50: after a successful install the page still runs the OLD code, so the button
    // becomes the big blue Reload (with the exclamation mark) instead of going back to green
    check("after installing the button is the big blue Reload",
          /Reload/.test(get("btn-check-ver").innerHTML)
              && /upd-reload/.test(get("btn-check-ver").className)
              && /upd-new/.test(get("btn-check-ver").className),
          get("btn-check-ver").innerHTML + " / " + get("btn-check-ver").className);
    check("the Reload button carries the exclamation mark",
          /upd-reload-bang/.test(get("btn-check-ver").innerHTML), get("btn-check-ver").innerHTML);
    check("the title says to reload to load the new version",
          /reload the page/i.test(get("btn-check-ver").title), get("btn-check-ver").title);
    console.log("=== clicking Reload reloads the page (issue 50)");
    reloadCalls = 0;
    get("btn-check-ver").fire("click");
    check("the click reloaded the page, not the update check", reloadCalls === 1, reloadCalls);
    sandbox.installDone = false;   // the other sections below start from a clean state

    console.log("=== up to date means the green button");
    spawns.length = 0;
    releaseBody = JSON.stringify({ tag_name: "v9", assets: [] });
    sandbox.checkUpdate();
    await new Promise(function (r) { setTimeout(r, 10); });
    // issue 25: the button itself carries the state, green with the version inside
    check("the button says up to date with the version",
          get("btn-check-ver").textContent === "up to date v9"
              && /upd-ok/.test(get("btn-check-ver").className),
          get("btn-check-ver").textContent + " / " + get("btn-check-ver").className);

    console.log("=== a network error is the button tooltip, not a page failure");
    spawns.length = 0;
    releaseFails = true;
    sandbox.checkUpdate();
    await new Promise(function (r) { setTimeout(r, 10); });
    check("the button title says the check failed", /Update check failed/.test(get("btn-check-ver").title),
          get("btn-check-ver").title);

    console.log("=== a check that never settles ends in a timeout, not a hang (issue 18)");
    sandbox.UPDATE_CHECK_TIMEOUT = 50;
    hangSpawn = true;
    spawns.length = 0;
    sandbox.checkUpdate();
    await new Promise(function (r) { setTimeout(r, 200); });
    // issue 25: timeouts land in the button title, the button text stays the green state
    check("the button title says it timed out", /timed out/.test(get("btn-check-ver").title),
          get("btn-check-ver").title);
    hangSpawn = false;

    console.log("=== without the cockpit runtime the page says so, it does not die silent (issue 18)");
    const sandbox2 = {
        console: { log: function () {}, warn: function () {}, error: function () {} },
        Promise: Promise, setTimeout: setTimeout, clearTimeout: clearTimeout,
        location: { hostname: "server", href: "https://server:9090/cockpit-mcp/" },
        document: { getElementById: get, querySelector: function () { return null; } },
        // deliberate: no `cockpit` here
    };
    sandbox2.window = sandbox2;
    vm.createContext(sandbox2);
    vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "version.js"), "utf8"), sandbox2);
    vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "app.js"), "utf8"), sandbox2);
    check("the banner says the runtime is missing",
          /Cockpit runtime not loaded/.test(get("banner").innerHTML), get("banner").innerHTML);
    check("the banner says how to open the page", /cockpit-mcp/.test(get("banner").innerHTML));
    check("the button title says it too",
          /not loaded/.test(get("btn-check-ver").title), get("btn-check-ver").title);

    console.log("\nSUMMARY: " + passed + " passed, 0 failed");
    process.exit(0);
}
main();
/*
 * One feature: the installer probe (issue 68). It must PROVE the file exists: `test -f` through
 * a spawn (which really rejects on a missing file), first existing candidate wins, and the
 * user-local candidate is probed once cockpit.user() answers. The old cockpit.file().read()
 * probe resolved on MISSING files with the Python bridge, so it proved nothing.
 *
 *   node tests/test_install_probe.js
 *
 * Same stubbed-DOM harness as test_plugin.js; the spawn promises are fired BY HAND here, which
 * is exactly what the old harness could not do (its spawn never settled).
 */
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

let passed = 0, failed = 0;
function check(name, cond, detail) {
    if (cond) { console.log("  PASS  " + name); passed++; }
    else {
        console.log("  FAIL  " + name + " " + (detail === undefined ? "" : JSON.stringify(detail)));
        console.log("\nSUMMARY: stopping at the first failure");
        process.exit(1);
    }
}

function el(id) {
    return {
        id: id, innerHTML: "", textContent: "", className: "", hidden: true, value: "",
        title: "", disabled: false, dataset: {}, attributes: {},
        scrollTop: 0, scrollHeight: 100, clientHeight: 50, listeners: {},
        addEventListener: function (t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
        fire: function (t, e) { (this.listeners[t] || []).forEach(function (f) { f(e || {}); }); },
        setAttribute: function (k, v) { this.attributes[k] = v; },
        getAttribute: function (k) { return this.attributes[k] === undefined ? null : this.attributes[k]; },
        closest: function () { return null; },
    };
}
const nodes = {};
function get(id) { return nodes[id] || (nodes[id] = el(id)); }

const probes = [];        // every spawn: {argv, resolve(data), reject(exc, data)}
const userCalls = [];     // every cockpit.user() promise, to be resolved by hand
const sent = [];
const listeners = {};

// A fake promise, because cockpit's spawn promise passes TWO arguments to the rejection
// handler - (exception, data), data being the output the process produced before failing -
// and a native Promise rejects with exactly one. Issue 69 is precisely about that second
// argument, so it has to be deliverable by the test.
function fakePromise() {
    var p = { okCbs: [], errCbs: [] };
    p.then = function (onOk, onErr) {
        if (onOk) p.okCbs.push(onOk);
        if (onErr) p.errCbs.push(onErr);
        return p;
    };
    p.catch = function (onErr) { p.errCbs.push(onErr); return p; };
    p.resolve = function (data) {
        p.okCbs.forEach(function (f) { f(data === undefined ? "" : data); });
    };
    p.reject = function (exc, data) {
        p.errCbs.forEach(function (f) { f(exc, data); });
    };
    return p;
}

const sandbox = {
    console: console,
    document: { getElementById: get, querySelector: function () { return null; } },
    cockpit: {
        channel: function () {
            return {
                valid: true,
                addEventListener: function (t, f) { (listeners[t] = listeners[t] || []).push(f); },
                send: function (data) { sent.push(JSON.parse(data)); },
            };
        },
        spawn: function (argv) {
            var p = fakePromise();
            probes.push({ argv: argv, resolve: p.resolve, reject: p.reject });
            return p;
        },
        user: function () {
            var d = {};
            var p = new Promise(function (res) { d.res = res; });
            userCalls.push(d);
            return p;
        },
    },
    setInterval: function () { return 1; },
    clearInterval: function () { },
    setTimeout: function () { return 1; },
    clearTimeout: function () { },
};
sandbox.window = sandbox;

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "version.js"), "utf8"), sandbox);
// the repo copy has an empty UPDATE_REPO; the release copy has the owner/repo. The curl hint
// in the "installer not found" message must appear exactly when the repo is known.
sandbox.UPDATE_REPO = "Rarder44/cockpit-mcp";
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "app.js"), "utf8"), sandbox);

function fire(type, data) { (listeners[type] || []).forEach(function (f) { f({}, data); }); }
function freshButton() { delete nodes["install-btn"]; }   // a rebuild gives a new node, no data-path
// The spawn/user promises settle by hand; their .then callbacks run on the microtask queue, so
// every check that follows a hand-fired settle needs a tick to let it run.
const tick = function () { return new Promise(function (r) { setImmediate(r); }); };

(async function () {

// main() already spawned the log tail and the update check (UPDATE_REPO is set here);
// the probe test cares only about what the daemon-down path spawns.
probes.length = 0;
userCalls.length = 0;

console.log("=== the daemon dies: the probe spawns `test -f` per candidate");
fire("close", { problem: "not-found" });
check("one probe per known candidate", probes.length === 2, probes.map(function (p) { return p.argv; }));
check("the probe is a spawn, not a file read",
      probes.every(function (p) { return p.argv[0] === "test" && p.argv[1] === "-f"; }),
      probes.map(function (p) { return p.argv; }));
check("the candidates are the documented package directories",
      probes[0].argv[2] === "/usr/share/cockpit/cockpit-mcp/install.sh"
      && probes[1].argv[2] === "/usr/local/share/cockpit/cockpit-mcp/install.sh",
      probes.map(function (p) { return p.argv[2]; }));

console.log("=== a missing file really rejects: no path, and the way out is named");
probes.forEach(function (p) { p.reject(); });
userCalls[0].res({ home: "/home/op" });
await tick();
check("the user-local candidate is probed once cockpit.user() answers",
      probes.length === 3
      && probes[2].argv[2] === "/home/op/.local/share/cockpit/cockpit-mcp/install.sh",
      probes.map(function (p) { return p.argv[2]; }));
probes[2].reject();
var btn = get("install-btn");
(btn.listeners.click || []).forEach(function (f) { f({}); });
check("with nothing found the banner says so", /installer not found/.test(get("banner").innerHTML),
      get("banner").innerHTML);
check("and hands over the release one-liner when the repo is known",
      /curl -fsSL https:\/\/github\.com\/Rarder44\/cockpit-mcp\/releases\/latest\/download\/install\.sh/.test(get("banner").innerHTML),
      get("banner").innerHTML);

console.log("=== first hit wins, even when a later candidate also exists");
freshButton(); probes.length = 0;
fire("close", { problem: "not-found" });
probes[0].resolve();            // /usr/share exists
probes[1].resolve();            // /usr/local/share exists too
await tick();
check("the FIRST existing candidate is the one clicked",
      get("install-btn").getAttribute("data-path") === "/usr/share/cockpit/cockpit-mcp/install.sh",
      get("install-btn").getAttribute("data-path"));

console.log("=== a late answer must not steal the pick");
freshButton(); probes.length = 0; userCalls.length = 0;
fire("close", { problem: "not-found" });
probes[0].reject();
userCalls[0].res({ home: "/home/op" });
await tick();
probes[1].resolve();            // /usr/local/share exists
probes[2].resolve();            // ...and so does the user-local one, later
await tick();
check("the first EXISTING one stays picked",
      get("install-btn").getAttribute("data-path") === "/usr/local/share/cockpit/cockpit-mcp/install.sh",
      get("install-btn").getAttribute("data-path"));

console.log("=== pressing the button runs the found path");
probes.length = 0;
get("install-btn").listeners.click.forEach(function (f) { f({}); });
check("the spawn is sh <the found installer>",
      probes.length === 1 && probes[0].argv[0] === "sh"
      && probes[0].argv[1] === "/usr/local/share/cockpit/cockpit-mcp/install.sh",
      probes.map(function (p) { return p.argv; }));

console.log("=== a failed install shows WHY and the whole transcript (issue 69)");
// The way plugin/install.sh actually fails: exit 1, empty stderr (err.message ""), every step
// reported on stdout. The old catch showed `err.message || err` and threw the transcript away.
probes[0].reject({ message: "", problem: null, exit_status: 1, exit_signal: null },
    "=== cockpit-mcp installer\n"
    + "--- containment dependencies\n"
    + "  [FAIL]  no package manager found (apk/dnf/apt-get); install bubblewrap manually\n"
    + "SUMMARY: 3 ok, 1 failed, 0 skipped\n");
var logBox = get("install-log");
check("the empty stderr is not the whole story: the exit status is shown",
      /exit status 1/.test(logBox.textContent), logBox.textContent);
check("the stdout transcript is shown, [FAIL] line and SUMMARY included",
      /no package manager found/.test(logBox.textContent)
      && /SUMMARY: 3 ok, 1 failed/.test(logBox.textContent), logBox.textContent);
check("the failure is logged as a failure", logBox.className.indexOf("install-log-bad") >= 0,
      logBox.className);

console.log("\nSUMMARY: " + passed + " passed, " + failed + " failed");
process.exit(failed ? 1 : 0);

})();
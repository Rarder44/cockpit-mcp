/*
 * One feature: the Cockpit page talks to the daemon the way it is supposed to.
 *
 *   node tests/test_plugin.js
 *
 * There is no Cockpit here, so `cockpit` and `document` are stubbed. That is enough to check the
 * part that can actually go wrong: the socket it dials, the messages it sends, and whether it
 * polls (it must not).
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

// ===== a DOM small enough to read =====
function el(id) {
    return {
        id: id, innerHTML: "", textContent: "", className: "", hidden: true, value: "",
        dataset: {}, scrollTop: 0, scrollHeight: 100, clientHeight: 50,
        listeners: {},
        addEventListener: function (t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
        fire: function (t, e) { (this.listeners[t] || []).forEach(function (f) { f(e || {}); }); },
        closest: function () { return null; },
    };
}
const nodes = {};
function get(id) { return nodes[id] || (nodes[id] = el(id)); }

const sent = [];          // everything the page sent to the daemon
const spawned = [];       // every argv the page would spawn
const listeners = {};     // the channel's listeners

const sandbox = {
    console: console,
    document: {
        getElementById: get,
        querySelector: function () { return { value: "reason from the box" }; },
    },
    cockpit: {
        channel: function (opts) {
            sent.push({ opened: opts });
            return {
                valid: true,
                addEventListener: function (t, f) { (listeners[t] = listeners[t] || []).push(f); },
                send: function (data) { sent.push(JSON.parse(data)); },
            };
        },
        // A promise-like that never fires its handlers: enough for the page's .then chains.
        spawn: function (argv) {
            spawned.push(argv);
            var p = { then: function () { return p; }, catch: function () { return p; } };
            return p;
        },
    },
};
sandbox.window = sandbox;

vm.createContext(sandbox);

// app.js reads VERSION/UPDATE_REPO from version.js; the repo copy is the dev one.
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "version.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "app.js"), "utf8"), sandbox);

function fire(type, data) { (listeners[type] || []).forEach(function (f) { f({}, data); }); }
function clearSent() { sent.length = 0; }

console.log("=== the page dials the daemon's socket");
check("it opened a channel", sent.length === 1, sent);
check("as a stream channel", sent[0].opened.payload === "stream", sent[0].opened);
check("to the daemon's unix socket", sent[0].opened.unix === "/run/cockpit-mcp/daemon.sock",
      sent[0].opened);

console.log("=== it shows the daemon's log without ssh (issue 20)");
check("the log tail was read at startup", spawned.some(function (a) {
    return a[0] === "tail" && a[a.length - 1] === "/var/log/cockpit-mcp.log"; }), spawned);
spawned.length = 0;
get("log-refresh").listeners.click[0]({});
check("the refresh button re-reads the log", spawned.length === 1
      && spawned[0][0] === "tail", spawned);

console.log("=== on connect it asks for status and history, once");
fire("ready");
check("status was requested", sent.some(function (m) { return m.cmd === "status"; }), sent);
check("history was requested", sent.some(function (m) { return m.cmd === "recent"; }), sent);
clearSent();

console.log("=== status becomes the banner, and admin+auto is loud about it");
fire("message", JSON.stringify({ tier: "admin", mode: "auto", tools: ["run_command"] }));
check("the banner is the danger style", get("banner").className.indexOf("banner-danger") >= 0,
      get("banner").className);
check("the banner says nothing will stop it",
      /admin \+ auto/.test(get("banner").textContent), get("banner").textContent);

fire("message", JSON.stringify({ tier: "read_only", mode: "approval" }));
check("a safe combination is not alarming", get("banner").className.indexOf("banner-ok") >= 0);
check("it says the operator approves", /approve each command/.test(get("banner").textContent),
      get("banner").textContent);

console.log("=== pending approvals render with a reason box");
fire("message", JSON.stringify({ event: "pending", id: 7, argv: ["systemctl", "restart", "nginx"],
                                 tier: "admin" }));
check("the approval section is shown", get("approvals").hidden === false);
check("the command is on screen", get("approval-list").innerHTML.indexOf("systemctl restart nginx") >= 0,
      get("approval-list").innerHTML);
check("the tier is on the row, to the left", /chip-tier">admin/.test(get("approval-list").innerHTML),
      get("approval-list").innerHTML);
// the reason box lives in the expanded card now (issue 23)
let apprExp = { getAttribute: function (k) { return k === "data-act" ? "expand" : "7"; } };
get("approval-list").listeners.click[0]({ target: { closest: function () { return apprExp; } } });
check("expanding shows the reason box", /textarea/.test(get("approval-list").innerHTML),
      get("approval-list").innerHTML);

console.log("=== the commands table: expand fetches, delete removes (issue 23)");
fire("message", JSON.stringify({ calls: [{ id: 3, argv: ["ls", "/var"], tier: "read_only",
    mode: "approval", approval: "approved", exit_code: 0, output_bytes: 11 }] }));
let tblExp = { getAttribute: function (k) { return k === "data-act" ? "expand" : "3"; } };
get("calls").listeners.click[0]({ target: { closest: function () { return tblExp; } } });
check("expanding a row fetches its output once", sent.some(function (m) {
    return m.cmd === "get" && m.id === 3; }), sent);
fire("message", JSON.stringify({ call: { id: 3, argv: ["ls", "/var"], output: "bin\netc" } }));
check("the expanded card shows the output", /bin/.test(get("calls").innerHTML),
      get("calls").innerHTML);
let tblDel = { getAttribute: function (k) { return k === "data-act" ? "delete" : "3"; } };
get("calls").listeners.click[0]({ target: { closest: function () { return tblDel; } } });
check("the delete button sends delete", sent.some(function (m) {
    return m.cmd === "delete" && m.id === 3; }), sent);

console.log("=== approve and reject send what the daemon expects");
let approveBtn = { getAttribute: function (k) { return k === "data-act" ? "approve" : "7"; } };
get("approval-list").listeners.click[0]({ target: { closest: function () { return approveBtn; } } });
check("approve was sent with the id", sent.some(function (m) {
    return m.cmd === "approve" && m.id === 7; }), sent);

let rejectBtn = { getAttribute: function (k) { return k === "data-act" ? "reject" : "7"; } };
get("approval-list").listeners.click[0]({ target: { closest: function () { return rejectBtn; } } });
check("reject was sent with the id and the typed reason", sent.some(function (m) {
    return m.cmd === "reject" && m.id === 7 && m.reason === "reason from the box"; }), sent);

console.log("=== resolved events clean up and refresh");
clearSent();
fire("message", JSON.stringify({ event: "resolved", id: 7, decision: "rejected", reason: "no" }));
check("the approval section hides again", get("approvals").hidden === true);
check("the page re-read the history", sent.some(function (m) { return m.cmd === "recent"; }), sent);

console.log("=== it does not poll");
// After connecting and the events above, the only traffic must be the requests the user or an
// event caused. Wait a moment and assert nothing appeared on its own.
clearSent();
setTimeout(function () {
    check("no background traffic", sent.length === 0, sent);

    console.log("=== registered clients, and a token shown exactly once");
// get() caches elements, so the form needs stubbing before main() ran; emulate the form submit
sent.length = 0;
nodes["conn-name"] = { value: "laptop" };
nodes["conn-tier"] = { value: "admin" };
nodes["conn-mode"] = { value: "auto" };
var form = get("conn-form");
form.listeners.submit = form.listeners.submit || [];
form.listeners.submit.forEach(function (f) { f({ preventDefault: function () {} }); });
check("registering sends the form values", sent.some(function (m) {
    return m.cmd === "add_connection" && m.name === "laptop" && m.tier === "admin"
        && m.mode === "auto"; }), sent);

fire("message", JSON.stringify({ ok: true, name: "laptop", tier: "admin", mode: "auto",
                                 token: "abc123", note: "shown once" }));
check("the token is displayed", get("conn-token").innerHTML.indexOf("abc123") >= 0,
      get("conn-token").innerHTML);
check("it says it cannot be shown again",
      /shown once/.test(get("conn-token").innerHTML), get("conn-token").innerHTML);

fire("message", JSON.stringify({ ok: true, connections: [
    { id: 1, name: "laptop", tier: "admin", mode: "auto", enabled: 1 },
    { id: 2, name: "auditor", tier: "read_only", mode: "approval", enabled: 1 }] }));
check("both clients are listed", get("conn-list").innerHTML.indexOf("auditor") >= 0);
check("no token is rendered in the list", get("conn-list").innerHTML.indexOf("abc123") < 0);

console.log("=== a dead daemon is reported, and offers to fix it");
    fire("close", { problem: "not-found" });
    check("the banner says why", /unreachable/.test(get("banner").innerHTML),
          get("banner").innerHTML);
    // cockpit's raw "not-found" must not reach the operator as-is (issue 21)
    check("not-found becomes a sentence about the socket",
          /socket file does not exist/.test(get("banner").innerHTML), get("banner").innerHTML);
    check("an install button appears", /install-btn/.test(get("banner").innerHTML),
          get("banner").innerHTML);
    check("the connection light goes red", get("conn").className.indexOf("dot-down") >= 0);

    console.log("=== installing is offered, never done silently");
    var btn = get("install-btn");
    check("the button has a click handler", (btn.listeners.click || []).length === 1, btn.listeners);
    // pressing it with no known path must say so instead of running anything
    sent.length = 0;
    btn.getAttribute = function () { return null; };
    (btn.listeners.click || []).forEach(function (f) { f({}); });
    check("with no installer path nothing is spawned",
          /installer not found/.test(get("banner").innerHTML), get("banner").innerHTML);

    console.log("\nSUMMARY: " + passed + " passed, " + failed + " failed");
    process.exit(0);
}, 400);

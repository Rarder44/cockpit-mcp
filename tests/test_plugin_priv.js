/*
 * One feature: the privilege-request banner (issue 67) - hidden while nothing waits, shown with
 * the permission spelled out while something does, decisions sent as priv_decide, and NEVER
 * mixed with the task-approval zone.
 *
 *   node tests/test_plugin_priv.js
 *
 * Same stubbed-DOM harness as test_plugin.js: no Cockpit, no daemon.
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

// ===== a DOM small enough to read (the same stubs test_plugin.js uses) =====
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

const sent = [];
const listeners = {};

const sandbox = {
    console: console,
    document: {
        getElementById: get,
        querySelector: function () { return null; },
    },
    cockpit: {
        channel: function () {
            return {
                valid: true,
                addEventListener: function (t, f) { (listeners[t] = listeners[t] || []).push(f); },
                send: function (data) { sent.push(JSON.parse(data)); },
            };
        },
        spawn: function () {
            var p = { then: function () { return p; }, catch: function () { return p; } };
            return p;
        },
    },
    setInterval: function () { return 1; },
    clearInterval: function () { },
};
sandbox.window = sandbox;

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "version.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "..", "plugin", "app.js"), "utf8"), sandbox);

function fire(type, data) { (listeners[type] || []).forEach(function (f) { f({}, data); }); }
function clearSent() { sent.length = 0; }

console.log("=== on connect the page fetches the privilege requests too");
fire("ready");
check("priv_requests was requested", sent.some(function (m) { return m.cmd === "priv_requests"; }),
      sent);
check("the banner is hidden while no request waits", get("priv-banner").hidden === true);
clearSent();

console.log("=== the connect-time answer fills the banner");
fire("message", JSON.stringify({ ok: true, kind: "priv_requests", requests: [
    { id: 1, connection: "system", conn_id: null, tier: "read_only", kind: "writable_path",
      target: "/srv/data", reason: "need to write the app log", status: "pending",
      scope: "system" }] }));
check("the banner shows while a request waits", get("priv-banner").hidden === false);
var html = get("priv-list").innerHTML;
check("the row spells out the permission", html.indexOf("write access to /srv/data") >= 0, html);
check("the model's reason is quoted", html.indexOf("need to write the app log") >= 0, html);
check("the scope says the grant is system-wide", html.indexOf("system-wide") >= 0, html);
check("with the kind chip", html.indexOf("writable_path") >= 0, html);
check("with Approve and Decline words",
      /data-act="priv-approve"/.test(html) && /data-act="priv-decline"/.test(html), html);

console.log("=== a pushed request arrives without a reload");
fire("message", JSON.stringify({ event: "priv_pending", id: 2, connection: "client-a",
    conn_id: 3, tier: "read_only", kind: "create_containers", target: null,
    reason: "compose needs it", scope: "connection" }));
html = get("priv-list").innerHTML;
check("the pushed request joins the banner", html.indexOf("create containers and pull images") >= 0,
      html);
check("its scope says the connection only", html.indexOf("client-a") >= 0 &&
      html.indexOf("this connection only") >= 0, html);
check("the task-approval zone was NOT touched", get("approvals").hidden === true &&
      get("approval-list").innerHTML === "", { approvals: get("approvals").hidden,
      list: get("approval-list").innerHTML });

console.log("=== the decisions go out as priv_decide, never as approve/reject");
clearSent();
get("priv-list").listeners.click[0]({ target: { closest: function () {
    return { getAttribute: function (k) { return k === "data-act" ? "priv-approve" : "1"; } }; } } });
check("approve sends priv_decide approved", sent.some(function (m) {
    return m.cmd === "priv_decide" && m.decision === "approved" && m.id === 1; }), sent);
clearSent();
get("priv-list").listeners.click[0]({ target: { closest: function () {
    return { getAttribute: function (k) { return k === "data-act" ? "priv-decline" : "2"; } }; } } });
check("decline sends priv_decide declined", sent.some(function (m) {
    return m.cmd === "priv_decide" && m.decision === "declined" && m.id === 2; }), sent);
check("and never the command-approval commands",
      !sent.some(function (m) { return m.cmd === "approve" || m.cmd === "reject"; }), sent);

console.log("=== the banner hides when the last request leaves");
fire("message", JSON.stringify({ event: "priv_resolved", id: 1, decision: "approved" }));
check("one resolved: the other row stays", get("priv-banner").hidden === false &&
      get("priv-list").innerHTML.indexOf("create containers") >= 0, get("priv-list").innerHTML);
fire("message", JSON.stringify({ event: "priv_resolved", id: 2, decision: "declined" }));
check("the last one gone: the whole zone hides", get("priv-banner").hidden === true);

console.log("=== an approved grant refreshes the gear without closing it (issue 75)");
get("paths-win").hidden = false;          // the operator has the gear window open
clearSent();
fire("message", JSON.stringify({ event: "priv_resolved", id: 1, decision: "approved",
                                 note: "added /srv/data to the writable paths" }));
check("the settings refetch went out", sent.some(function (m) { return m.cmd === "settings"; }), sent);
check("the gear window stays open for the refresh", get("paths-win").hidden === false);
// the reply fills the gear list, window still open
fire("message", JSON.stringify({ ok: true, kind: "settings", tier: "read_only", mode: "auto",
    expose_container_sockets: false, writable_paths: ["/srv/data"] }));
check("the granted path is in the gear list", get("paths-text").value === "/srv/data",
      get("paths-text").value);
check("and the window is still open", get("paths-win").hidden === false);
// a declined grant refreshes nothing
clearSent();
fire("message", JSON.stringify({ event: "priv_resolved", id: 2, decision: "declined",
                                 note: "declined by the operator" }));
check("a decline sends no refresh", !sent.some(function (m) { return m.cmd === "settings"; }), sent);
// the operator's own Save still closes the window (the old behaviour)
fire("message", JSON.stringify({ ok: true, kind: "settings", tier: "read_only", mode: "auto",
    expose_container_sockets: false, writable_paths: [] }));
check("a settings reply outside a refresh still closes the window", get("paths-win").hidden === true);

console.log("=== the banner clears the fixed settings panel (issue 74)");
// CSS layout cannot be exercised by the DOM stubs; guard the rule that keeps the
// right-aligned Approve/Decline buttons out from under .side-menu (z-index 20).
const css = fs.readFileSync(path.join(__dirname, "..", "plugin", "style.css"), "utf8");
const bannerRule = css.match(/\.priv-banner \{[^}]*\}/);
check(".priv-banner reserves the side-menu border area like main does",
      bannerRule && /margin: \.8rem 19\.75rem 0 1rem/.test(bannerRule[0]),
      bannerRule && bannerRule[0]);
check("and narrows below 64rem, where the panel is static",
      /@media \(max-width: 64rem\) \{ \.priv-banner \{ margin-right: 1rem; \} \}/.test(css));

console.log("\nSUMMARY: " + passed + " passed, " + failed + " failed");
process.exit(failed ? 1 : 0);
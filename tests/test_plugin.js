/*
 * One feature: the Cockpit page talks to the daemon the way it is supposed to.
 *
 *   node tests/test_plugin.js
 *
 * There is no Cockpit here, so `cockpit` and `document` are stubbed. That is enough to check the
 * part that can actually go wrong: the socket it dials, the messages it sends, and the shape of
 * its traffic - including the list poll (3s, only while the Docker section is open, re-render
 * only on change), which the fake timers below make observable without waiting.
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
const intervals = [];     // every setInterval the page armed (fake timers, issue: the 3s poll)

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
    // fake timers: the list poll must be observable by hand, not by waiting real seconds
    setInterval: function (f, ms) { intervals.push({ f: f, ms: ms }); return intervals.length; },
    clearInterval: function (id) { if (id && id <= intervals.length) intervals[id - 1] = null; },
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

console.log("=== on connect it asks for settings, token and history, once");
fire("ready");
check("settings were requested", sent.some(function (m) { return m.cmd === "settings"; }), sent);
check("the token was requested", sent.some(function (m) { return m.cmd === "token"; }), sent);
check("history was requested", sent.some(function (m) { return m.cmd === "recent"; }), sent);
// issue 36: without "watch" the daemon drops every pushed event; without the pending fetch a
// parked call is invisible until a manual reload.
check("the event subscription was requested", sent.some(function (m) { return m.cmd === "watch"; }),
      sent);
check("the parked queue was requested", sent.some(function (m) { return m.cmd === "pending"; }),
      sent);
// the MCP clients card is gone (operator: no client names): the page must not ask for the
// connection list again, and must not re-render any of it
check("the page does not ask for the connection list",
      !sent.some(function (m) { return m.cmd === "connections"; }), sent);
check("the banner stays hidden while connected", get("banner").hidden === true);
clearSent();

console.log("=== settings and token fill the system bar and the top box (issue 24)");
fire("message", JSON.stringify({ ok: true, kind: "settings", tier: "admin", mode: "approval" }));
check("the tier dropdown shows the system tier", get("set-tier").value === "admin",
      get("set-tier").value);
check("the mode dropdown shows the system mode", get("set-mode").value === "approval",
      get("set-mode").value);
// issue 27: the Docker/Podman switch. No expose field = off, danger line hidden.
check("the docker switch is off by default", get("set-docker").checked === false);
check("the danger line is hidden while off", get("docker-warn").hidden === true);
fire("message", JSON.stringify({ ok: true, kind: "settings", tier: "admin", mode: "approval",
                                 expose_container_sockets: true }));
check("the docker switch follows the daemon", get("set-docker").checked === true);
check("the danger line shows when on", get("docker-warn").hidden === false);
var msgA = { ok: true, kind: "token" }; msgA["token"] = "tok-abc";
fire("message", JSON.stringify(msgA));
check("the token box shows the token", get("token-input").value === "tok-abc", get("token-input").value);

console.log("=== the token box can copy and regenerate; the dropdowns save at once");
get("token-regen").listeners.click[0]({});
check("regenerate asks for a new token", sent.some(function (m) { return m.cmd === "regenerate_token"; }),
      sent);
var msgB = { ok: true, kind: "token" }; msgB["token"] = "tok-xyz";
fire("message", JSON.stringify(msgB));
check("the new token replaces the old one", get("token-input").value === "tok-xyz",
      get("token-input").value);
get("set-tier").value = "read_only";
get("set-mode").value = "auto";
sent.length = 0;
get("set-tier").fire("change");
check("changing the tier sends the pair", sent.some(function (m) {
    return m.cmd === "set_settings" && m.tier === "read_only" && m.mode === "auto"; }), sent);
// issue 27: the docker switch sends its state and toggles the danger line immediately
get("set-docker").checked = false;
sent.length = 0;
get("set-docker").fire("change");
check("toggling docker off hides the danger line", get("docker-warn").hidden === true);
check("and sends set_settings with the switch off", sent.some(function (m) {
    return m.cmd === "set_settings" && m.expose_container_sockets === false; }), sent);

console.log("=== the gear and the writable-paths window (issue 60)");
fire("message", JSON.stringify({ ok: true, kind: "settings", tier: "read_only", mode: "auto",
                                 writable_paths: ["/srv/data", "/home/me"] }));
check("the gear shows at the read-only tier", get("set-paths").hidden === false);
get("set-paths").fire("click");
check("the gear opens the window", get("paths-win").hidden === false);
check("the textarea holds the saved paths", get("paths-text").value === "/srv/data\n/home/me",
      get("paths-text").value);
get("paths-text").value = "/srv/data\n\n  /new/one  \n";
sent.length = 0;
get("paths-save").fire("click");
check("Save sends only writable_paths, one per line trimmed", sent.some(function (m) {
    return m.cmd === "set_settings" && m.writable_paths &&
           JSON.stringify(m.writable_paths) === '["/srv/data","/new/one"]' &&
           m.tier === undefined && m.mode === undefined; }), sent);
fire("message", JSON.stringify({ ok: true, kind: "settings", tier: "read_only", mode: "auto",
                                 writable_paths: ["/srv/data", "/new/one"] }));
check("the save reply closes the window", get("paths-win").hidden === true);
get("set-paths").fire("click");
check("and refills the textarea next time", get("paths-text").value === "/srv/data\n/new/one",
      get("paths-text").value);
get("paths-win").fire("click", { target: get("paths-win") });
check("a click on the dimmed area closes it", get("paths-win").hidden === true);
get("set-paths").fire("click");
get("paths-win").fire("click", { target: get("paths-card") });
check("a click on the card does not", get("paths-win").hidden === false);
sent.length = 0;
get("paths-cancel").fire("click");
check("Cancel closes without saving", get("paths-win").hidden === true &&
      !sent.some(function (m) { return m.cmd === "set_settings" && m.writable_paths; }), sent);
get("set-tier").value = "admin";
get("set-tier").fire("change");
check("the gear hides at the admin tier", get("set-paths").hidden === true);
get("set-tier").value = "user";
get("set-tier").fire("change");
check("and shows again at the user tier", get("set-paths").hidden === false);
get("set-tier").value = "read_only";
get("set-tier").fire("change");

console.log("=== the connect-time pending answer fills the approvals, buttons included (issue 36)");
fire("message", JSON.stringify({ ok: true, kind: "pending",
    calls: [{ id: 5, argv: ["uptime"], tier: "read_only", mode: "approval" }] }));
check("the approval section is shown", get("approvals").hidden === false);
check("the parked command is on screen", get("approval-list").innerHTML.indexOf("uptime") >= 0,
      get("approval-list").innerHTML);
check("with an approve button", /data-act="approve"/.test(get("approval-list").innerHTML));
check("and it did NOT go into the history table", get("calls").innerHTML.indexOf("uptime") < 0,
      get("calls").innerHTML);
// clean the queue again so the later approve-all counts are unaffected
fire("message", JSON.stringify({ event: "resolved", id: 5, decision: "approved" }));
clearSent();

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

console.log("=== the rows carry a small date and time (issue 52 UI)");
fire("message", JSON.stringify({ calls: [{ id: 99, argv: ["date"], tier: "read_only",
    created_at: 1765000000.0 }] }));
var rowHtml = get("calls").innerHTML;
check("the row has the two small columns", /col-date/.test(rowHtml) && /col-time/.test(rowHtml),
      rowHtml);
var wd = new Date(1765000000 * 1000);
function wz(n) { return (n < 10 ? "0" : "") + n; }
check("the date is day-month and the time is hour:min:sec",
      rowHtml.indexOf(wz(wd.getDate()) + "-" + wz(wd.getMonth() + 1)) >= 0
      && rowHtml.indexOf(wz(wd.getHours()) + ":" + wz(wd.getMinutes()) + ":" + wz(wd.getSeconds())) >= 0,
      rowHtml);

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

console.log("=== approve-all / deny-all decide the whole queue (issue 26)");
clearSent();
fire("message", JSON.stringify({ event: "pending", id: 8, argv: ["rm", "-rf", "/x"], tier: "admin" }));
fire("message", JSON.stringify({ event: "pending", id: 9, argv: ["reboot"], tier: "admin" }));
get("appr-all-ok").fire("click");
check("approve-all sent approve for every parked id", [7, 8, 9].every(function (id) {
    return sent.some(function (m) { return m.cmd === "approve" && m.id === id; }); }), sent);
clearSent();
get("appr-all-no").fire("click");
check("deny-all sent reject for every parked id", [7, 8, 9].every(function (id) {
    return sent.some(function (m) { return m.cmd === "reject" && m.id === id; }); }), sent);

console.log("=== the Delete all button wipes the recorded history (issue 42)");
clearSent();
fire("message", JSON.stringify({ calls: [{ id: 41, argv: ["a"], tier: "read_only" },
                                          { id: 42, argv: ["b"], tier: "read_only" }] }));
get("calls-clear").fire("click");
check("one delete was sent per recorded call",
      sent.some(function (m) { return m.cmd === "delete" && m.id === 41; })
      && sent.some(function (m) { return m.cmd === "delete" && m.id === 42; }), sent);
check("the table is empty right away", /No commands recorded/.test(get("calls").innerHTML),
      get("calls").innerHTML);

console.log("=== a row expanded while pending gets its output once it lands in the history (issue 38)");
clearSent();
fire("message", JSON.stringify({ event: "pending", id: 21, argv: ["whoami"], tier: "read_only" }));
var p21 = { getAttribute: function (k) { return k === "data-act" ? "expand" : "21"; } };
get("approval-list").listeners.click[0]({ target: { closest: function () { return p21; } } });
check("expanding a PENDING row sends no get (it is not in the history yet)",
      !sent.some(function (m) { return m.cmd === "get"; }), sent);
fire("message", JSON.stringify({ event: "resolved", id: 21, decision: "approved" }));
fire("message", JSON.stringify({ calls: [{ id: 21, argv: ["whoami"], tier: "read_only",
    mode: "approval", approval: "approved", exit_code: 0, output_bytes: 5 }] }));
check("the history render asks for the output of the still-expanded row", sent.some(function (m) {
    return m.cmd === "get" && m.id === 21; }), sent);
fire("message", JSON.stringify({ call: { id: 21, argv: ["whoami"], output: "operator" } }));
check("the output shows without another click", /operator/.test(get("calls").innerHTML),
      get("calls").innerHTML);
fire("message", JSON.stringify({ event: "resolved", id: 21, decision: "approved" }));

console.log("=== a finished command updates the Result chip without a reload (issue 39)");
clearSent();
fire("message", JSON.stringify({ event: "pending", id: 31, argv: ["id"], tier: "read_only" }));
fire("message", JSON.stringify({ event: "resolved", id: 31, decision: "approved" }));
// the decision alone must NOT refresh the row as if it were final: the command runs after that
fire("message", JSON.stringify({ calls: [{ id: 31, argv: ["id"], tier: "read_only",
    mode: "approval", approval: "approved", exit_code: null, output_bytes: 0 }] }));
check("right after the decision the row still says no result",
      /no result/.test(get("calls").innerHTML), get("calls").innerHTML);
fire("message", JSON.stringify({ event: "done", id: 31 }));
check("the done event re-reads the history", sent.some(function (m) { return m.cmd === "recent"; }),
      sent);
fire("message", JSON.stringify({ calls: [{ id: 31, argv: ["id"], tier: "read_only",
    mode: "approval", approval: "approved", exit_code: 0, output_bytes: 12 }] }));
check("the chip now shows the exit code", /exit 0/.test(get("calls").innerHTML),
      get("calls").innerHTML);

console.log("=== resolved events clean up and refresh");
clearSent();
// 8 and 9 are still parked from the approve-all/deny-all section above: all three resolve now.
fire("message", JSON.stringify({ event: "resolved", id: 7, decision: "rejected", reason: "no" }));
fire("message", JSON.stringify({ event: "resolved", id: 8, decision: "approved" }));
fire("message", JSON.stringify({ event: "resolved", id: 9, decision: "rejected", reason: "no" }));
check("the approval section hides again", get("approvals").hidden === true);
check("the page re-read the history", sent.some(function (m) { return m.cmd === "recent"; }), sent);

console.log("=== no traffic on its own (the list poll waits 3s and needs the section open)");
// After connecting and the events above, the only traffic must be the requests the user or an
// event caused. This 400ms window is shorter than the 3s poll, so even with the Docker section
// open nothing may appear on its own; the poll itself is tested in its own section below.
clearSent();
setTimeout(function () {
    check("no background traffic", sent.length === 0, sent);

    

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

    console.log("=== the Docker policy section (issue 52 UI)");
    // an empty lookup must show the daemon's reason, not just "nothing found"
    fire("message", JSON.stringify({ ok: true, kind: "container_list", containers: {
        docker: [], podman: [], errors: { docker: "no socket at /run/docker.sock" } } }));
    check("an empty lookup shows the daemon's reason",
          /no socket at/.test(get("pol-list").innerHTML), get("pol-list").innerHTML);
    fire("message", JSON.stringify({ ok: true, kind: "container_list", containers: {
        docker: [ { id: "idweb", names: ["web"], project: "stack" },
                  { id: "iddb", names: ["db"], project: "" },
                  { id: "idlong", names: ["a-very-long-compose-service-name-01"], project: "" } ],
        podman: [] } }));
    fire("message", JSON.stringify({ ok: true, kind: "container_policy",
                                     policy: { create: true, decisions: { iddb: "rw" } } }));
    check("the containers render, grouped by project",
          /stack/.test(get("pol-list").innerHTML) && /web/.test(get("pol-list").innerHTML)
          && /db/.test(get("pol-list").innerHTML), get("pol-list").innerHTML);
    check("every name renders plain first; the marquee is a measured pass",
          /<span class="pol-name" title="web">/.test(get("pol-list").innerHTML),
          get("pol-list").innerHTML);

    // the marquee is decided on real pixels after rendering (the stub has no layout, so the
    // function is fed fake elements: one overflowing, one that fits)
    var fakeLong = { scrollWidth: 400, clientWidth: 100,
                     textContent: "a-very-long-compose-service-name-01", classes: [],
                     classList: { add: function (c) { fakeLong.classes.push(c); },
                                  remove: function () {} },
                     innerHTML: "", title: "" };
    var fakeShort = { scrollWidth: 30, clientWidth: 100, textContent: "web", classes: [],
                      classList: { add: function () {}, remove: function () {} },
                      innerHTML: "", title: "" };
    get("pol-list").querySelectorAll = function (sel) {
        return sel === ".pol-name" ? [fakeLong, fakeShort] : [];
    };
    sandbox.polMarquee();
    check("an overflowing name becomes a marquee with two copies",
          fakeLong.classes.indexOf("scroll") >= 0
          && (fakeLong.innerHTML.match(/a-very-long-compose-service-name-01/g) || []).length === 2,
          fakeLong.innerHTML);
    check("a name that fits is left alone",
          fakeShort.innerHTML === "" && fakeShort.classes.length === 0);
    check("the create checkbox reflects the policy", get("pol-create").checked === true);
    check("the saved decision shows as selected",
          /value="rw" selected/.test(get("pol-list").innerHTML), get("pol-list").innerHTML);
    var webSel = (get("pol-list").innerHTML.match(/data-cid="idweb"[\s\S]*?<\/select>/) || [""])[0];
    check("a container with NO decision shows read-write selected (issue 54 default)",
          /value="rw" selected/.test(webSel) && !/value="read" selected/.test(webSel)
          && !/value="hidden" selected/.test(webSel), webSel);

    // apply to all: every listed container gets the chosen value, in one save
    clearSent();
    get("pol-all").value = "hidden";
    (get("pol-all").listeners.change || []).forEach(function (f) { f({}); });
    var polSave = sent.filter(function (m) { return m.cmd === "set_container_policy"; }).pop();
    check("apply-to-all saves hidden for every container",
          polSave && polSave.policy.decisions.idweb === "hidden"
          && polSave.policy.decisions.iddb === "hidden" && polSave.policy.create === true, polSave);

    // a single dropdown change saves just that decision
    clearSent();
    var fakeSel = { classList: { contains: function (c) { return c === "pol-sel"; } },
                    getAttribute: function () { return "idweb"; }, value: "read" };
    get("pol-list").fire("change", { target: fakeSel });
    polSave = sent.filter(function (m) { return m.cmd === "set_container_policy"; }).pop();
    check("a dropdown change saves that one decision",
          polSave && polSave.policy.decisions.idweb === "read", polSave);

    console.log("=== the 3s list poll: armed while the section is open, gated on change");
    // the switch was toggled off earlier in this test (issue 27's section), so arm it again
    get("set-docker").checked = true;
    (get("set-docker").listeners.change || []).forEach(function (f) { f({}); });
    var iv = intervals[intervals.length - 1];
    check("toggling the section on arms a 3s interval", iv && iv.ms === 3000, intervals);
    clearSent();
    iv.f();                                // fire one tick by hand - no waiting
    check("a tick asks for the live list",
          sent.some(function (m) { return m.cmd === "container_list"; }), sent);
    var renders = 0;
    var origRender = sandbox.renderPol;
    sandbox.renderPol = function () { renders++; origRender(); };
    fire("message", JSON.stringify({ ok: true, kind: "container_list", containers: {
        docker: [ { id: "idweb", names: ["web"], project: "stack" },
                  { id: "iddb", names: ["db"], project: "" },
                  { id: "idlong", names: ["a-very-long-compose-service-name-01"], project: "" } ],
        podman: [] } }));
    check("an unchanged list does not re-render (the marquees would restart)",
          renders === 0, renders);
    fire("message", JSON.stringify({ ok: true, kind: "container_list", containers: {
        docker: [ { id: "idweb", names: ["web"], project: "stack" },
                  { id: "iddb", names: ["db"], project: "" },
                  { id: "idnew", names: ["brand-new"], project: "" } ],
        podman: [] } }));
    check("a changed list re-renders and shows the new container",
          renders === 1 && /brand-new/.test(get("pol-list").innerHTML), renders);
    sandbox.renderPol = origRender;
    get("set-docker").checked = false;
    (get("set-docker").listeners.change || []).forEach(function (f) { f({}); });
    check("the poll stops when the switch goes off",
          sandbox.polTimer === null && intervals[intervals.length - 1] === null,
          (sandbox.polTimer, intervals[intervals.length - 1]));

    console.log("=== the read-write (admin) tier hides the whole Docker block (issue 59)");
    var fireTier = function () {
        (get("set-tier").listeners.change || []).forEach(function (f) { f({}); });
    };
    // docker ON at a sandboxed tier: the block is visible and the poll runs
    get("set-docker").checked = true;
    get("set-tier").value = "read_only";
    fireTier();
    check("read_only + docker on: the Docker block is visible",
          get("docker-set").hidden === false && get("docker-section").hidden === false);
    check("read_only + docker on: the poll is armed", sandbox.polTimer !== null);
    // switch to read-write (admin): the whole block hides, even with docker checked
    get("set-tier").value = "admin";
    fireTier();
    check("read-write tier: the Docker block (checkbox + danger line) is hidden",
          get("docker-set").hidden === true);
    check("read-write tier: the policy section is hidden too",
          get("docker-section").hidden === true);
    check("read-write tier: the checkbox state is kept (still checked)",
          get("set-docker").checked === true);
    check("read-write tier: the poll is stopped while the block is hidden",
          sandbox.polTimer === null);
    // switch back to a sandboxed tier: the block reappears with its state, poll re-arms
    get("set-tier").value = "read_only";
    fireTier();
    check("back to read_only: the Docker block is visible again",
          get("docker-set").hidden === false && get("docker-section").hidden === false);
    check("back to read_only: the danger line shows (docker still on)",
          get("docker-warn").hidden === false);
    check("back to read_only: the poll re-arms", sandbox.polTimer !== null);
    // leave docker off, as the rest of the suite expects
    get("set-docker").checked = false;
    (get("set-docker").listeners.change || []).forEach(function (f) { f({}); });

    console.log("=== the refresh button (issue 54): re-fetch, purely display");
    clearSent();
    (get("pol-refresh").listeners.click || []).forEach(function (f) { f({}); });
    check("refresh asks for the policy and the live list",
          sent.some(function (m) { return m.cmd === "container_policy"; })
          && sent.some(function (m) { return m.cmd === "container_list"; }), sent);

    console.log("\nSUMMARY: " + passed + " passed, " + failed + " failed");
    process.exit(0);
}, 400);

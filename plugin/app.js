/*
 * The Cockpit page for cockpit-mcp.
 *
 * One connection to the daemon over a cockpit `stream` channel to its unix socket - the same
 * mechanism cockpit-podman uses for podman.socket. The channel is bidirectional, so the daemon
 * pushes events and this page never polls.
 *
 * No build step, no framework: template literals and innerHTML.
 */
"use strict";

// The daemon's socket. A constant because a plugin cannot discover its own install path (cockpit
// #12358) and cannot read the daemon's config.ini. Must match [daemon] socket_path.
var SOCKET = "/run/cockpit-mcp/daemon.sock";

// Where install.sh might be. The page cannot ask the host where the plugin was installed, so it
// probes the documented package directories and uses the first hit. cockpit.spawn needs an absolute
// path, which is exactly what #12358 is about.
var INSTALL_CANDIDATES = [
    "/usr/share/cockpit/cockpit-mcp/install.sh",
    "/usr/local/share/cockpit/cockpit-mcp/install.sh",
];

var chan = null;
var calls = [];          // newest first
var pending = {};        // id -> call, the ones waiting for a human
var reasonFor = {};      // id -> the text typed in the reason box
var openId = null;       // which call's output is shown
var filter = "";
var conns = [];          // registered MCP clients (never their tokens)

function $(id) { return document.getElementById(id); }

function esc(s) {
    return String(s == null ? "" : s)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

// ===== Connection =====

function connect() {
    chan = cockpit.channel({ payload: "stream", unix: SOCKET });
    chan.addEventListener("ready", function () { setConn(true); send({ cmd: "status" }); load(); });
    chan.addEventListener("message", function (ev, data) { onLine(data); });
    chan.addEventListener("close", function (ev, opts) {
        setConn(false);
        showDown(opts && opts.message ? opts.message : "the daemon is not reachable");
    });
}

// The daemon may simply not be installed. Say what is wrong and offer to fix it, rather than
// showing an empty page and making the operator guess.
function showDown(why) {
    $("banner").className = "banner banner-down";
    $("banner").innerHTML = esc("Daemon unreachable on " + SOCKET + " - " + why)
        + ' <button id="install-btn" class="pf-button pf-button--primary">Install the daemon</button>';
    $("install-btn").addEventListener("click", function () { doInstall(); });
    findInstaller();
}

// Probe the known locations. Reading is harmless; the install only happens when the operator
// presses the button, because installing a root service must never be silent.
function findInstaller() {
    var candidates = INSTALL_CANDIDATES.slice();
    if (cockpit && cockpit.user) {
        try { cockpit.user().then(function (u) {
            if (u && u.home) candidates.push(u.home + "/.local/share/cockpit/cockpit-mcp/install.sh");
        }); } catch (e) { /* not fatal: we just may not find a user-local install */ }
    }
    candidates.forEach(function (path) {
        try {
            cockpit.file(path).read().then(function () {
                $("install-btn").setAttribute("data-path", path);
                $("install-btn").title = path;
            }, function () { /* this location does not exist, try the next */ });
        } catch (e) { /* same */ }
    });
}

function doInstall() {
    var path = $("install-btn").getAttribute("data-path");
    if (!path) { $("banner").innerHTML += " <em>(installer not found; install the plugin "
        + "directory first)</em>"; return; }
    $("install-btn").disabled = true;
    $("install-btn").textContent = "Installing...";
    // superuser "try": run as root if we can, and carry on if we cannot, so the failure is visible
    // in the log instead of silently doing nothing.
    cockpit.spawn([path], { superuser: "try", err: "message" })
        .then(function (out) { showInstallLog(out, true); retryConnect(); })
        .catch(function (err) { showInstallLog(err.message, false); });
}

function showInstallLog(text, good) {
    var box = $("install-log");
    box.hidden = false;
    box.className = "install-log " + (good ? "install-log-ok" : "install-log-bad");
    box.textContent = text;
}

function retryConnect() {
    // give systemd a moment to bring the socket up, then try again
    setTimeout(function () { if (chan) chan.close(); connect(); }, 1500);
}

function setConn(up) {
    $("conn").className = "conn " + (up ? "conn-up" : "conn-down");
    $("conn").textContent = up ? "connected" : "disconnected";
}

function send(obj) {
    if (!chan || !chan.valid) return;
    chan.send(JSON.stringify(obj) + "\n");
}

function load() {
    send({ cmd: "recent", limit: 100 });
    send({ cmd: "connections" });
}

function renderConns() {
    if (conns.length === 0) {
        $("conn-list").innerHTML = '<p class="empty">No clients registered. Until one is, anyone '
            + "who can reach the port gets the default tier.</p>";
        return;
    }
    var html = "";
    conns.forEach(function (c) {
        html += '<div class="connrow">'
             +  '<span class="connrow-name">' + esc(c.name) + "</span>"
             +  '<span class="row-tier">' + esc(c.tier) + "</span>"
             +  '<span class="row-dec ' + (c.mode === "auto" ? "auto" : "approved") + '">'
             +    esc(c.mode) + "</span>"
             +  '<button class="pf-button pf-button--danger" data-act="revoke" data-id="'
             +    esc(c.id) + '">Revoke</button>'
             +  "</div>";
    });
    $("conn-list").innerHTML = html;
}

// A token is generated on the host, shown once here, and never stored - so there is no way to
// display it again. Say that plainly instead of implying it can be recovered.
function showToken(msg) {
    var el = $("conn-token");
    el.hidden = false;
    el.innerHTML = 'Token for <b>' + esc(msg.name) + "</b> (" + esc(msg.tier) + ", " + esc(msg.mode)
        + "): <code>" + esc(msg.token) + "</code>"
        + ' &mdash; copy it now, it is shown once and is never stored.';
}

// ===== Messages =====

function onLine(text) {
    var lines = String(text).split("\n");
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i].trim();
        if (!line) continue;
        var msg;
        try { msg = JSON.parse(line); } catch (e) { continue; }
        // event first: a pending event also carries tier, so testing for status first would
        // swallow every approval.
        if (msg.event === "pending") { pending[msg.id] = msg; render(); }
        else if (msg.event === "resolved") { delete pending[msg.id]; render(); load(); }
        else if (msg.calls) { calls = msg.calls; render(); }
        else if (msg.connections) { conns = msg.connections; renderConns(); }
        else if (msg.token) showToken(msg);
        else if (msg.call) showDetail(msg.call);
        else if (msg.tier !== undefined || msg.mode !== undefined) showBanner(msg);
    }
}

function showBanner(msg) {
    var mode = msg.mode, tier = msg.tier;
    var risky = mode === "auto" && tier === "admin";
    $("banner").className = "banner " + (risky ? "banner-danger" : "banner-ok");
    $("banner").textContent =
        "Tier: " + tier + "    Mode: " + mode +
        (mode === "auto" ? "  (commands run WITHOUT asking you)" : "  (you approve each command)") +
        (risky ? "    admin + auto: nothing will stop it" : "");
}

// ===== Rendering =====

function render() {
    var n = Object.keys(pending).length;
    $("approvals").hidden = n === 0;
    var html = "";
    Object.keys(pending).forEach(function (id) {
        var c = pending[id];
        html += '<div class="approval">'
             +   '<div class="approval-cmd"><code>' + esc((c.argv || []).join(" ")) + "</code></div>"
             +   '<div class="approval-meta">tier ' + esc(c.tier) + " · id " + esc(c.id) + "</div>"
             +   '<textarea class="reason" data-id="' + esc(c.id) + '" rows="2"'
             +     ' placeholder="Reason for refusing (optional, sent back to the model)"></textarea>'
             +   '<div class="approval-buttons">'
             +     '<button class="pf-button pf-button--primary" data-act="approve" data-id="' + esc(c.id) + '">Approve</button>'
             +     '<button class="pf-button pf-button--danger" data-act="reject" data-id="' + esc(c.id) + '">Reject</button>'
             +   "</div>"
             + "</div>";
    });
    $("approval-list").innerHTML = html;

    var rows = calls.filter(function (c) {
        if (!filter) return true;
        return (c.argv || []).join(" ").toLowerCase().indexOf(filter) >= 0;
    });
    if (rows.length === 0) { $("calls").innerHTML = '<p class="empty">No commands recorded yet.</p>'; return; }
    var body = "";
    rows.forEach(function (c) {
        body += '<div class="row" data-id="' + esc(c.id) + '">'
             +  '<span class="row-id">#' + esc(c.id) + "</span>"
             +  '<code class="row-cmd">' + esc((c.argv || []).join(" ")) + "</code>"
             +  '<span class="row-tier">' + esc(c.tier) + "</span>"
             +  '<span class="row-dec ' + esc(c.approval) + '">' + esc(c.approval) + "</span>"
             +  '<span class="row-rc">' + esc(c.exit_code) + "</span>"
             +  '<span class="row-size">' + esc(c.output_bytes) + " B"
             +    (c.truncated ? " (truncated)" : "") + "</span>"
             +  "</div>";
    });
    $("calls").innerHTML = body;
}

function showDetail(call) {
    openId = call.id;
    $("detail").hidden = false;
    $("detail-title").textContent = "Output of #" + call.id + " — " + (call.argv || []).join(" ");
    $("detail-body").textContent = call.output == null ? "" : call.output;
}

// ===== Events =====

function attachEvents() {
    $("refresh").addEventListener("click", load);
    $("search").addEventListener("input", function (e) { filter = e.target.value.toLowerCase(); render(); });
    $("detail-close").addEventListener("click", function () { $("detail").hidden = true; openId = null; });


    // Buttons are re-created on every render, so the handlers live on the container.
    $("approval-list").addEventListener("click", function (e) {
        var btn = e.target.closest("button[data-act]");
        if (!btn) return;
        var id = Number(btn.getAttribute("data-id"));
        var box = document.querySelector('textarea.reason[data-id="' + id + '"]');
        send({ cmd: btn.getAttribute("data-act"), id: id, reason: box ? box.value : "" });
    });

    $("calls").addEventListener("click", function (e) {
        var row = e.target.closest(".row");
        if (!row) return;
        send({ cmd: "get", id: Number(row.getAttribute("data-id")) });
    });

    $("conn-form").addEventListener("submit", function (e) {
        e.preventDefault();
        send({ cmd: "add_connection", name: $("conn-name").value,
               tier: $("conn-tier").value, mode: $("conn-mode").value });
        $("conn-name").value = "";
    });

    $("conn-list").addEventListener("click", function (e) {
        var btn = e.target.closest("button[data-act]");
        if (!btn || btn.getAttribute("data-act") !== "revoke") return;
        send({ cmd: "revoke_connection", id: Number(btn.getAttribute("data-id")) });
    });

    $("approval-list").addEventListener("input", function (e) {
        if (e.target.classList.contains("reason")) reasonFor[e.target.getAttribute("data-id")] = e.target.value;
    });
}

function main() {
    attachEvents();
    connect();
}

main();

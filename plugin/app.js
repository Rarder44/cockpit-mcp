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

// Where the daemon copies everything it prints ([daemon] log_path). The page shows the tail of
// it: errors that used to need ssh are visible here. Must match the daemon default (issue 20).
var LOG_PATH = "/var/log/cockpit-mcp.log";

// Where install.sh might be. The page cannot ask the host where the plugin was installed, so it
// probes the documented package directories and uses the first hit. cockpit.spawn needs an absolute
// path, which is exactly what #12358 is about.
var INSTALL_CANDIDATES = [
    "/usr/share/cockpit/cockpit-mcp/install.sh",
    "/usr/local/share/cockpit/cockpit-mcp/install.sh",
];

var chan = null;
var update = null;       // {available, installed, latest, url} — c'e' una release nuova
var checkStatus = null;  // {text} or {error} — il pulsante "Updates" porta lo stato (issue 25)
var installing = false;  // true mentre l'installer gira: il pulsante dice "installing" con l'ingranaggio (issue 32)
var installDone = false; // issue 50: l'install e' finito bene: la pagina gira ancora il codice
                         // VECCHIO, il pulsante diventa un gran Reload blu con il punto esclamativo
var UPDATE_CACHE = "/tmp/cockpit-mcp-update-latest.sh";
var UPDATE_CHECK_TIMEOUT = 15000;  // ms: oltre questo il check e' "appeso", non attende per sempre
var calls = [];          // newest first
//NOTE: the MCP clients card (per-connection named tokens, issue 52) was removed at the
// operator's request - "I don't want to give the client a name". The daemon-side commands
// (connections/add_connection/update_connection) remain for CLI use; nothing on the page asks
// for them again. The code below is kept commented out, not deleted.
// var conns = [];        // the registered MCP clients (issue 52), never their tokens
var pol = { create: false, decisions: {} };   // the system container policy (issue 52 UI)
var contList = { docker: [], podman: [] };    // what the daemons run, for the policy dropdowns
var polTimer = null;        // the 3s list poll, armed only while the Docker section is open
var polSig = "";            // the last rendered list signature: re-render only when it changed
var POL_MS = 3000;          // the operator asked for 3s; safe because re-rendering is gated
var writablePaths = [];     // issue 60: the filesystem's writable-path exceptions, mirrored from
                            // the settings reply; the gear window edits them, Save persists them
var settingsRefresh = false; // issue 75: the settings reply after a granted privilege updates the
                            // UI without closing the gear window (the close is for the Save round trip)
var pending = {};        // id -> call, the ones waiting for a human
var privReqs = {};       // id -> privilege request, the ones waiting for a decision (issue 67):
                         // its own zone, its own banner - never mixed with the command approvals
var reasonFor = {};      // id -> the text typed in the reason box
var detailData = {};     // id -> the full call (output included), fetched on first expand
var detailRequested = {}; // id -> the get for it is already in flight or done (issue 38)
var expanded = {};       // id -> true when its expanded card is open
var filter = "";

function $(id) { return document.getElementById(id); }

function esc(s) {
    return String(s == null ? "" : s)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

// ===== Connection =====

// tail, not cockpit.file: the log grows without bound and the page only ever wants its end.
// No root needed: the daemon writes the file world-readable (0644).
function loadLog() {
    cockpit.spawn(["tail", "-n", "120", LOG_PATH], { err: "message" })
        .then(function (out) { $("log-body").textContent = out; },
              function (err) {
                  $("log-body").textContent = "no log readable at " + LOG_PATH + " - "
                      + (err.message || err) + " (the daemon may not run here at all)";
              });
}

function connect() {
    chan = cockpit.channel({ payload: "stream", unix: SOCKET });
    chan.addEventListener("ready", function () {
        setConn(true);
        $("banner").hidden = true;   // the daemon answered: the banner is only for failures
        // settings and token fill the top bar / settings bar (issue 24)
        send({ cmd: "settings" });
        send({ cmd: "token" });
        //NOTE: the MCP clients card is gone (operator: no client names); the page must not ask
        // for the connection list again.
        // send({ cmd: "connections" });
        // issue 36: subscribe to the pushed events and fetch whatever is already parked, so a
        // command from the MCP server shows up - with its buttons - without a reload.
        send({ cmd: "watch" });
        send({ cmd: "pending" });
        // issue 67: the privilege requests that may already be waiting, so the banner is right
        // on load - same pattern as the pending fetch above.
        send({ cmd: "priv_requests" });
        load();
        loadLog();
    });
    chan.addEventListener("message", function (ev, data) { onLine(data); });
    chan.addEventListener("close", function (ev, opts) {
        setConn(false);
        var why = opts && opts.message ? opts.message : "the daemon is not reachable";
        // "not-found" is cockpit's raw verdict for a unix socket that does not exist (ENOENT);
        // on its own it means nothing to the operator (issue 21).
        if (opts && opts.problem === "not-found") {
            why = "the socket file does not exist - the daemon is not running "
                + "(the Daemon log below says why, or press Install)";
        }
        showDown(why);
    });
}

// The daemon may simply not be installed. Say what is wrong and offer to fix it, rather than
// showing an empty page and making the operator guess.
function showDown(why) {
    $("banner").className = "banner banner-down";
    $("banner").hidden = false;
    $("banner").innerHTML = esc("Daemon unreachable on " + SOCKET + " - " + why)
        + ' <button id="install-btn" class="btn btn-primary">Install the daemon</button>';
    $("install-btn").addEventListener("click", function () { doInstall(); });
    findInstaller();
}

// Probe the known locations. The install only happens when the operator presses the button,
// because installing a root service must never be silent.
// Issue 68: the probe is `test -f` through a spawn, NOT cockpit.file(path).read(): on the
// cockpit Python bridge a read of a MISSING file RESOLVES with empty content (the fsread1
// channel answers {'tag': '-'} on FileNotFoundError), so the old read-probe "succeeded"
// everywhere, the LAST candidate always won data-path, and on hosts where the plugin lives in
// /usr/share the Install button clicked a /usr/local/share path that does not exist. A spawn
// rejects on a non-zero exit, so resolve/reject really means exists/missing. FIRST hit wins:
// the candidate order IS the preference.
function probeInstaller(path) {
    try {
        cockpit.spawn(["test", "-f", path], { err: "message" }).then(function () {
            var btn = $("install-btn");
            if (btn && !btn.getAttribute("data-path")) {
                btn.setAttribute("data-path", path);
                btn.title = path;
            }
        }, function () { /* this location does not exist, try the next */ });
    } catch (e) { /* the spawn did not even start: this location is out, try the next */ }
}

function findInstaller() {
    INSTALL_CANDIDATES.forEach(probeInstaller);
    // The user-local install, probed when cockpit.user() answers. It used to be pushed onto the
    // candidate list INSIDE the .then(), after the synchronous forEach had already iterated -
    // so it was never probed at all (issue 68).
    if (cockpit && cockpit.user) {
        try { cockpit.user().then(function (u) {
            if (u && u.home) probeInstaller(u.home + "/.local/share/cockpit/cockpit-mcp/install.sh");
        }); } catch (e) { /* not fatal: we just may not find a user-local install */ }
    }
}

function doInstall() {
    var path = $("install-btn").getAttribute("data-path");
    if (!path) {
        // No known location has install.sh: say so, and hand over the release one-liner when
        // the repo is known, instead of a dead end (issue 68).
        var url = UPDATE_REPO
            ? "curl -fsSL https://github.com/" + UPDATE_REPO + "/releases/latest/download/install.sh | sudo sh"
            : "";
        $("banner").innerHTML += " <em>(installer not found in the known package directories; "
            + "install the plugin directory first"
            + (url ? ", or run the release installer from a terminal: " + esc(url) : "")
            + ")</em>";
        return;
    }
    $("install-btn").disabled = true;
    $("install-btn").textContent = "Installing...";
    // superuser "try": run as root if we can, and carry on if we cannot, so the failure is visible
    // in the log instead of silently doing nothing.
    // "sh <script>" and not the script itself: exec'ing it directly needs the shebang's bash,
    // and on a host without bash cockpit reports a bare "not-found" (issue 21).
    // Issue 69: the installer reports every step on STDOUT and its stderr is empty for a plain
    // failure, so the rejection message alone can say nothing at all. cockpit hands the output
    // the process produced before failing over as the SECOND argument of the rejection handler -
    // show the why AND the transcript, or the operator cannot see which step went red.
    cockpit.spawn(["sh", path], { superuser: "try", err: "message" })
        .then(function (out) { showInstallLog(out, true); retryConnect(); })
        .catch(function (err, data) {
            var why = err.message || err.problem
                || (err.exit_status != null ? "exit status " + err.exit_status
                                            : String(err));
            showInstallLog(data ? "the installer failed (" + why + "):\n" + data
                                : "could not run " + path + ": " + why, false);
        });
}

function showInstallLog(text, good) {
    var box = $("install-log");
    box.hidden = false;
    box.className = "install-log " + (good ? "install-log-ok" : "install-log-bad");
    box.textContent = text;
}

function retryConnect() {
    // give systemd a moment to bring the socket up, then try again
    setTimeout(function () { if (chan) chan.close(); connect(); loadLog(); }, 1500);
}

function setConn(up) {
    $("conn").className = "dot " + (up ? "dot-up" : "dot-down");
    $("conn").title = up ? "connected" : "disconnected";
}

function send(obj) {
    if (!chan || !chan.valid) return;
    chan.send(JSON.stringify(obj) + "\n");
}

// Both dropdowns send the pair: the daemon validates and persists them together (issue 24).
// The Docker/Podman switch rides along too (issue 27): it is a system setting like the other two.
function sendSettings() {
    send({ cmd: "set_settings", tier: $("set-tier").value, mode: $("set-mode").value,
           expose_container_sockets: $("set-docker").checked });
}

// Issue 59: the single source of truth for the Docker/Podman block's visibility. At the
// read-write (admin) tier the whole block hides - the admin tier has no containment (sandbox.py
// returns before any socket mask), so the switch is bypassed and showing it would be a lie. At
// the sandboxed tiers it follows the checkbox exactly as before. The checkbox STATE is kept
// while hidden, so flipping back restores the operator's previous choice.
function syncDockerUi() {
    var admin = $("set-tier").value === "admin";
    var docker = $("set-docker").checked;
    $("docker-set").hidden = admin;                 // the whole checkbox + danger-line block
    $("docker-warn").hidden = !docker;              // danger line (lives inside the block above)
    $("docker-section").hidden = admin || !docker;  // policy section
}

// Issue 60: the gear + writable-paths window. Same single-source-of-truth pattern as
// syncDockerUi (issue 59): the gear shows where the sandbox runs (read_only and user - the rw
// binds in sandbox.py live in the shared base), not at admin, where no containment exists.
function syncPathsUi() {
    var t = $("set-tier").value;
    var show = (t === "read_only" || t === "user");
    $("set-paths").hidden = !show;
    if (!show) $("paths-win").hidden = true;   // no gear to open it with: close it
}

function openPathsWin() {
    $("paths-text").value = writablePaths.join("\n");
    $("paths-win").hidden = false;
}

function load() {
    send({ cmd: "recent", limit: 100 });
}

// ===== Auto-update =====
//
// Stesso meccanismo di cockpit-avahi: VERSION/UPDATE_REPO vivono in version.js (iniettate dal
// tool di rilascio), il check legge l'API GitHub con curl (niente root), l'install scarica
// l'asset install.sh della release e lo esegue come root. Un errore di rete non e' un guasto:
// la pagina resta verde e il title del pulsante dice cosa non ha funzionato.

function updateApiUrl() {
    return "https://api.github.com/repos/" + UPDATE_REPO + "/releases/latest";
}

function asInt(v) {
    var m = /^v?(\d+)$/.exec(String(v == null ? "" : v).trim());
    return m ? Number(m[1]) : null;
}

function renderUpdate() {
    // Lo stato vive nel pulsante stesso (issue 25): verde "up to date v..", giallo "checking…",
    // blu "Install update v.." quando c'e' una release nuova (issue 30: il banner e' sparito,
    // il blu e' l'invito a cliccare di nuovo per installare). Gli errori vanno nel title.
    var btn = $("btn-check-ver");
    var title = "Check for updates now";
    if (installDone) {
        // Issue 50: dopo un install riuscito i file del plugin nuovi sono a disco ma la pagina
        // carica li' il vecchio codice: il pulsante diventa l'invito a ricaricare, grande e blu
        // con il punto esclamativo. Un click ricarica la pagina e il plugin aggiornato si carica.
        btn.innerHTML = 'Reload<span class="upd-reload-bang">!</span>';
        btn.className = "btn btn-ver upd-new upd-reload";
        title = "The update is installed — reload the page to load the new version";
    } else if (installing) {
        // Issue 32: resta blu (e' ancora il pulsante dell'aggiornamento) ma dice "installing"
        // con un ingranaggio che gira. Gli altri stati non hanno la parola durante l'install.
        btn.innerHTML = 'installing <span class="spinner"></span>';
        btn.className = "btn btn-ver upd-new";
        title = "Installing the update…";
    } else if (update) {
        btn.textContent = "Install update v" + update.latest;
        btn.className = "btn btn-ver upd-new";
        title = "New version " + update.latest + " (installed " + update.installed
            + ") — click to install";
    } else if (checkStatus && checkStatus.text) {
        btn.textContent = checkStatus.text;
        btn.className = "btn btn-ver upd-checking";
        title = checkStatus.text;
    } else {
        btn.textContent = "up to date v" + VERSION;
        btn.className = "btn btn-ver upd-ok";
        if (checkStatus && checkStatus.error) title = checkStatus.error;
    }
    btn.title = title;
}

function checkUpdate() {
    // Copia dev (repo non configurata): niente da confrontare, silenzio.
    if (!UPDATE_REPO) return;
    checkStatus = { text: "checking…" };
    renderUpdate();
    console.log("[update] check: " + updateApiUrl());
    var settled = false;
    var timer = setTimeout(function () {
        if (settled) return;
        checkStatus = { error: "Update check timed out after " + (UPDATE_CHECK_TIMEOUT / 1000)
            + "s — see the browser console for details" };
        renderUpdate();
    }, UPDATE_CHECK_TIMEOUT);
    var p;
    try {
        p = cockpit.spawn(["curl", "-fsSL", updateApiUrl()], { err: "message" });
    } catch (e) {
        // Il spawn non e' nemmeno partito: dirlo invece di restare appesi.
        clearTimeout(timer);
        checkStatus = { error: "Update check could not start: " + (e.message || e) };
        renderUpdate();
        return;
    }
    p.then(function (out) {
        settled = true; clearTimeout(timer);
        console.log("[update] response head: " + String(out).slice(0, 200));
        var release;
        try { release = JSON.parse(out); } catch (e) {
            checkStatus = { error: "Update check failed: invalid response from GitHub" };
            renderUpdate();
            return;
        }
        var cur = asInt(VERSION), latest = asInt(release.tag_name);
        // Installata "dev" (o non numerica) => se esiste un release, c'e' l'aggiornamento.
        var available = cur === null ? latest !== null : (latest !== null && latest > cur);
        var shUrl = null;
        (release.assets || []).forEach(function (a) {
            if (a.name === "install.sh" && a.browser_download_url) shUrl = a.browser_download_url;
        });
        console.log("[update] installed=" + VERSION + " latest=" + release.tag_name
            + " available=" + available);
        if (available && shUrl) {
            update = { available: true, installed: VERSION, latest: latest, url: shUrl };
            checkStatus = null;
        } else {
            update = null;
            checkStatus = null;
        }
        renderUpdate();
    })
    .catch(function (err) {
        // Errore di rete: non un fallimento della pagina, ma va visto.
        settled = true; clearTimeout(timer);
        console.warn("[update] check failed:", err);
        update = null;
        checkStatus = { error: "Update check failed: " + (err.message || err) };
        renderUpdate();
    });
}

function installUpdate() {
    if (!update || !update.url) return;
    console.log("[update] install: " + update.url);
    // Lo stato "installing" vive nel pulsante stesso (issue 32), non nel checkStatus.
    installing = true;
    renderUpdate();
    // NOTA: il file scaricato e' in /tmp (scrivibile dall'utente) e viene eseguito come root.
    // Stesso modello di fiducia del pulsante Install esistente: chi controlla /tmp controlla
    // gia' la macchina, niente di nuovo si apre qui.
    cockpit.spawn(["curl", "-fsSL", update.url, "-o", UPDATE_CACHE])
        .then(function () {
            // superuser "try": gira come root se puo', altrimenti il fallimento resta visibile nel log.
            // sh e non bash: l'installer e' POSIX e su host senza bash "bash" non esiste (issue 21).
            return cockpit.spawn(["sh", UPDATE_CACHE], { superuser: "try", err: "message" });
        })
        .then(function (out) {
            console.log("[update] installer output: " + String(out).slice(0, 400));
            update = null;
            checkStatus = null;
            installing = false;
            installDone = true;   // issue 50: da qui il pulsante e' il gran Reload
            renderUpdate();
            showInstallLog(out, true);
            // L'installer ha riavviato il daemon: riconnetti come fa doInstall.
            if (chan) chan.close();
            retryConnect();
        })
        .catch(function (err) {
            console.warn("[update] install failed:", err);
            installing = false;
            checkStatus = { error: "Update failed: " + (err.message || err) };
            renderUpdate();
            showInstallLog("update install failed (download or run of " + UPDATE_CACHE
                + "): " + (err.message || err), false);
        });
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
        // issue 67: privilege requests have their own events and their own banner; they never
        // touch the approvals map, so the two zones cannot leak into each other.
        else if (msg.event === "priv_pending") { privReqs[msg.id] = msg; renderPriv(); }
        else if (msg.event === "priv_resolved") {
            delete privReqs[msg.id]; renderPriv();
            // issue 75: an APPROVED grant changes system state the page shows (the gear's
            // writable-paths list, the Docker switch, the container policy) - refetch settings
            // so the operator sees what they just granted and can revoke it from the gear.
            // Declined/timeout applied nothing: no refresh.
            if (msg.decision === "approved") { settingsRefresh = true; send({ cmd: "settings" }); }
        }
        // issue 39: the command has finished running. "resolved" only said WHEN it was decided;
        // this is when the row carries its final exit code and output. Drop the cached detail so
        // an expanded row refetches, then re-read the history.
        else if (msg.event === "done") {
            delete detailData[msg.id];
            delete detailRequested[msg.id];
            load();
        }
        // the answer to the connect-time {cmd:"pending"} (issue 36): same calls shape as recent,
        // but it fills the approvals map, not the history table - so it must come first.
        else if (msg.kind === "pending") {
            pending = {};
            (msg.calls || []).forEach(function (c) { pending[c.id] = c; });
            render();
        }
        // issue 67: the connect-time privilege-request fetch: same shape as "pending" above
        else if (msg.kind === "priv_requests") {
            privReqs = {};
            (msg.requests || []).forEach(function (r) { privReqs[r.id] = r; });
            renderPriv();
        }
        else if (msg.calls) { calls = msg.calls; render(); }
        else if (msg.call && msg.call) { detailData[msg.call.id] = msg.call; render(); }
        // settings and token (issue 24): they fill the dropdowns and the top-bar token box
        else if (msg.kind === "settings") {
            $("set-tier").value = msg.tier;
            $("set-mode").value = msg.mode;
            // Docker/Podman switch (issue 27): the danger line shows only when it is on.
            // Issue 59: the whole block hides at the read-write (admin) tier, where the switch
            // is bypassed anyway - visibility is synced with the tier too.
            $("set-docker").checked = !!msg.expose_container_sockets;
            syncDockerUi();
            // issue 60: the exceptions fill the gear window; a settings reply also means a Save
            // went through, so the window closes with the fresh value in it.
            if (msg.writable_paths) writablePaths = msg.writable_paths;
            $("paths-text").value = writablePaths.join("\n");  // issue 75: the open gear window updates live
            if (settingsRefresh) settingsRefresh = false;      // issue 75: a refresh keeps it open
            else $("paths-win").hidden = true;
            syncPathsUi();
            var docker = $("set-docker").checked && $("set-tier").value !== "admin";
            if (docker) {
                send({ cmd: "container_policy" });
                send({ cmd: "container_list" });
                startPol();
            } else {
                stopPol();
            }
            // l'indirizzo MCP (issue 25, fix issue 33): accanto al token, copiabile nell'LLM client.
            // Il daemon non conosce l'host con cui il browser ha raggiunto Cockpit: qualunque
            // host parta (0.0.0.0, [::], 127.0.0.1…) viene sostituito con l'host della pagina;
            // porta e path restano.
            if (msg.mcp_url) {
                var url = String(msg.mcp_url).replace(/^(https?:\/\/)(?:\[[^\]]*\]|[^:\/]+)/, "$1" + location.hostname);
                $("addr-input").value = url;
            }
        }
        else if (msg.kind === "token") { $("token-input").value = msg.token; }
        // issue 52 UI: the system container policy and the live container list
        else if (msg.kind === "container_policy") {
            pol = msg.policy || { create: false, decisions: {} };
            renderPol();
        }
        else if (msg.kind === "container_list") {
            var next = msg.containers || { docker: [], podman: [] };
            // re-render ONLY on change: the 3s poll must not restart the marquees or yank a
            // dropdown mid-choice when nothing actually moved
            var sig = JSON.stringify(next);
            if (sig !== polSig) {
                polSig = sig;
                contList = next;
                renderPol();
            }
        }
        //NOTE: the MCP clients branches are gone with the card (operator: no client names).
        // else if (msg.connections) { conns = msg.connections; renderConns(); }
        // else if (msg.token && msg.ok) { ... one-time token of a freshly added client ... }
    }
}

// ===== Rendering =====
//
// The table shows the OLDEST call first and keeps the view pinned to the bottom: the newest
// command appears where the eye already is, and scrolling up is the whole history. A row
// expands into a card with the complete command and its output (fetched on first expand).
// Same shape for the approvals below: type chips on the left, accept/refuse on the right.

function statusChips(c) {
    var html = "";
    if (c.exit_code === null || c.exit_code === undefined) html += '<span class="chip chip-warn">no result</span>';
    else if (c.exit_code === 0) html += '<span class="chip chip-ok">exit 0</span>';
    else html += '<span class="chip chip-bad">exit ' + esc(c.exit_code) + "</span>";
    if (c.approval === "rejected") html += '<span class="chip chip-bad">rejected</span>';
    else if (c.mode === "auto") html += '<span class="chip">auto</span>';
    return html;
}

// The expanded card of one history row: full command, then the output once it has arrived.
function expCard(c) {
    var d = detailData[c.id];
    var html = '<div class="exp-card">'
        + '<div class="head"><span class="label">command #' + esc(c.id) + "</span>"
        +   '<button class="copy" data-act="copy" data-target="cmd-' + esc(c.id) + '">copy command</button></div>'
        + '<pre id="cmd-' + esc(c.id) + '">' + esc((c.argv || []).join(" ")) + "</pre>";
    if (d) {
        html += '<div class="head"><span class="label">output'
             +  (d.truncated ? " (truncated)" : "") + "</span>"
             +  '<button class="copy" data-act="copy" data-target="out-' + esc(c.id) + '">copy output</button></div>'
             +  '<pre id="out-' + esc(c.id) + '">' + esc(d.output == null ? "" : d.output) + "</pre>";
    } else {
        html += '<p class="empty">output loading\u2026</p>';
    }
    return html + "</div>";
}

function renderCalls() {
    // daemon sends newest first; the table is oldest first, newest pinned at the bottom.
    var ordered = calls.slice().reverse();
    // The "when" of one row: date and time in their own small columns; the full stamp rides
    // along as the title so hovering says exactly when.
    function whenBits(ts) {
        var d = new Date((ts || 0) * 1000);
        function p(n) { return (n < 10 ? "0" : "") + n; }
        var date = p(d.getDate()) + "-" + p(d.getMonth() + 1);
        var time = p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
        var full = d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + time;
        return { date: date, time: time, full: full };
    }
    // issue 38: a row expanded WHILE pending joins the history already open, and the expand-click
    // path never ran for it — ask for its output here, once per row, instead of leaving
    // "output loading…" on screen forever.
    calls.forEach(function (c) {
        if (expanded[c.id] && !detailData[c.id] && !detailRequested[c.id]) {
            detailRequested[c.id] = true;
            send({ cmd: "get", id: Number(c.id) });
        }
    });
    if (filter) {
        ordered = ordered.filter(function (c) {
            return (c.argv || []).join(" ").toLowerCase().indexOf(filter) >= 0;
        });
    }
    var wrap = $("calls-scroll");
    var atBottom = wrap.dataset.atBottom !== "0";   // remember before the DOM changes
    var html = "";
    ordered.forEach(function (c, i) {
        var cmd = (c.argv || []).join(" ");
        var w = whenBits(c.created_at);
        html += '<div class="row ' + (i % 2 ? "odd" : "even") + '" data-id="' + esc(c.id) + '">'
             +  '<span class="col-exp"><button class="exp" data-act="expand" data-id="' + esc(c.id)
             +    '" title="Expand">' + (expanded[c.id] ? "\u25be" : "\u25b8") + "</button></span>"
             +  '<span class="col-date" title="' + esc(w.full) + '">' + esc(w.date) + "</span>"
             +  '<span class="col-time" title="' + esc(w.full) + '">' + esc(w.time) + "</span>"
             +  '<span class="col-cmd"><code class="cmd" title="' + esc(cmd) + '">' + esc(cmd) + "</code>"
             +    '<span class="meta">#' + esc(c.id) + " · " + esc(c.connection || "") + " · " + esc(c.tier) + "</span></span>"
             +  '<span class="col-status">' + statusChips(c) + "</span>"
             +  '<span class="col-act"><button class="del" data-act="delete" data-id="' + esc(c.id)
             +    '" title="Delete from the history">\u2715</button></span>'
             +  "</div>";
        if (expanded[c.id]) html += expCard(c);
    });
    if (!ordered.length) html = '<p class="empty">No commands recorded yet.</p>';
    $("calls-count").textContent = calls.length ? calls.length + " recorded" : "";
    $("calls").innerHTML = html;
    // stay pinned to the newest unless the operator scrolled up to read the history.
    if (atBottom) wrap.scrollTop = wrap.scrollHeight;
}

function renderApprovals() {
    var ids = Object.keys(pending);
    $("approvals").hidden = ids.length === 0;
    var html = "";
    ids.forEach(function (id, i) {
        var c = pending[id];
        var cmd = (c.argv || []).join(" ");
        html += '<div class="row ' + (i % 2 ? "odd" : "even") + '" data-id="' + esc(id) + '">'
             +  '<span class="col-exp"><button class="exp" data-act="expand" data-id="' + esc(id)
             +    '" title="Expand">' + (expanded[id] ? "\u25be" : "\u25b8") + "</button></span>"
             +  '<span class="col-cmd">'
             +    '<span class="chip chip-tier">' + esc(c.tier) + "</span> "
             +    '<span class="chip ' + (c.mode === "auto" ? "chip-warn" : "") + '">' + esc(c.mode) + "</span> "
             +    '<code class="cmd" title="' + esc(cmd) + '">' + esc(cmd) + "</code></span>"
             +  '<span class="col-status"><span class="chip chip-warn">waiting</span></span>'
             +  '<span class="col-act appr-actions">'
             +    '<button class="appr-ok" data-act="approve" data-id="' + esc(id) + '" title="Approve">\u2713</button>'
             +    '<button class="appr-no" data-act="reject" data-id="' + esc(id) + '" title="Reject">\u2715</button>'
             +  "</span>"
             +  "</div>";
        if (expanded[id]) {
            html += '<div class="exp-card">'
                 +  '<div class="head"><span class="label">command #' + esc(id) + "</span>"
                 +    '<button class="copy" data-act="copy" data-target="acmd-' + esc(id) + '">copy command</button></div>'
                 +  '<pre id="acmd-' + esc(id) + '">' + esc(cmd) + "</pre>"
                 +  '<textarea class="reason" data-id="' + esc(id) + '" rows="2"'
                 +    ' placeholder="Reason for refusing (optional, sent back to the model)"></textarea>'
                 +  "</div>";
        }
    });
    $("approval-list").innerHTML = html;
}

function render() {
    renderCalls();
    renderApprovals();
    renderPriv();
}

// ===== Privilege requests (issue 67) =====
//
// The model asked for a permission it lacks. Its own yellow banner under the top bar, visible
// only while at least one request waits. Deliberately unlike the task-approval card: the words
// say "permission", the buttons say Approve/Decline (no bare glyphs), and each row spells out
// WHAT would be granted and to whom - so an over-broad grant cannot slip through by confusion.

var PRIV_KIND_TEXT = {
    writable_path:     function (r) { return "write access to " + (r.target || "?"); },
    docker_sockets:    function () { return "expose the Docker/Podman sockets to the sandbox"; },
    create_containers: function () { return "create containers and pull images"; },
    container_read:    function (r) { return "read access to " + (r.target || "?"); },
    container_write:   function (r) { return "read-write access to " + (r.target || "?"); },
};

function renderPriv() {
    var ids = Object.keys(privReqs);
    $("priv-banner").hidden = ids.length === 0;
    var html = "";
    ids.forEach(function (id) {
        var r = privReqs[id];
        var say = PRIV_KIND_TEXT[r.kind] || function () { return r.kind; };
        var scope = r.scope || (r.conn_id ? "connection" : "system");
        var from = scope === "system"
            ? "from the system token — applies system-wide"
            : "from \u201c" + esc(r.connection) + "\u201d — this connection only";
        html += '<div class="priv-row" data-id="' + esc(id) + '">'
             +  '<span class="chip chip-warn">' + esc(r.kind) + "</span> "
             +  '<span class="priv-what">' + esc(say(r)) + "</span>"
             +  (r.reason ? ' <span class="priv-why" title="the model\u2019s reason">\u201c'
                           + esc(r.reason) + "\u201d</span>" : "")
             +  '<span class="priv-from">' + esc(from) + " · " + esc(r.tier || "") + "</span>"
             +  '<span class="priv-actions">'
             +    '<button class="appr-ok" data-act="priv-approve" data-id="' + esc(id)
             +      '" title="Grant this privilege">Approve</button>'
             +    '<button class="appr-no" data-act="priv-decline" data-id="' + esc(id)
             +      '" title="Refuse this privilege">Decline</button>'
             +  "</span>"
             +  "</div>";
    });
    $("priv-list").innerHTML = html;
}

//NOTE: renderConns and the MCP clients handlers were removed at the operator's request (the
// card must not exist again). Kept here, commented out, so the history of the feature is not lost.
/*
function renderConns() {
    var html = "";
    conns.forEach(function (c) {
        html += '<div class="conn-row">'
            + '<div class="conn-head"><b>' + esc(c.name) + "</b> "
            +   '<span class="chip">' + esc(c.tier) + "</span> "
            +   '<span class="chip">' + esc(c.mode) + "</span>"
            +   (c.enabled ? "" : ' <span class="chip chip-bad">revoked</span>')
            +   '<button class="btn btn-ghost" data-act="revoke" data-id="' + esc(c.id)
            +     '" title="Disable this token">Revoke</button></div>'
            + '<div class="conn-fields">'
            +   '<label>read <input type="text" id="conns-read-' + esc(c.id) + '" value="'
            +     esc(c.read_list || "") + '" placeholder="every container"></label>'
            +   '<label>write <input type="text" id="conns-write-' + esc(c.id) + '" value="'
            +     esc(c.write_list || "") + '" placeholder="nothing"></label>'
            +   '<label><input type="checkbox" id="conns-create-' + esc(c.id) + '"'
            +     (c.can_create ? " checked" : "") + '> may create containers / pull</label>'
            +   '<button class="btn btn-ghost" data-act="save-conns" data-id="' + esc(c.id)
            +     '">Save</button>'
            + '</div>'
            + '<div class="hint">comma-separated: container name, id or compose project. '
            +   'empty read = sees every container; write implies read; containers created '
            +   'afterwards are fully accessible</div>'
            + "</div>";
    });
    if (!conns.length) html = '<p class="empty">No MCP clients registered yet.</p>';
    $("conns-list").innerHTML = html;
}
*/

// ===== the system container policy (issue 52 UI) =====
// The list poll (operator, 2026-12-12): every 3s while the Docker section is open, ask for the
// live list so containers the model creates show up without a manual refresh. Two guards keep
// it harmless: it stops the moment the switch goes off, and the list handler re-renders ONLY
// when the content changed - rebuilding every tick would restart the name marquees and could
// yank a dropdown mid-choice. Rights never depend on this page: absence = read-write is
// enforced at the proxy with or without it.
function polTick() { send({ cmd: "container_list" }); }
function startPol() {
    stopPol();
    if (typeof setInterval === "function") polTimer = setInterval(polTick, POL_MS);
}
function stopPol() {
    if (polTimer !== null && typeof clearInterval === "function") clearInterval(polTimer);
    polTimer = null;
}

// The live containers, grouped by compose project, one dropdown each (hidden / read /
// read-write), plus an "apply to all" shortcut. A decision is saved the moment it changes;
// containers with NO saved decision show read-write selected, because that is what they
// ARE: the operator's rule (issue 54) - no decision = full rights. The GUI never gates
// enforcement: the daemon decides at the proxy, immediately, with or without this page.
function renderPol() {
    $("pol-create").checked = !!pol.create;
    var groups = {};
    ["docker", "podman"].forEach(function (api) {
        (contList[api] || []).forEach(function (c) {
            var g = c.project || "";
            (groups[g] = groups[g] || []).push(c);
        });
    });
    var html = "";
    Object.keys(groups).sort().forEach(function (g) {
        if (g) html += '<div class="pol-group">' + esc(g) + "</div>";
        groups[g].forEach(function (c) {
            var val = pol.decisions[c.id] || "rw";
            var nm = (c.names && c.names[0]) || c.id.slice(0, 12);
            // plain for now: polMarquee() below measures and turns the overflowing ones into
            // marquees, so the decision is made on real pixels, not a character guess
            html += '<div class="pol-row"><span class="pol-name" title="' + esc(nm) + '">'
                 +  esc(nm) + "</span>"
                 +  '<select class="pol-sel" data-cid="' + esc(c.id) + '">'
                 +  ["hidden", "read", "rw"].map(function (v) {
                        return '<option value="' + v + '"' + (v === val ? " selected" : "") + '>'
                             + (v === "rw" ? "read-write" : v) + "</option>";
                    }).join("")
                 +  "</select></div>";
        });
    });
    if (!html) {
        // show WHY the lookup came up empty when the daemon said so (issue 52 UI)
        var errs = ["docker", "podman"].map(function (a) {
            var e = (contList.errors || {})[a];
            return e ? a + ": " + e : "";
        }).filter(Boolean).join(" — ");
        html = '<p class="empty">' + esc(errs || "No containers found (is Docker or Podman running?).") + "</p>";
    }
    $("pol-list").innerHTML = html;
    polMarquee();
}

// The names that do not fit their box become marquees: measure AFTER rendering (reading
// scrollWidth forces the layout), and wrap the overflowing ones in a track holding two copies
// of the text — shifted by half, the loop is seamless. The duration scales with the length so
// the speed feels the same on every name. A name that fits keeps its ellipsis.
function polMarquee() {
    var list = $("pol-list");
    if (!list || typeof list.querySelectorAll !== "function") return;   // the node test stub
    var names = list.querySelectorAll(".pol-name");
    for (var i = 0; i < names.length; i++) {
        var el = names[i];
        if (el.scrollWidth <= el.clientWidth + 1) continue;   // fits: nothing to do
        var nm = el.textContent;
        var dur = Math.max(6, Math.round(nm.length * 0.3));
        el.classList.add("scroll");
        el.innerHTML = '<span class="track" style="animation-duration:' + dur + 's">'
                     + esc(nm) + "&nbsp;&nbsp;&nbsp;" + esc(nm) + "&nbsp;&nbsp;&nbsp;</span>";
    }
}

function savePol() {
    send({ cmd: "set_container_policy",
           policy: { create: !!pol.create, decisions: pol.decisions } });
}

// The clipboard, with the button itself as feedback. Cockpit serves https, so the async API works.
function copyText(text, btn) {
    var old = btn.textContent;
    navigator.clipboard.writeText(text).then(function () {
        btn.textContent = "copied";
        setTimeout(function () { btn.textContent = old; }, 1200);
    }, function () { btn.textContent = "copy failed"; });
}

// One row action, shared by the commands table and the approvals block.
function onRowAction(act, id, btn) {
    if (act === "expand") {
        if (expanded[id]) delete expanded[id];
        else {
            expanded[id] = true;
            // the output of a finished call is fetched once, on the first expand
            if (!detailData[id] && calls.some(function (c) { return String(c.id) === id; })) {
                send({ cmd: "get", id: Number(id) });
            }
        }
        render();
    } else if (act === "delete") {
        // optimistic: the row goes now, the daemon confirms by simply not sending it back
        calls = calls.filter(function (c) { return String(c.id) !== id; });
        delete expanded[id];
        delete detailData[id];
        delete detailRequested[id];
        render();
        send({ cmd: "delete", id: Number(id) });
    } else if (act === "copy") {
        var el = $(btn.getAttribute("data-target"));
        copyText(el ? el.textContent : "", btn);
    }
}

// ===== Events =====

function attachEvents() {
    $("refresh").addEventListener("click", load);
    $("log-refresh").addEventListener("click", loadLog);
    // issue 42: delete the whole recorded history — the same per-id command the row buttons
    // send, once per recorded call. Optimistic: the table empties now.
    $("calls-clear").addEventListener("click", function () {
        calls.forEach(function (c) { send({ cmd: "delete", id: Number(c.id) }); });
        calls = [];
        render();
    });
    // Il pulsante e' sia "check" sia "install" (issue 30): blu = c'e' una release, un secondo
    // clic avvia l'installazione. Il banner giallo con Install/Later non c'e' piu'.
    $("btn-check-ver").addEventListener("click", function () {
        if (installDone) { window.location.reload(); return; }   // issue 50
        if (update) installUpdate();
        else checkUpdate();
    });
    $("search").addEventListener("input", function (e) { filter = e.target.value.toLowerCase(); render(); });

    // Approve/deny the WHOLE queue at once (issue 26): the same per-id command the row buttons
    // send, once per parked id. No confirmation dialog: the operator asked for none.
    $("appr-all-ok").addEventListener("click", function () {
        Object.keys(pending).forEach(function (id) {
            send({ cmd: "approve", id: Number(id) });
        });
    });
    $("appr-all-no").addEventListener("click", function () {
        Object.keys(pending).forEach(function (id) {
            // empty reason: the daemon fills its default for a rejected call
            send({ cmd: "reject", id: Number(id), reason: "" });
        });
    });

    // Whether the view sits at the bottom decides if a re-render scrolls to the newest row.
    $("calls-scroll").addEventListener("scroll", function () {
        var w = $("calls-scroll");
        w.dataset.atBottom = (w.scrollHeight - w.scrollTop - w.clientHeight < 60) ? "1" : "0";
    });

    // Buttons are re-created on every render, so the handlers live on the container.
    $("approval-list").addEventListener("click", function (e) {
        var btn = e.target.closest("button[data-act]");
        if (!btn) return;
        var act = btn.getAttribute("data-act");
        var id = btn.getAttribute("data-id");
        if (act === "approve" || act === "reject") {
            var box = document.querySelector('textarea.reason[data-id="' + id + '"]');
            send({ cmd: act, id: Number(id), reason: box ? box.value : "" });
        } else {
            onRowAction(act, id, btn);
        }
    });

    // issue 67: privilege decisions - own commands, own zone. Declining carries no reason box:
    // the banner stays a quick decision, and the model is told plainly "declined by the operator".
    $("priv-list").addEventListener("click", function (e) {
        var btn = e.target.closest("button[data-act]");
        if (!btn) return;
        var act = btn.getAttribute("data-act");
        if (act !== "priv-approve" && act !== "priv-decline") return;
        send({ cmd: "priv_decide", id: Number(btn.getAttribute("data-id")),
               decision: act === "priv-approve" ? "approved" : "declined" });
    });

    $("calls").addEventListener("click", function (e) {
        var btn = e.target.closest("button[data-act]");
        if (!btn) return;
        onRowAction(btn.getAttribute("data-act"), btn.getAttribute("data-id"), btn);
    });

    // The system token (issue 24): copy it, or regenerate it (the old one stops working).
    $("token-copy").addEventListener("click", function () {
        copyText($("token-input").value, $("token-copy"));
    });
    $("token-regen").addEventListener("click", function () { send({ cmd: "regenerate_token" }); });

    // L'indirizzo MCP (issue 25): copia l'url da incollare nel client dell'LLM.
    $("addr-copy").addEventListener("click", function () {
        copyText($("addr-input").value, $("addr-copy"));
    });

    // tier/mode are system settings: a change is sent and persisted by the daemon at once.
    $("set-tier").addEventListener("change", function () {
        // Issue 59: the read-write (admin) tier hides the whole Docker block (the switch is
        // bypassed there); the sandboxed tiers restore it. Re-arm the live list + poll when the
        // block reappears, stop the poll when it hides.
        syncDockerUi();
        syncPathsUi();   // issue 60: the gear follows the tier the same way
        if ($("set-tier").value !== "admin" && $("set-docker").checked) {
            send({ cmd: "container_policy" });
            send({ cmd: "container_list" });
            startPol();
        } else {
            stopPol();
        }
        sendSettings();
    });
    $("set-mode").addEventListener("change", sendSettings);

    // issue 60: the gear opens the writable-paths window. Save sends ONLY writable_paths: the
    // daemon keeps tier/mode/socket when those keys are missing. The reply (kind "settings")
    // refreshes the value and closes the window (see the settings branch above).
    $("set-paths").addEventListener("click", openPathsWin);
    $("paths-save").addEventListener("click", function () {
        var paths = $("paths-text").value.split("\n")
            .map(function (p) { return p.trim(); })
            .filter(function (p) { return p; });
        send({ cmd: "set_settings", writable_paths: paths });
    });
    $("paths-cancel").addEventListener("click", function () { $("paths-win").hidden = true; });
    // the dimmed area around the card closes too (a click ON the card must not)
    $("paths-win").addEventListener("click", function (e) {
        if (e && e.target === $("paths-win")) $("paths-win").hidden = true;
    });
    syncPathsUi();   // the dropdown's current value decides the gear's first visibility

    // The Docker/Podman switch (issue 27): show/hide the danger line at once, then persist.
    $("set-docker").addEventListener("change", function () {
        syncDockerUi();   // issue 59: single source of truth for the block's visibility
        // issue 52 UI: the policy needs the live list and the saved decisions
        if ($("set-docker").checked) {
            send({ cmd: "container_policy" });
            send({ cmd: "container_list" });
            startPol();
        } else {
            stopPol();
        }
        sendSettings();
    });

    // issue 52 UI: the policy. Every change is saved at once; "apply to all" sets every
    // listed container to the chosen value, then resets the shortcut dropdown.
    $("pol-create").addEventListener("change", function () {
        pol.create = $("pol-create").checked;
        savePol();
    });
    // issue 54: refresh the live list - the model may have created containers since the last
    // fetch. Purely display: the daemon's default (no decision = read-write) needs no GUI
    // round-trip, so a missed refresh can never leave a container uncontrolled.
    $("pol-refresh").addEventListener("click", function () {
        send({ cmd: "container_policy" });
        send({ cmd: "container_list" });
    });
    $("pol-list").addEventListener("change", function (e) {
        var sel = e.target;
        if (sel && sel.classList && sel.classList.contains("pol-sel")) {
            pol.decisions[sel.getAttribute("data-cid")] = sel.value;
            savePol();
        }
    });
    $("pol-all").addEventListener("change", function () {
        var v = $("pol-all").value;
        if (!v) return;
        ["docker", "podman"].forEach(function (api) {
            (contList[api] || []).forEach(function (c) { pol.decisions[c.id] = v; });
        });
        renderPol();
        savePol();
        $("pol-all").value = "";
    });

    $("approval-list").addEventListener("input", function (e) {
        if (e.target.classList.contains("reason")) reasonFor[e.target.getAttribute("data-id")] = e.target.value;
    });

    //NOTE: the MCP clients handlers were removed at the operator's request (no client names).
    /*
    $("conns-add-btn").addEventListener("click", function () {
        var name = $("conns-name").value.trim();
        if (!name) return;
        send({ cmd: "add_connection", name: name, tier: $("conns-tier").value,
               mode: $("conns-mode").value });
        $("conns-name").value = "";
    });
    $("conns-list").addEventListener("click", function (e) {
        var btn = e.target.closest("button[data-act]");
        if (!btn) return;
        var act = btn.getAttribute("data-act");
        var id = btn.getAttribute("data-id");
        if (act === "revoke") {
            send({ cmd: "revoke_connection", id: Number(id) });
            send({ cmd: "connections" });
        } else if (act === "save-conns") {
            send({ cmd: "update_connection", id: Number(id),
                   read_list: $("conns-read-" + id).value,
                   write_list: $("conns-write-" + id).value,
                   can_create: $("conns-create-" + id).checked });
            send({ cmd: "connections" });
        }
    });
    */
}

function main() {
    attachEvents();
    // senza cockpit.js la pagina e' mezza morta: dirlo invece di restare muta (issue 18).
    if (typeof cockpit === "undefined") {
        $("banner").className = "banner banner-danger";
        $("banner").hidden = false;
        $("banner").innerHTML = "Cockpit runtime not loaded (base1/cockpit.js). The page must be "
            + "opened through Cockpit, e.g. <code>https://" + location.hostname + ":9090/cockpit-mcp/</code>"
            + " — check the browser devtools (Network) for a failed cockpit.js request.";
        checkStatus = { error: "cockpit runtime is not loaded on this page" };
        renderUpdate();
        console.error("[update] cockpit.js is not loaded; page URL: " + location.href);
        return;
    }
    renderUpdate();   // stato di partenza del pulsante: "up to date v.." finche' il check non risponde
    connect();
    loadLog();
    checkUpdate();
}

main();

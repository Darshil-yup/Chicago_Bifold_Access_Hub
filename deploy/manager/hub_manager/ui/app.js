(function () {
  "use strict";
  var STEPS = [["verify", "Check the update file"], ["backup", "Make a backup"], ["stop", "Stop the Hub"], ["apply", "Copy the new files"], ["migrate", "Update the data"], ["database", "Update the Access database"], ["start", "Start the Hub"], ["health", "Check the Hub is healthy"]];
  var $ = function (id) { return document.getElementById(id); };
  var state = {}, details = "";

  // The mock is used ONLY on explicit opt-in (index.html?mock=1, to view the page in a normal browser).
  // The real window injects window.pywebview after this script has run, so every real call waits for the bridge.
  var useMock = /[?&]mock=1/.test(location.search);
  var bridgeReady = new Promise(function (resolve) {
    var waited = 0;
    function up() { return !!(window.pywebview && window.pywebview.api); }
    if (up()) return resolve(true);
    window.addEventListener("pywebviewready", function () { resolve(up()); });
    var t = setInterval(function () {
      waited += 100;
      if (up()) { clearInterval(t); resolve(true); }
      else if (waited >= 20000) { clearInterval(t); resolve(false); }
    }, 100);
  });
  function api(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    var p;
    try {
      if (useMock) p = Promise.resolve(MOCK[name] ? MOCK[name].apply(null, args) : { ok: true });
      else p = bridgeReady.then(function (ok) {
        if (!ok) return { ok: false, message: "The program window did not connect. Close it and open it again." };
        return window.pywebview.api[name].apply(null, args);
      });
    } catch (e) { p = Promise.reject(e); }
    return p.catch(function (e) { return { ok: false, message: (e && e.message) || "The program did not answer." }; });
  }
  var MOCK = {
    get_state: function () { return { ok: true, installed: "1.6.20", is_admin: true, can_update: true, blocker: null, package: { version: "1.6.21", description: "Demo update", checksum_ok: true, name: "AccessHub-Update-1.6.21.hubpkg" } }; },
    update_start: function () { var i = 0; var t = setInterval(function () { var s = STEPS[i++]; if (!s) { clearInterval(t); window.onManagerEvent({ type: "update", final: true, result: { ok: true, from: "1.6.20", to: "1.6.21", message: "Updated 1.6.20 -> 1.6.21", log: "history.log" } }); return; } window.onManagerEvent({ type: "update", step: s[0], state: "running" }); window.onManagerEvent({ type: "update", step: s[0], state: "ok" }); }, 350); return { ok: true, started: true }; },
    keys_status: function () { return { ok: true, found: true, is_admin: true, keys: { FOLLOWUP_SECRET: false, FOLLOWUP_PULL_KEY: false } }; }
  };

  function toast(msg) { var t = $("toast"); t.textContent = msg; t.hidden = false; setTimeout(function () { t.hidden = true; }, 3500); }
  function fail(r) { details = (r && (r.details || r.message)) || ""; toast((r && r.message) || "Something went wrong."); }

  function show(name) {
    document.querySelectorAll(".screen").forEach(function (s) { s.classList.toggle("on", s.id === "screen-" + name); });
    document.querySelectorAll(".nav").forEach(function (b) { b.classList.toggle("on", b.dataset.go === name); });
    if (name === "keys") loadKeys();
  }
  window.startScreen = function (name) { show(name); loadState(); };
  document.querySelectorAll(".nav").forEach(function (b) { b.addEventListener("click", function () { show(b.dataset.go); }); });

  // ── Update ──
  function loadState() {
    api("get_state").then(function (s) {
      state = s;
      if (!s.ok) { $("upd-summary").textContent = s.message || "Something went wrong."; return; }
      $("ver").textContent = "Installed " + s.installed;
      var p = s.package;
      $("upd-summary").innerHTML = p ? "<b>Installed:</b> " + esc(s.installed) + " &nbsp; <b>This update:</b> " + esc(p.version) + (p.description ? "<div class='hint'>" + esc(p.description) + "</div>" : "") + (s.blocker ? "<div class='hint' style='color:var(--bad)'>" + esc(s.blocker) + "</div>" : "")
        : esc(s.blocker || "No update file found.");
      $("upd-go").disabled = stepsDrawn || !s.can_update;
    });
  }
  function esc(t) { return String(t == null ? "" : t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
  var stepsDrawn = false;
  function drawSteps() { stepsDrawn = true; $("upd-list").innerHTML = STEPS.map(function (s) { return '<li id="st-' + s[0] + '">' + s[1] + "</li>"; }).join(""); $("upd-bar").style.width = "0"; }
  // In the elevated --apply start the update runs from Python, so the first event has to set the steps up.
  function ensureSteps() { if (stepsDrawn) return; $("upd-steps").hidden = false; $("upd-result").hidden = true; drawSteps(); $("upd-go").disabled = true; }
  $("upd-go").addEventListener("click", function () {
    if (!confirm("The Hub stops for about a minute while it updates. Continue?")) return;
    $("upd-steps").hidden = false; $("upd-result").hidden = true; drawSteps(); details = ""; $("upd-go").disabled = true;
    api("update_start").then(function (r) {
      if (!r.ok) { fail(r); stepsDrawn = false; $("upd-go").disabled = false; }
      else if (r.relaunched === true) { toast("Continuing as administrator..."); setTimeout(function () { api("close_app"); }, 1500); }
      else if (r.relaunched === false) { toast("The update needs administrator rights."); stepsDrawn = false; $("upd-go").disabled = false; }
    });
  });
  $("upd-dash").addEventListener("click", function () { window.open("http" + "://localhost:8000/dashboard"); });
  $("upd-copy").addEventListener("click", function () { navigator.clipboard.writeText(details).then(function () { toast("Details copied."); }); });

  window.onManagerEvent = function (e) {
    if (e.type !== "update") return;
    ensureSteps();
    if (e.final) {
      var r = e.result; $("upd-steps").hidden = false; $("upd-result").hidden = false;
      $("upd-result").className = "card result " + (r.ok ? "ok" : "bad");
      $("upd-result").innerHTML = "<h2>" + (r.ok ? "Update complete" : (r.rolled_back ? "The update failed and the previous version was restored" : "The update did not complete")) + "</h2>" + esc(r.message) + (r.database ? "<div class='hint'>" + esc(r.database) + "</div>" : "") + (r.log ? "<div class='hint'>Log: " + esc(r.log) + "</div>" : "");
      details = r.message + "\n" + (r.log || "") + "\n" + details; $("upd-copy").hidden = false; $("upd-dash").hidden = !r.ok; $("upd-go").disabled = r.ok;
      if (r.ok) $("upd-bar").style.width = "100%"; return;
    }
    if (e.step === "rollback") {
      // Shown only when a rollback happens; the last rollback event is the final word.
      var rb = $("st-rollback");
      if (!rb) {
        // A stop/apply/migrate/start failure emits no step error: the step still "running" is the one that failed.
        document.querySelectorAll("#upd-list li.running").forEach(function (x) { x.className = "error"; });
        rb = document.createElement("li"); rb.id = "st-rollback"; rb.textContent = "Restore the previous version"; $("upd-list").appendChild(rb); }
      rb.className = e.state;
      if (e.detail) details += "rollback: " + e.detail + "\n";
      return;
    }
    var li = $("st-" + e.step); if (!li) return;
    li.className = e.state; if (e.state === "ok") { var done = STEPS.filter(function (s) { return $("st-" + s[0]).className === "ok"; }).length; $("upd-bar").style.width = Math.round(100 * done / STEPS.length) + "%"; }
    if (e.state === "error") details += e.step + ": " + (e.detail || "") + "\n";
  };

  // ── Merge ──
  function main() { return $("m-main").value.trim() || null; }
  $("m-info").addEventListener("click", function () { api("merge_info", main()).then(function (r) { $("m-info-out").textContent = r.ok ? (r.path + " (" + r.mb + " MB)" + (r.open_in_access ? " - open in Access" : "") + (r.hub_running ? " - the Hub is using it" : "")) : (r.message || "Something went wrong."); if (r.ok && !$("m-main").value) $("m-main").value = r.path; $("m-hub").textContent = r.hub_running ? "The Hub is running. Stop it before applying." : ""; }); });
  // Editing the path after a preview means the preview no longer matches what Apply would use.
  $("m-main").addEventListener("input", function () { $("m-apply").disabled = true; });
  var unlinked = [];
  function table(rows) { if (!rows || !rows.length) return ""; return "<table><tr><th>Table</th><th>Read</th><th>To copy</th><th>Already there</th><th>Conflicts</th><th>Not copied</th></tr>" + rows.map(function (r) { return "<tr><td>" + esc(r.table) + "</td><td>" + esc(r.read) + "</td><td>" + esc(r.copied) + "</td><td>" + esc(r.existing) + "</td><td>" + esc(r.conflicts) + "</td><td>" + esc(r.skipped) + "</td></tr>"; }).join("") + "</table>"; }
  $("m-preview").addEventListener("click", function () {
    $("m-table").textContent = "Reading..."; $("m-unlinked").innerHTML = ""; unlinked = []; $("m-apply").disabled = true;
    api("merge_preview", main()).then(function (r) {
      if (!r.ok) { $("m-table").textContent = r.message || "The preview failed."; fail(r); return; }
      $("m-table").innerHTML = table(r.rows); $("m-apply").disabled = false;
      if (r.unlinked && r.unlinked.length) {
        unlinked = r.unlinked; // names stay in this array, never in attributes
        $("m-unlinked").innerHTML = "<h2>Workers that could not be linked</h2>" + unlinked.map(function (u, i) { return "<div class='row'><b>" + esc(u.name) + "</b> (" + esc(u.count) + ") <button data-i=\"" + i + "\" class=\"pick\">Choose contact</button></div>"; }).join("");
        document.querySelectorAll(".pick").forEach(function (b) { b.addEventListener("click", function () { pickContact(unlinked[parseInt(b.dataset.i, 10)].name); }); });
      }
    });
  });
  function pickContact(name) {
    api("merge_contacts", main() || "").then(function (r) {
      if (!r.ok) return fail(r);
      var id = prompt("Contact for " + name + ":\n" + r.contacts.map(function (c) { return c.id + "  " + c.name + (c.active ? "" : " (inactive)"); }).join("\n") + "\n\nType the contact ID:");
      if (id && /^\d+$/.test(id)) api("merge_map", name, parseInt(id, 10)).then(function (m) { m.ok ? toast("Saved. Run the preview again.") : fail(m); });
    });
  }
  $("m-apply").addEventListener("click", function () {
    if (!confirm("Copy these rows into the main database now? A backup is made first.")) return;
    api("merge_apply", main()).then(function (r) { $("m-out").hidden = false; $("m-out").textContent = r.text || r.message; if (!r.ok) { fail(r); $("m-hub").textContent = r.message || ""; } else { toast("Merge finished."); $("m-apply").disabled = true; } });
  });
  $("m-check").addEventListener("click", function () { api("merge_check", main()).then(function (r) { $("m-out").hidden = false; $("m-out").textContent = r.text || r.message; }); });
  $("m-clean").addEventListener("click", function () { api("merge_clean", main(), false).then(function (r) { $("m-out").hidden = false; $("m-out").textContent = r.text || r.message; if (r.ok && /can be removed/.test(r.text) && confirm("Remove these repeated rows now? A backup is made first.")) api("merge_clean", main(), true).then(function (a) { $("m-out").textContent = a.text || a.message || "Something went wrong."; if (!a.ok) fail(a); }); }); });
  $("m-reports").addEventListener("click", function () { api("open_folder", "reports"); });
  $("m-incoming").addEventListener("click", function () { api("open_folder", "incoming"); });

  // ── Keys ──
  function loadKeys() {
    api("keys_status").then(function (r) {
      if (!r.ok) return fail(r);
      $("k-status").innerHTML = r.found ? "FOLLOWUP_SECRET: <b>" + (r.keys.FOLLOWUP_SECRET ? "set" : "missing") + "</b> &nbsp; FOLLOWUP_PULL_KEY: <b>" + (r.keys.FOLLOWUP_PULL_KEY ? "set" : "missing") + "</b>" : "hub.env was not found. Is the Access Hub installed on this PC?";
      $("k-form").hidden = !(r.found && r.is_admin); $("k-admin").hidden = !(r.found && !r.is_admin);
    });
  }
  $("k-elevate").addEventListener("click", function () {
    api("relaunch_for_keys").then(function (r) {
      if (r && r.ok && r.relaunched === true) { toast("Continuing as administrator..."); setTimeout(function () { api("close_app"); }, 1500); }
      else toast((r && r.message) || "The keys need administrator rights.");
    });
  });
  $("k-save").addEventListener("click", function () {
    if (!confirm("Save the keys and restart the Hub (about a minute)?")) return;
    api("keys_save", $("k-secret").value, $("k-pull").value).then(function (r) {
      $("k-secret").value = ""; $("k-pull").value = "";
      if (!r.ok) return fail(r);
      $("k-out").textContent = "Saved. The old file was kept as a backup next to it. " + (r.message ? r.message : (r.healthy ? "The Hub is running again." : "The Hub did not come back; start it from Services (ChicagoAccessHub)."));
      loadKeys();
    });
  });

  // In the real window the shell calls window.startScreen, which loads the state; only the mock page loads it itself.
  if (useMock) loadState();
})();

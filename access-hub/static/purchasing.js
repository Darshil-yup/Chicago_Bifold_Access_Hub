/* purchasing module */
(function () {
  var API = "/api/dashboard/purchasing";
  var $ = function (id) { return document.getElementById(id); };
  var st = { view: "docs", isort: "date", idesc: true, type: "", attn: "", page: 1, size: 200, sort: "date", desc: true, look: null, loaded: false, cur: null, form: null, lines: [], removed: [], busy: false,
             initial: "", seq: 0, opener: null, lineErrs: null, ro: false, linesBody: null, totalEl: null, msg: null };
  var GROUPS = [
    ["Document", [["doc_type_id", "Type", "types"], ["doc_no", "Number", "number"], ["doc_date", "Date", "date"], ["status", "Status", "status"],
                  ["required_date", "Required by", "date"], ["ref_po", "Reference PO"],
                  ["ref_doc1_type_id", "Reference 1 type", "types"], ["ref_doc1_no", "Reference 1 number"],
                  ["ref_doc2_type_id", "Reference 2 type", "types"], ["ref_doc2_no", "Reference 2 number"],
                  ["ref_doc3_type_id", "Reference 3 type", "types"], ["ref_doc3_no", "Reference 3 number"]]],
    ["Parties", [["vendor_id", "Vendor", "vendors"], ["project_id", "Job", "jobs"], ["billing_id", "Bill to", "billing"],
                 ["shipping_id", "Ship to", "shipping"], ["created_by_id", "Originator", "employees"],
                 ["submitted_by_id", "Submitted by", "employees"], ["submitted_date", "Submitted on", "date"],
                 ["approved_by_id", "Approved by", "employees"], ["approved_date", "Approved on", "date"]]],
    ["Terms", [["freight_terms_id", "Freight", "freight"], ["payment_terms_id", "Payment terms", "payment_terms"]]],
    ["Notes", [["notes", "Notes (printed)", "area"], ["notes_admin", "Admin notes (not printed)", "area"]]]
  ];
  var LISTS = { types: 1, vendors: 1, jobs: 1, billing: 1, shipping: 1, employees: 1, uoms: 1, freight: 1, payment_terms: 1 };
  var ENRICHED = { doc_type_id: "doc_type", vendor_id: "vendor", project_id: "job", billing_id: "billing", shipping_id: "shipping" };
  var LINE_KEYS = ["part_id", "size", "qty", "uom_id", "unit_price", "expected_date", "part_status", "notes_part"];
  var LINE_NUM = { part_id: 1, qty: 1, uom_id: 1, unit_price: 1 };
  var NUMBERED = { "1": true, "3": true };
  var timer;

  /* ---------- helpers ---------- */
  function el(tag, attrs, text) {
    var n = document.createElement(tag), k;
    for (k in (attrs || {})) if (Object.prototype.hasOwnProperty.call(attrs, k)) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = text;
    return n;
  }
  function api(method, url, body) {
    var opt = { method: method, credentials: "same-origin", headers: {} };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(url, opt).then(function (r) {
      return r.text().then(function (t) {
        var j = null;
        try { j = t ? JSON.parse(t) : null; } catch (e) { j = null; }
        if (!r.ok) throw { status: r.status, body: j };
        return j;
      });
    });
  }
  function has(v) { return v != null && String(v).trim() !== ""; }
  function sval(v) { return v == null ? "" : String(v); }
  function day(v) { return v ? String(v).slice(0, 10) : ""; }
  function stamp(t) { return t ? String(t).replace("T", " ").slice(0, 19) : ""; }
  function today() {
    var d = new Date();
    return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2);
  }
  function money(v) { return v == null || v === "" ? "" : (Number(v) < 0 ? "-$" : "$") + Math.abs(Number(v)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
  function errText(err, fallback) {
    var d = err && err.body && err.body.detail;
    if (d && typeof d === "object" && d.message) return d.message;
    if (typeof d === "string") return d;
    return fallback || "Something went wrong. Try again.";
  }
  function btn(label, cls, handler) {
    var b = el("button", { type: "button", "class": cls || "btn" }, label);
    if (handler) b.addEventListener("click", handler);
    return b;
  }
  function notice(msg) { var n = $("pu-notice"); n.textContent = msg || ""; n.hidden = !msg; }
  function dialog(title, message, buttons) {
    var d = $("pu-dialog"); d.textContent = "";
    d.appendChild(el("h3", {}, title));
    (Array.isArray(message) ? message : [message]).forEach(function (m) { d.appendChild(el("p", {}, m)); });
    var row = el("div", { "class": "pu-dlg-row" });
    buttons.forEach(function (b) { row.appendChild(btn(b[0], "btn", function () { d.close(); if (b[1]) b[1](); })); });
    d.appendChild(row); d.showModal();
  }

  /* ---------- lookups ---------- */
  function labelOf(list, x) {
    if (list === "jobs") return [x.name, x.customer, x.inquiry_no].filter(has).join(" - ");
    if (list === "billing" || list === "shipping") return [x.name, x.contact].filter(has).join(" - ");
    if (list === "freight" || list === "payment_terms") return [x.name, x.description].filter(has).join(" - ");
    return x.name || String(x.id);
  }
  function optionsFor(sel, list, val, known) {
    var items = (st.look && st.look[list]) || [];
    sel.appendChild(el("option", { value: "" }, ""));
    items.forEach(function (x) { sel.appendChild(el("option", { value: String(x.id) }, labelOf(list, x))); });
    // a stored id missing from the list gets its own option, so the form round-trips it instead of blanking it
    if (val !== "" && !items.some(function (x) { return String(x.id) === val; })) sel.appendChild(el("option", { value: val }, known || "(unknown)"));
    sel.value = val;
  }
  function statusSelect(sel, val) {
    sel.appendChild(el("option", { value: "" }, ""));
    sel.appendChild(el("option", { value: "Open" }, "Open"));
    sel.appendChild(el("option", { value: "Close" }, "Closed"));
    if (val !== "" && val !== "Open" && val !== "Close") sel.appendChild(el("option", { value: val }, val));
    sel.value = val;
  }
  function fillFilter(sel, list, label) {
    var keep = sel.value;
    sel.textContent = "";
    sel.appendChild(el("option", { value: "" }, label));
    ((st.look && st.look[list]) || []).forEach(function (x) { sel.appendChild(el("option", { value: String(x.id) }, labelOf(list, x))); });
    sel.value = keep;
  }
  function loadLookups() {
    return api("GET", API + "/lookups").then(function (l) {
      st.look = l;
      fillFilter($("pu-vendor"), "vendors", "All vendors");
      notice(l.synced_at ? "" : "The purchasing lists have not been copied from Access yet; they appear after the next refresh.");
    });
  }

  /* ---------- list ---------- */
  var FIELD_IDS = { number: "pu-f-number", vendor_q: "pu-f-vendor", job_q: "pu-f-job", ref: "pu-f-ref", notes: "pu-f-notes" };
  function filters() {
    var p = new URLSearchParams(), q = $("pu-search").value.trim();
    if (q) p.set("q", q);
    [["pu-vendor", "vendor_id"], ["pu-status", "status"], ["pu-from", "date_from"],
     ["pu-to", "date_to"]].forEach(function (m) { if ($(m[0]).value) p.set(m[1], $(m[0]).value); });
    if (st.type) p.set("doc_type_id", st.type);
    Object.keys(FIELD_IDS).forEach(function (k) { var v = $(FIELD_IDS[k]).value.trim(); if (v) p.set(k, v); });
    if ($("pu-received").checked) p.set("received", "true");
    if (st.attn) p.set("attention", st.attn);
    return p;
  }
  function qs() {
    var p = filters();
    p.set("sort", st.sort); p.set("desc", st.desc); p.set("page", st.page); p.set("page_size", st.size);
    return p.toString();
  }
  function markSort() {
    Array.prototype.forEach.call(document.querySelectorAll("#detail-purchasing th[data-sort]"), function (th) {
      var on = th.getAttribute("data-sort") === st.sort;
      th.setAttribute("aria-sort", on ? (st.desc ? "descending" : "ascending") : "none");
    });
  }
  function renderChips(counts) {
    var sel = $("pu-type"), cur = st.type;
    sel.textContent = "";
    sel.appendChild(el("option", { value: "" }, "All document types"));
    (counts || []).forEach(function (c) { if (c.doc_type_id != null) sel.appendChild(el("option", { value: String(c.doc_type_id) }, c.doc_type + " (" + c.count + ")")); });
    sel.value = cur;
    if (sel.value !== cur) sel.value = "";
  }
  /* needs attention: ready-made lists for what a document controller chases (counts follow the search, vendor, job and date boxes) */
  function loadAttention() {
    var p = new URLSearchParams(), q = $("pu-search").value.trim();
    if (q) p.set("q", q);
    [["pu-vendor", "vendor_id"], ["pu-from", "date_from"], ["pu-to", "date_to"]].forEach(function (m) { if ($(m[0]).value) p.set(m[1], $(m[0]).value); });
    if ($("pu-received").checked) p.set("received", "true");
    return api("GET", API + "/attention?" + p.toString()).then(function (r) {
      var box = $("pu-attn"), hint = "";
      box.textContent = "";
      box.appendChild(el("span", { "class": "pu-attn-l" }, "Needs attention:"));
      (r.items || []).forEach(function (a) {
        var on = st.attn === a.code, b = btn(a.label + " (" + a.count + ")", "pu-chip" + (on ? " active" : ""), function () { st.attn = on ? "" : a.code; reload(); });
        b.setAttribute("aria-pressed", on ? "true" : "false"); b.title = a.ready ? a.hint : "Counted after the next sync with Access.";
        if (!a.ready) b.disabled = true;
        if (on) hint = a.hint;
        box.appendChild(b);
      });
      if (hint) box.appendChild(el("span", { "class": "pu-attn-h" }, hint + " Click the chip again to clear."));
    }).catch(function () { $("pu-attn").textContent = ""; });
  }
  /* Item list: one row per purchase line across every document (T_PurchaseDocDetails with its document and part) */
  function loadItems() {
    var p = filters();
    ["ref", "notes", "attention"].forEach(function (k) { p.delete(k); });          // document-only boxes
    p.set("sort", st.isort); p.set("desc", st.idesc); p.set("page", st.page); p.set("page_size", st.size);
    return api("GET", API + "/items?" + p.toString()).then(function (r) {
      var body = $("pu-item-rows"), items = r.items || [], first = (r.page - 1) * r.page_size;
      body.textContent = "";
      items.forEach(function (d, i) {
        var tr = el("tr", { tabindex: "0", "data-id": String(d.doc_id) });
        if (d.received) tr.className = "pu-muted";
        tr.appendChild(el("td", { "class": "rs" }, String(first + i + 1)));
        [day(d.doc_date), d.doc_code, d.doc_no, d.vendor, d.job, d.cbf_part_no, d.part_description, d.size].forEach(function (v, k) {
          tr.appendChild(el("td", k === 1 ? { title: d.doc_code } : {}, v || ""));
        });
        tr.appendChild(el("td", { "class": "pu-num" }, d.qty == null ? "" : String(d.qty)));
        tr.appendChild(el("td", {}, d.uom || ""));
        tr.appendChild(el("td", { "class": "pu-num" }, Number(d.unit_price) === 0 ? "—" : money(d.unit_price)));
        tr.appendChild(el("td", { "class": "pu-num" }, Number(d.ext_price) === 0 ? "—" : money(d.ext_price)));
        tr.appendChild(el("td", {}, d.doc_status === "Close" ? "Closed" : d.doc_status || ""));
        tr.addEventListener("click", function () { openCard(d.doc_id, tr); });
        tr.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); openCard(d.doc_id, tr); } });
        body.appendChild(tr);
      });
      var from = items.length ? first + 1 : 0, to = first + items.length;
      $("pu-count").textContent = "Showing " + from + (items.length ? "-" + to : "") + " of " + r.total + " lines" + (r.total ? " · total " + money(r.sum) : "");
      $("pu-prev").disabled = r.page <= 1; $("pu-next").disabled = to >= r.total;
      $("pu-empty").hidden = items.length > 0; $("pu-empty").textContent = "No line items match these filters.";
      renderChips(r.counts);
      if (window.queueSticky) window.queueSticky();
    });
  }
  function setView(v) {
    st.view = v === "items" ? "items" : "docs"; st.page = 1;
    var items = st.view === "items";
    $("pu-docs-wrap").hidden = items; $("pu-items-wrap").hidden = !items; $("pu-attn").hidden = items;
    [["pu-view-docs", !items], ["pu-view-items", items]].forEach(function (m) {
      var b = $(m[0]); b.setAttribute("aria-pressed", m[1] ? "true" : "false"); b.classList.toggle("on", m[1]); b.classList.toggle("ghost", !m[1]);
    });
    reload();
  }
  // The Vendor and Status lists offer only what the search and the other filters still leave (each list ignores its own choice).
  function narrowFilters() {
    var seq = st.facetSeq = (st.facetSeq || 0) + 1;
    api("GET", API + "/facets?" + filters().toString()).then(function (f) {
      if (seq !== st.facetSeq || !st.look) return;
      var vendors = $("pu-vendor"), keep = vendors.value, ok = {};
      (f.vendor_ids || []).forEach(function (i) { ok[i] = 1; });
      vendors.textContent = "";
      vendors.appendChild(el("option", { value: "" }, "All vendors"));
      (st.look.vendors || []).forEach(function (x) { if (ok[x.id] || String(x.id) === keep) vendors.appendChild(el("option", { value: String(x.id) }, labelOf("vendors", x))); });
      vendors.value = keep;
      Array.prototype.forEach.call($("pu-status").options, function (o) {
        o.disabled = o.hidden = !!o.value && (f.statuses || []).indexOf(o.value) < 0 && o.value !== $("pu-status").value;
      });
    }).catch(function () { /* the lists just stay as they were */ });
  }
  function load() {
    if (st.view === "items") return loadItems();
    loadAttention();
    narrowFilters();
    return api("GET", API + "?" + qs()).then(function (r) {
      var body = $("pu-rows"), items = r.items || [], first = (r.page - 1) * r.page_size;
      body.textContent = "";
      items.forEach(function (d, i) {
        var tr = el("tr", { tabindex: "0", "data-id": String(d.id) });
        if (d.received) tr.className = "pu-muted";
        tr.appendChild(el("td", { "class": "rs" }, String(first + i + 1)));
        tr.appendChild(el("td", {}, day(d.doc_date)));
        tr.appendChild(el("td", { title: d.doc_type || "" }, d.doc_code || d.doc_type || ""));
        var no = el("td", {}, d.doc_no || "");
        if (d.received) no.appendChild(el("span", { "class": "pu-badge" }, "received"));
        tr.appendChild(no);
        [d.vendor, d.job, d.status === "Close" ? "Closed" : d.status, d.ref_text].forEach(function (v) { tr.appendChild(el("td", {}, v || "")); });
        tr.appendChild(el("td", { "class": "pu-num", title: d.files === 0 ? "No file attached" : "" }, d.files == null ? "" : d.files === 0 ? "—" : String(d.files)));
        tr.appendChild(el("td", { "class": "pu-num" }, String(d.line_count || 0)));
        tr.appendChild(el("td", { "class": "pu-num" }, Number(d.total) === 0 ? "—" : money(d.total)));   // most POs go out unpriced: a dash, not $0.00
        tr.addEventListener("click", function () { openCard(d.id, tr); });
        tr.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); openCard(d.id, tr); } });
        body.appendChild(tr);
      });
      var from = items.length ? first + 1 : 0, to = first + items.length;
      $("pu-count").textContent = "Showing " + from + (items.length ? "-" + to : "") + " of " + r.total;
      $("pu-prev").disabled = r.page <= 1; $("pu-next").disabled = to >= r.total;
      $("pu-empty").hidden = items.length > 0; $("pu-empty").textContent = "No documents match these filters.";
      renderChips(r.counts);
      if (window.queueSticky) window.queueSticky();
    });
  }
  function reload() {
    st.page = 1;
    load().catch(function (e) { $("pu-empty").hidden = false; $("pu-empty").textContent = errText(e, "Could not load documents."); });
  }

  /* ---------- card ---------- */
  function cardOpen() { return $("pu-modal-bg").classList.contains("open"); }
  function focusables() {
    return Array.prototype.filter.call($("pu-modal").querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])'),
      function (n) { return !n.disabled && !n.hidden && n.type !== "hidden" && n.offsetParent !== null; });
  }
  function closeCard() {
    $("pu-modal-bg").classList.remove("open"); st.seq += 1; st.form = null; st.initial = "";
    var o = st.opener; st.opener = null;
    if (!o || !o.isConnected) o = $("pu-add");
    o.focus();
  }
  function collect(form) { var out = {}; Object.keys(form).forEach(function (k) { out[k] = form[k].value; }); return out; }
  function collectLine(ln) { var out = {}; LINE_KEYS.forEach(function (k) { out[k] = ln.ctl[k].value; }); return out; }
  function snapshot() {
    return JSON.stringify({ h: st.form ? collect(st.form) : null, r: st.removed,
                            l: st.lines.map(function (ln) { return [ln.id || 0, ln.ctl ? collectLine(ln) : ln.cur]; }) });
  }
  function dirty() { return !!st.form && snapshot() !== st.initial; }
  function requestClose() {
    if (dirty()) dialog("Discard your changes?", "You have unsaved changes to this document.", [["Keep editing", null], ["Discard", closeCard]]);
    else closeCard();
  }
  function openCard(id, opener) {
    if (!cardOpen()) st.opener = opener || document.activeElement;
    var modal = $("pu-modal"), seq = st.seq = st.seq + 1;
    $("pu-modal-bg").classList.add("open"); st.form = null;
    modal.textContent = ""; modal.appendChild(el("p", { "class": "pu-loading", role: "status" }, id ? "Loading..." : "New document"));
    modal.focus();
    (id ? api("GET", API + "/" + id) : Promise.resolve({ status: "Open", doc_date: today(), lines: [] })).then(function (c) {
      if (seq !== st.seq) return;
      renderCard(c, null, null);
    }).catch(function (e) {
      if (seq !== st.seq) return;
      modal.textContent = ""; modal.appendChild(el("p", { role: "alert", "class": "pu-loading" }, errText(e, "Could not open the document.")));
      modal.appendChild(btn("Close", "btn", closeCard));
    });
  }
  function partLabel(x) { return [x.cbf_part_no, x.vendor_part_no, x.part_description].filter(has).join(" - ") || (x.part_id ? "Part " + x.part_id : ""); }
  function lineState(l, i) {
    var s = {};
    LINE_KEYS.forEach(function (k) { s[k] = k === "expected_date" ? day(l[k]) : sval(l[k]); });
    return { id: l.id || null, pos: i, start: s, cur: JSON.parse(JSON.stringify(s)), label: partLabel(l), uom: l.uom || "", ctl: null };
  }
  function box(title) { var b = el("section", { "class": "pu-box" }); b.appendChild(el("h4", {}, title)); return b; }
  function renderCard(c, errors, draft) {
    var modal = $("pu-modal"), form = {}, ro = !!c.read_only;
    modal.textContent = ""; st.form = null; st.cur = c;
    if (!draft) { st.lines = (c.lines || []).map(lineState); st.removed = []; }
    var head = el("div", { "class": "modal-head" }), h = el("h3", { id: "pu-title" }, c.doc_no || "New document");
    if (c.doc_type) h.appendChild(el("span", { "class": "schip synced" }, c.doc_type));
    if (c.status === "Close") h.appendChild(el("span", { "class": "schip discarded" }, "Closed"));
    if (ro) h.appendChild(el("span", { "class": "schip" }, "Received goods (read only)"));
    head.appendChild(h);
    var x = btn("Close", "btn modal-x", requestClose); x.setAttribute("aria-label", "Close"); x.textContent = "×"; head.appendChild(x);
    modal.appendChild(head);
    var body = el("div", { "class": "m-body m-body--card" });
    GROUPS.forEach(function (g) {
      var bx = box(g[0]), grid = el("div", { "class": "pu-grid" });
      g[1].forEach(function (f) { grid.appendChild(fieldEl(c, f, errors, draft, form, ro)); });
      bx.appendChild(grid); body.appendChild(bx);
    });
    body.appendChild(linesBox(errors, ro));
    if (c.id) body.appendChild(filesBox(c, ro));
    if (c.id) body.appendChild(chainBox(c));
    st.msg = el("p", { "class": "pu-msg", role: "status" }); body.appendChild(st.msg);
    var parts = [], by1 = has(c.created_by) ? " by " + c.created_by : "";
    if (c.date_created || by1) parts.push("Created" + (c.date_created ? " " + stamp(c.date_created) : "") + by1 + ".");
    if (c.date_modified) parts.push("Last changed " + stamp(c.date_modified) + ".");
    if (parts.length) body.appendChild(el("p", { "class": "pu-audit" }, parts.join(" ")));
    modal.appendChild(body);
    var foot = el("div", { "class": "m-foot" });
    if (c.id && !ro) foot.appendChild(btn("Delete", "btn ghost pu-danger", function () { askDelete(c); }));
    if (c.id && !ro) foot.appendChild(btn(c.status === "Close" ? "Reopen" : "Close document", "btn ghost", function () { setStatus(c, c.status === "Close" ? "Open" : "Close"); }));
    if (c.id) foot.appendChild(btn("PDF", "btn ghost", function () { makePdf(c); }));
    foot.appendChild(btn(ro ? "Close" : "Cancel", "btn ghost", requestClose));
    if (!ro) foot.appendChild(btn("Save", "btn", function () { save(c, false); }));
    modal.appendChild(foot);
    modal.setAttribute("aria-labelledby", "pu-title");
    st.form = form;
    if (!draft) st.initial = snapshot();        // after a failed save the card still differs from what Access holds
    var first = ro ? null : modal.querySelector(".m-body input, .m-body select, .m-body textarea");
    (first || focusables()[0] || modal).focus();
  }
  function fieldEl(c, f, errs, draft, form, ro) {
    var key = f[0], kind = f[2] || "text", id = "pu-f-" + key, wrap = el("div", { "class": "pu-field" + (kind === "area" ? " wide" : "") });
    var start = kind === "date" ? day(c[key]) : sval(c[key]), val = draft && draft[key] != null ? draft[key] : start, input;
    wrap.appendChild(el("label", { "for": id }, f[1]));
    if (LISTS[kind]) { input = el("select", { id: id, "class": "ctl" }); optionsFor(input, kind, val, c[ENRICHED[key]]); }
    else if (kind === "status") { input = el("select", { id: id, "class": "ctl" }); statusSelect(input, val); }
    else if (kind === "area") { input = el("textarea", { id: id, "class": "ctl", rows: "3" }); input.value = val; }
    else { input = el("input", { id: id, "class": "ctl", type: kind === "date" ? "date" : "text" }); input.value = val; }
    input.dataset.start = start; input.dataset.kind = kind;
    if (ro) input.disabled = true;
    form[key] = input;
    var errBox = el("div", { "class": "pu-err", id: "pu-e-" + key, role: "alert" }, errs && errs[key] ? errs[key] : "");
    if (kind === "number" && !ro) {
      var row = el("div", { "class": "pu-inline" }); row.appendChild(input);
      row.appendChild(btn("Next number", "btn sm ghost", function () { nextNumber(form, errBox); }));
      wrap.appendChild(row);
    } else wrap.appendChild(input);
    if (errs && errs[key]) input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", errBox.id);
    wrap.appendChild(errBox);
    return wrap;
  }
  function nextNumber(form, errBox) {
    var t = form.doc_type_id.value;
    errBox.textContent = "";
    if (!NUMBERED[t]) { errBox.textContent = "Only purchase orders and quote requests get an automatic number."; return; }
    function go() {
      api("GET", API + "/next-number?type_id=" + encodeURIComponent(t)).then(function (r) { form.doc_no.value = r.doc_no || ""; })
        .catch(function (e) { errBox.textContent = errText(e, "Could not make a number."); });
    }
    if (form.doc_no.value.trim()) dialog("Replace the number?", "This document already has a number. Replace it with the next one?", [["Replace", go], ["Keep it", null]]);
    else go();
  }

  /* ---------- lines ---------- */
  function linesBox(errs, ro) {
    var b = box("Lines"), wrap = el("div", { "class": "pu-lines-wrap" }), table = el("table", { "class": "dsheet pu-lines" });
    var thead = el("thead", {}), hr = el("tr", {});
    ["#", "Part", "Size", "Qty", "Unit", "Unit price", "Amount", "Expected", "Status", "Notes", ""].forEach(function (t) { hr.appendChild(el("th", {}, t)); });
    thead.appendChild(hr); table.appendChild(thead);
    st.linesBody = el("tbody", {}); table.appendChild(st.linesBody);
    wrap.appendChild(table); b.appendChild(wrap);
    st.totalEl = el("p", { "class": "pu-total", "aria-live": "polite" }); b.appendChild(st.totalEl);
    if (!ro) {
      var bar = el("div", { "class": "pu-lbar" }), lab = el("label", { "class": "pu-check" });
      st.sortChk = el("input", { type: "checkbox" }); st.sortChk.addEventListener("change", function () { if (st.sortChk.checked) sortLines(); });
      lab.appendChild(st.sortChk); lab.appendChild(document.createTextNode(" Keep lines sorted A-Z by part"));
      bar.appendChild(btn("Add line", "btn sm", addLine)); bar.appendChild(lab); b.appendChild(bar);
    }
    st.lineErrs = errs || null; st.ro = ro;
    renderLines();
    return b;
  }
  function renderLines() {
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    var body = st.linesBody;
    body.textContent = "";
    if (!st.lines.length) {
      var tr = el("tr", {}); tr.appendChild(el("td", { colspan: "11", "class": "pu-lbl" }, "No lines yet.")); body.appendChild(tr);
    }
    st.lines.forEach(function (ln, i) { body.appendChild(lineRow(ln, i)); });
    updateTotal();
  }
  function cellInput(type, val, label) { var n = el("input", { type: type, "class": "ctl", "aria-label": label }); n.value = val; return n; }
  function lineRow(ln, i) {
    var tr = el("tr", {}), c = ln.cur, ctl = ln.ctl = {}, errs = st.lineErrs || {}, n = i + 1;
    function cell(node, key, cls) {
      var td = el("td", cls ? { "class": cls } : {}), msg = errs["lines." + i + "." + key];
      td.appendChild(node);
      if (msg) {
        (key === "part_id" ? ln.partBtn : node).setAttribute("aria-invalid", "true");
        td.appendChild(el("div", { "class": "pu-err", role: "alert" }, msg));
      }
      tr.appendChild(td);
    }
    tr.appendChild(el("td", { "class": "rs" }, String(n)));
    ctl.part_id = el("input", { type: "hidden" }); ctl.part_id.value = c.part_id;
    ln.partBtn = btn(ln.label || (c.part_id ? "Part " + c.part_id : "Choose part"), "btn sm ghost pu-partbtn", function () { pickPart(ln); });
    ln.partBtn.setAttribute("aria-label", "Part for line " + n + ": " + ln.partBtn.textContent);
    var pc = el("div", {}); pc.appendChild(ctl.part_id); pc.appendChild(ln.partBtn); cell(pc, "part_id");
    ctl.size = cellInput("text", c.size, "Size, line " + n); cell(ctl.size, "size");
    ctl.qty = cellInput("number", c.qty, "Quantity, line " + n); ctl.qty.setAttribute("step", "1"); cell(ctl.qty, "qty", "pu-num");
    ctl.uom_id = el("select", { "class": "ctl", "aria-label": "Unit, line " + n }); optionsFor(ctl.uom_id, "uoms", c.uom_id, ln.uom); cell(ctl.uom_id, "uom_id");
    ctl.unit_price = cellInput("number", c.unit_price, "Unit price, line " + n); ctl.unit_price.setAttribute("step", "any");
    cell(ctl.unit_price, "unit_price", "pu-num");
    ln.ext = el("td", { "class": "pu-num" }); tr.appendChild(ln.ext);
    ctl.expected_date = cellInput("date", c.expected_date, "Expected date, line " + n); cell(ctl.expected_date, "expected_date");
    ctl.part_status = el("select", { "class": "ctl", "aria-label": "Status, line " + n }); statusSelect(ctl.part_status, c.part_status);
    cell(ctl.part_status, "part_status");
    ctl.notes_part = cellInput("text", c.notes_part, "Notes, line " + n); cell(ctl.notes_part, "notes_part");
    var acts = el("td", { "class": "pu-lineacts" });
    if (!st.ro) {
      var up = btn("Up", "btn sm ghost", function () { move(i, -1); }), down = btn("Down", "btn sm ghost", function () { move(i, 1); });
      up.setAttribute("aria-label", "Move line " + n + " up"); down.setAttribute("aria-label", "Move line " + n + " down");
      up.disabled = i === 0; down.disabled = i === st.lines.length - 1;
      var rm = btn("Remove", "btn sm ghost", function () { removeLine(i); }); rm.setAttribute("aria-label", "Remove line " + n);
      acts.appendChild(up); acts.appendChild(down); acts.appendChild(rm);
    }
    tr.appendChild(acts);
    [ctl.qty, ctl.unit_price].forEach(function (inp) { inp.addEventListener("input", function () { updateExt(ln); updateTotal(); }); });
    if (st.ro) { Object.keys(ctl).forEach(function (k) { ctl[k].disabled = true; }); ln.partBtn.disabled = true; }
    updateExt(ln);
    return tr;
  }
  function amount(ln) {
    var q = parseFloat(ln.ctl.qty.value), p = parseFloat(ln.ctl.unit_price.value);
    return isFinite(q) && isFinite(p) ? q * p : null;
  }
  function updateExt(ln) { var a = amount(ln); ln.ext.textContent = a == null ? "" : money(a); }
  function updateTotal() {
    var t = 0;
    st.lines.forEach(function (ln) { if (ln.ctl) t += amount(ln) || 0; });
    st.totalEl.textContent = "Total " + money(t);
  }
  function move(i, d) {
    var j = i + d, t;
    if (j < 0 || j >= st.lines.length) return;
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    t = st.lines[i]; st.lines[i] = st.lines[j]; st.lines[j] = t;
    st.lineErrs = null; renderLines();
  }
  // The tick sorts now and again at every Save, so the Item_No order stored in Access (and the PDF) is A-Z. Lines with no part yet stay last.
  function orderLines() {
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    st.lines.sort(function (x, y) {
      if (!x.label !== !y.label) return x.label ? -1 : 1;
      return String(x.label).localeCompare(String(y.label), undefined, { numeric: true, sensitivity: "base" });
    });
  }
  function sortLines() { if (st.busy) return; orderLines(); st.lineErrs = null; renderLines(); }
  function removeLine(i) { if (st.busy) return; if (st.lines[i].id) st.removed.push(st.lines[i].id); st.lines.splice(i, 1); st.lineErrs = null; renderLines(); }
  function addLine() {
    var blank = { part_id: "", size: "", qty: "", uom_id: "", unit_price: "", expected_date: "", part_status: "Open", notes_part: "" };
    st.lines.push({ id: null, pos: -1, start: blank, cur: JSON.parse(JSON.stringify(blank)), label: "", uom: "", ctl: null });
    renderLines();
    st.lines[st.lines.length - 1].partBtn.focus();
  }
  function setSelect(sel, id, label) {
    var v = String(id);
    if (!Array.prototype.some.call(sel.options, function (o) { return o.value === v; })) sel.appendChild(el("option", { value: v }, label || "(unknown)"));
    sel.value = v;
  }
  function setPart(ln, x) {
    ln.ctl.part_id.value = String(x.id); ln.label = partLabel(x); ln.partBtn.textContent = ln.label;
    if (x.price_uom_id) setSelect(ln.ctl.uom_id, x.price_uom_id, x.price_uom);
    if (x.purchase_price != null) ln.ctl.unit_price.value = String(x.purchase_price);
    updateExt(ln); updateTotal(); ln.partBtn.focus();
  }
  function pickPart(ln) {
    var d = $("pu-dialog"), t;
    d.textContent = "";
    d.appendChild(el("h3", {}, "Choose a part"));
    var q = el("input", { type: "search", "class": "ctl", placeholder: "Part no, vendor part no or description", "aria-label": "Search parts" });
    var note = el("p", { "class": "pu-lbl", role: "status" }), list = el("ul", { "class": "pu-pick" });
    function run() {
      var p = new URLSearchParams(), v = st.form && st.form.vendor_id ? st.form.vendor_id.value : "";
      if (q.value.trim()) p.set("q", q.value.trim());
      if (v) p.set("vendor_id", v);
      api("GET", API + "/parts?" + p.toString()).then(function (r) {
        list.textContent = "";
        note.textContent = v && !r.vendor_match ? "No parts of this vendor match; showing every vendor's." : "";
        (r.items || []).forEach(function (x) {
          var li = el("li", {});
          li.appendChild(btn(partLabel(x) + (x.vendor ? " (" + x.vendor + ")" : ""), "btn ghost pu-pick-btn", function () { d.close(); setPart(ln, x); }));
          list.appendChild(li);
        });
        if (!(r.items || []).length) list.appendChild(el("li", { "class": "pu-lbl" }, "No parts match."));
      }).catch(function (e) { note.textContent = errText(e, "Could not search parts."); });
    }
    q.addEventListener("input", function () { clearTimeout(t); t = setTimeout(run, 250); });
    d.appendChild(q); d.appendChild(note); d.appendChild(list);
    var row = el("div", { "class": "pu-dlg-row" }); row.appendChild(btn("Cancel", "btn", function () { d.close(); })); d.appendChild(row);
    d.showModal(); q.focus(); run();
  }

  /* ---------- attachments ---------- */
  /* ---------- order chain: every document of this purchase order, quote to invoice ---------- */
  function chainBox(c) {
    var b = box("Order chain"), msg = el("p", { "class": "pu-lbl", role: "status" }, "Loading...");
    b.appendChild(msg);
    function go(id) {
      if (id === c.id) return;
      if (dirty()) dialog("Discard your changes?", "You have unsaved changes to this document.", [["Keep editing", null], ["Discard", function () { openCard(id); }]]);
      else openCard(id);
    }
    api("GET", API + "/" + c.id + "/chain").then(function (r) {
      msg.remove();
      var shown = r.stages.filter(function (s) { return s.docs.length; });
      if (!shown.length) { b.appendChild(el("p", { "class": "pu-lbl" }, "No linked documents.")); return; }
      r.notes.forEach(function (n) { b.appendChild(el("p", { "class": "pu-cnote" }, n)); });
      var list = el("ol", { "class": "pu-chain" });
      shown.forEach(function (s) {
        var li = el("li", {}); li.appendChild(el("div", { "class": "pu-cstage" }, s.doc_type + (s.docs.length > 1 ? " (" + s.docs.length + ")" : "") + (s.total ? "  " + money(s.total) : "")));
        s.docs.forEach(function (d) {
          var line = [d.doc_no || "(no number)", day(d.doc_date), d.vendor, d.status === "Close" ? "Closed" : d.status, d.total ? money(d.total) : ""].filter(has).join("  ·  ");
          var row = d.id === c.id ? el("div", { "class": "pu-cdoc here", "aria-current": "true" }, line + "  (this document)") : btn(line, "pu-cdoc", function () { go(d.id); });
          li.appendChild(row);
        });
        list.appendChild(li);
      });
      b.appendChild(list);
    }).catch(function (e) { msg.textContent = errText(e, "Could not load the order chain."); });
    return b;
  }

  function filesBox(c, ro) {
    var b = box("Attachments"), msg = el("p", { "class": "pu-err", role: "status" }), list = el("ul", { "class": "pu-docs" });
    var input = el("input", { type: "file", multiple: "multiple", hidden: "hidden" });
    var drop = el("div", { "class": "pu-drop", tabindex: ro ? "-1" : "0", role: "button" }, ro ? "Receiving records are read only." : "Drop files here or choose files");
    var add = btn("Add", "btn sm", pick); add.disabled = ro;
    function pick() { if (!ro) { input.value = ""; input.click(); } }
    function render(items) {
      list.textContent = "";
      if (!items.length) list.appendChild(el("li", { "class": "pu-lbl" }, "No attachments."));
      items.forEach(function (f) {
        var li = el("li", {}), url = API + "/" + c.id + "/attachments/" + f.id + "/download";
        li.appendChild(el("span", { "class": "pu-docname" }, f.name + (f.size != null ? " (" + Math.max(1, Math.round(f.size / 1024)) + " KB)" : "")));
        var acts = el("span", { "class": "pu-docacts" });
        acts.appendChild(el("a", { "class": "btn sm ghost", href: url + "?inline=1", target: "_blank", rel: "noopener noreferrer" }, "View"));
        acts.appendChild(el("a", { "class": "btn sm ghost", href: url, download: f.name }, "Download"));
        if (!ro) acts.appendChild(btn("Delete", "btn sm ghost", function () {
          dialog("Delete " + f.name + "?", "This removes the file from the shared folder.", [["Cancel", null], ["Delete", function () {
            api("DELETE", API + "/" + c.id + "/attachments/" + f.id).then(refresh)
              .catch(function (e) { msg.textContent = errText(e, "Could not delete " + f.name + "."); });
          }]]);
        }));
        li.appendChild(acts); list.appendChild(li);
      });
    }
    function refresh() {
      return api("GET", API + "/" + c.id + "/attachments").then(function (r) { render(r.items || []); })
        .catch(function (e) { msg.textContent = errText(e, "Could not load the attachments."); });
    }
    function upload(files) {
      files = Array.prototype.slice.call(files || []);
      if (ro || !files.length) return;
      var errs = [];
      msg.textContent = "Uploading...";
      (function next() {
        if (!files.length) { msg.textContent = errs.join(" "); refresh(); return; }
        var f = files.shift(), fd = new FormData(); fd.append("file", f, f.name);
        fetch(API + "/" + c.id + "/attachments", { method: "POST", body: fd, credentials: "same-origin" }).then(function (r) {
          return r.ok ? null : r.json().then(function (j) { return errText({ body: j }, f.name + " was not saved."); }, function () { return f.name + " was not saved."; });
        }, function () { return f.name + ": the connection was lost."; }).then(function (err) { if (err) errs.push(err); next(); });
      })();
    }
    input.addEventListener("change", function () { upload(input.files); });
    drop.addEventListener("click", pick);
    drop.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
    ["dragenter", "dragover"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); if (!ro) drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { upload(e.dataTransfer && e.dataTransfer.files); });
    b.appendChild(drop); b.appendChild(add); b.appendChild(input); b.appendChild(msg); b.appendChild(list);
    refresh();
    return b;
  }

  /* ---------- saving ---------- */
  function typedHead(kind, raw) { raw = String(raw).trim(); if (raw === "") return null; return LISTS[kind] ? Number(raw) : raw; }
  function headPayload(c) {
    var values = {}, n = 0;
    Object.keys(st.form).forEach(function (k) {
      var inp = st.form[k], v = inp.value, was = inp.dataset.start;  // the field's own starting value, so an untouched field is never sent
      if (c.id ? v !== was : String(v).trim() !== "") { values[k] = typedHead(inp.dataset.kind, v); n += 1; }
    });
    return n ? values : null;
  }
  function typedLine(k, raw) { raw = String(raw).trim(); if (raw === "") return null; return LINE_NUM[k] ? Number(raw) : raw; }
  function linesPayload() {
    if (st.sortChk && st.sortChk.checked && !st.ro) orderLines();
    var out = [], changed = st.removed.length > 0;
    st.lines.forEach(function (ln, i) {
      var v = collectLine(ln), item = {};
      if (ln.id) {
        item.id = ln.id;
        LINE_KEYS.forEach(function (k) { if (v[k] !== ln.start[k]) { item[k] = typedLine(k, v[k]); changed = true; } });
        if (ln.pos !== i) changed = true;
      } else {
        LINE_KEYS.forEach(function (k) { if (String(v[k]).trim() !== "") item[k] = typedLine(k, v[k]); });
        changed = true;
      }
      out.push(item);
    });
    return changed ? out : null;
  }
  function setBusy(on) {      // one request at a time: a second click must not start a second save
    st.busy = on;
    var m = $("pu-modal");
    if (m) Array.prototype.forEach.call(m.querySelectorAll(".m-foot button, .pu-lines button, .pu-lines select"), function (b) { if (on) { b.dataset.was = b.disabled ? "1" : "0"; b.disabled = true; }
      else if (b.dataset.was) { b.disabled = b.dataset.was === "1"; delete b.dataset.was; } });
  }
  function save(c, force) {
    if (st.busy) return;
    var head = headPayload(c), lp = linesPayload(), draft = collect(st.form), saved = null;
    if (c.id && !head && !lp) { st.msg.textContent = "Nothing to save."; return; }
    st.msg.textContent = "Saving...";
    setBusy(true);
    var first = c.id ? (head ? api("PUT", API + "/" + c.id, { values: head, expected_modified: c.date_modified, force: !!force }) : Promise.resolve(null))
                     : api("POST", API, { values: head || {}, force: !!force });
    first.then(function (doc) {
      saved = doc;
      var cur = doc || c;
      if (!lp) return { doc: cur, lines: null };
      return api("PUT", API + "/" + cur.id + "/lines", { lines: lp, removed: st.removed.slice(), expected_modified: cur.date_modified }).then(function (r) { return { doc: r.doc, lines: r.lines }; });
    }).then(function (r) {
      renderCard(Object.assign({}, r.doc, { lines: r.lines || c.lines || [], attachments_count: c.attachments_count || 0, read_only: false }), null, null);
      st.msg.textContent = "Saved.";
      load().catch(function () {});
    }).catch(function (e) {
      var d = (e && e.body && e.body.detail) || {}, base = saved ? Object.assign({}, saved, { lines: c.lines || [] }) : c;
      if (e.status === 409 && d.code === "duplicate_doc_number") {
        var m = d.matches || [];
        dialog("This number is already used", m.map(function (x) { return (x.doc_no || "") + " (document " + x.id + ")"; }).concat(["Save it anyway?"]),
          [["Save anyway", function () { save(base, true); }], ["Back", null]]);
      } else if (e.status === 409 && d.code === "conflict") {
        dialog("Changed by someone else", d.message || "This document was changed. Reload it and try again.", [["Reload", function () { openCard(base.id); }]]);
      } else if (e.status === 422 && d.fields) {
        renderCard(base, d.fields, draft);
        st.msg.textContent = "Fix the highlighted fields.";
      } else {
        if (saved) renderCard(base, null, draft);
        dialog("Not saved", errText(e), [["OK", null]]);
      }
    }).then(function () { setBusy(false); });
  }
  function setStatus(c, status) {
    if (dirty()) { dialog("Save first", "Save or discard your changes before closing or reopening the document.", [["OK", null]]); return; }
    if (st.busy) return;
    setBusy(true);
    api("PUT", API + "/" + c.id, { values: { status: status }, expected_modified: c.date_modified }).then(function (r) {
      renderCard(Object.assign({}, r, { lines: c.lines || [], attachments_count: c.attachments_count || 0, read_only: false }), null, null);
      load().catch(function () {});
    }).catch(function (e) { dialog("Not saved", errText(e), [["OK", null]]); }).then(function () { setBusy(false); });
  }
  function askDelete(c) {
    api("GET", API + "/" + c.id + "/references").then(function (r) {
      var refs = r.refs || [];
      if (refs.length) {
        dialog("Cannot delete", ["This document is still in use:"].concat(refs.map(function (x) { return x.where; }))
          .concat(["Close it instead, or remove these first."]), [["OK", null]]);
      } else {
        dialog("Delete permanently?", "Delete " + (c.doc_no || "this document") + " permanently? This cannot be undone.", [["Cancel", null], ["Delete", function () {
          if (st.busy) return;
          setBusy(true);
          api("DELETE", API + "/" + c.id).then(function () { st.form = null; closeCard(); load().catch(function () {}); })
            .catch(function (e) { dialog("Not deleted", errText(e), [["OK", null]]); }).then(function () { setBusy(false); });
        }]]);
      }
    }).catch(function (e) { dialog("Could not check", errText(e), [["OK", null]]); });
  }
  function makePdf(c) {
    if (dirty()) { dialog("Save first", "Save your changes before making the PDF.", [["OK", null]]); return; }
    st.msg.textContent = "Making the PDF...";
    fetch(API + "/" + c.id + "/pdf", { method: "POST", credentials: "same-origin" }).then(function (r) {
      if (!r.ok) return r.json().then(function (j) { throw { status: r.status, body: j }; }, function () { throw { status: r.status, body: null }; });
      var savedTo = r.headers.get("X-Saved-To"), bad = r.headers.get("X-Save-Error");
      return r.blob().then(function (b) {
        st.msg.textContent = savedTo ? "PDF saved to " + decodeURIComponent(savedTo) + "."
          : "The PDF opened but was not saved to the vendor folder: " + decodeURIComponent(bad || "unknown error") + ".";
        showPdf(c, URL.createObjectURL(b));
      });
    }).catch(function (e) {
      st.msg.textContent = "";
      dialog("No PDF", errText(e, "Could not make the PDF."), [["OK", null]]);
    });
  }
  // The document in a frame on top of the card, with Open in new window and Email in its corner.
  function showPdf(c, url) {
    var d = $("pu-pdfview"); d.textContent = "";
    var head = el("div", { "class": "pu-pdf-head" }), tools = el("div", { "class": "pu-pdf-tools" });
    head.appendChild(el("h3", { id: "pu-pdf-title" }, (c.doc_type || "Document") + " " + (c.doc_no || "")));
    tools.appendChild(btn("Open in new window", "btn sm ghost", function () { window.open(url, "_blank"); }));
    tools.appendChild(btn("Email", "btn sm", function () { askEmail(c); }));
    tools.appendChild(btn("Close", "btn sm ghost", function () { d.close(); }));
    head.appendChild(tools); d.appendChild(head);
    d.appendChild(el("iframe", { "class": "pu-pdf-frame", src: url, title: "Document PDF" }));
    d.addEventListener("close", function () { URL.revokeObjectURL(url); }, { once: true });
    d.showModal();
  }
  // Small card with the contact linked to the document; Send mails the PDF to that contact's address.
  function askEmail(c) {
    api("GET", API + "/" + c.id + "/contact").then(function (k) {
      var rows = [["Company", k.company], ["Contact", k.name], ["Email", k.email], ["Phone", k.phone]].filter(function (r) { return r[1]; });
      var d = $("pu-dialog"); d.textContent = "";
      d.appendChild(el("h3", {}, "Email this document"));
      var dl = el("dl", { "class": "pu-contact" });
      rows.forEach(function (r) { dl.appendChild(el("dt", {}, r[0])); dl.appendChild(el("dd", {}, r[1])); });
      d.appendChild(dl);
      var label = [c.doc_type, c.doc_no].filter(Boolean).join(" ");
      var tick = el("input", { type: "checkbox", id: "pu-mail-edit" }), box = el("div", { "class": "pu-mail-edit" });
      var subj = el("input", { type: "text", id: "pu-mail-subject", maxlength: "200", "aria-label": "Subject", "class": "ctl" });
      var text = el("textarea", { id: "pu-mail-body", rows: "6", maxlength: "5000", "aria-label": "Message", "class": "ctl" });
      subj.value = (label + (k.company ? " - " + k.company : "")).trim();
      text.value = "Hello" + (k.name ? " " + k.name : "") + ",\n\nPlease find " + label + " attached.\n\nChicago BiFold";
      box.hidden = true; box.appendChild(subj); box.appendChild(text);
      tick.addEventListener("change", function () { box.hidden = !tick.checked; if (tick.checked) subj.focus(); });
      var tl = el("label", { "class": "pu-check" }); tl.appendChild(tick); tl.appendChild(document.createTextNode(" Edit the message first"));
      d.appendChild(tl); d.appendChild(box);
      var msg = el("p", { "class": "pu-err", role: "status" }), row = el("div", { "class": "pu-dlg-row" });
      d.appendChild(msg); d.appendChild(row);
      row.appendChild(btn("Cancel", "btn ghost", function () { d.close(); }));
      var draft = btn("Open in Outlook", "btn", function () {
        draft.disabled = true; msg.textContent = "Preparing the draft...";
        fetch(API + "/" + c.id + "/outlook-draft", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(tick.checked ? { subject: subj.value, body: text.value } : {}) }).then(function (r) {
          if (!r.ok) return r.json().then(function (j) { throw new Error((j.detail && j.detail.message) || "Could not make the draft."); });
          var name = ((r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/) || [])[1] || "draft.eml";
          return r.blob().then(function (b) {
            var u = URL.createObjectURL(b), a = el("a", { href: u, download: name });
            document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(u); }, 5000);
            msg.textContent = "Open the downloaded file " + name + " to get the Outlook draft (nothing has been sent).";
          });
        }).catch(function (e) { msg.textContent = e.message || "Could not make the draft."; }).then(function () { draft.disabled = !k.email; });
      });
      row.appendChild(draft);
      if (!k.email) { draft.disabled = true; msg.textContent = "This contact has no email address. Add one on the Contacts page first."; }
      d.showModal();
    }).catch(function (e) { dialog("No contact", errText(e, "Could not find the contact."), [["OK", null]]); });
  }

  /* ---------- wiring ---------- */
  (function () {
    var bg = $("pu-modal-bg"), modal = $("pu-modal");
    modal.setAttribute("role", "dialog"); modal.setAttribute("aria-modal", "true"); modal.setAttribute("aria-labelledby", "pu-title");
    bg.addEventListener("click", function (e) { if (e.target === bg) requestClose(); });
    document.addEventListener("keydown", function (e) {
      if (!cardOpen() || $("pu-dialog").open || $("pu-pdfview").open) return;
      if (e.key === "Escape") { e.preventDefault(); requestClose(); return; }
      if (e.key !== "Tab") return;
      var f = focusables(); if (!f.length) return;
      var inside = modal.contains(document.activeElement);
      if (e.shiftKey && (!inside || document.activeElement === f[0])) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (!inside || document.activeElement === f[f.length - 1])) { e.preventDefault(); f[0].focus(); }
    });
  })();
  $("pu-search").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(reload, 250); });
  function syncFields() {
    var n = Object.keys(FIELD_IDS).filter(function (k) { return $(FIELD_IDS[k]).value.trim() !== ""; }).length;
    $("pu-fields-toggle").textContent = n ? "Search by field (" + n + ")" : "Search by field";
    $("pu-f-clear").disabled = !n;
  }
  function setFieldsOpen(open) {
    $("pu-fields").hidden = !open; $("pu-fields-toggle").setAttribute("aria-expanded", open ? "true" : "false");
    try { localStorage.setItem("hubPurchasingFields", open ? "1" : "0"); } catch (e) { /* private mode */ }
    if (window.queueSticky) window.queueSticky();
  }
  Object.keys(FIELD_IDS).forEach(function (k) {
    $(FIELD_IDS[k]).addEventListener("input", function () { syncFields(); clearTimeout(timer); timer = setTimeout(reload, 250); });
  });
  $("pu-f-clear").addEventListener("click", function () {
    Object.keys(FIELD_IDS).forEach(function (k) { $(FIELD_IDS[k]).value = ""; });
    clearTimeout(timer); syncFields(); reload(); $(FIELD_IDS.number).focus();
  });
  $("pu-fields-toggle").addEventListener("click", function () { setFieldsOpen($("pu-fields").hidden); });
  var savedFields = "1";
  try { savedFields = localStorage.getItem("hubPurchasingFields") || "1"; } catch (e) { /* private mode */ }
  setFieldsOpen(savedFields !== "0"); syncFields();
  ["pu-vendor", "pu-status", "pu-from", "pu-to", "pu-received"].forEach(function (id) { $(id).addEventListener("change", reload); });
  $("pu-type").addEventListener("change", function () { st.type = $("pu-type").value; reload(); });
  $("pu-prev").addEventListener("click", function () { st.page -= 1; load(); });
  $("pu-next").addEventListener("click", function () { st.page += 1; load(); });
  $("pu-add").addEventListener("click", function () { openCard(null, $("pu-add")); });
  $("pu-view-docs").addEventListener("click", function () { if (st.view !== "docs") setView("docs"); });
  $("pu-view-items").addEventListener("click", function () { if (st.view !== "items") setView("items"); });
  Array.prototype.forEach.call(document.querySelectorAll("#pu-items-wrap th[data-isort]"), function (th) {
    th.addEventListener("click", function () {
      var k = th.getAttribute("data-isort"); st.idesc = st.isort === k ? !st.idesc : k === "date"; st.isort = k; st.page = 1; load();
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll("#detail-purchasing th[data-sort]"), function (th) {
    th.addEventListener("click", function () {
      var k = th.getAttribute("data-sort"); st.desc = st.sort === k ? !st.desc : k === "date"; st.sort = k; st.page = 1; markSort(); load();
    });
  });
  if (window.exportWire) {
    window.exportWire("pu-export", function (fmt) {
      var p = filters();
      if (st.view === "items") { ["ref", "notes", "attention"].forEach(function (k) { p.delete(k); }); }
      return API + (st.view === "items" ? "/items/export?format=" : "/export?format=") + encodeURIComponent(fmt) + "&" + p.toString();
    });
  }
  markSort();
  function show() {
    if (st.loaded) { reload(); return; }
    st.loaded = true;
    loadLookups().then(load).catch(function (e) {
      st.loaded = false; $("pu-empty").hidden = false; $("pu-empty").textContent = "Could not load documents: " + errText(e, "the Hub did not answer.");
    });
  }
  // Other pages (the Parts duplicates list) open a purchase document: go to Purchasing, then show that document's card.
  window.hubOpenPurchase = function (id) { if (location.hash !== "#purchasing") location.hash = "#purchasing"; else show(); openCard(id, null); };
  window.addEventListener("hashchange", function () { if (location.hash === "#purchasing") show(); });
  if (location.hash === "#purchasing") show();
})();
/* end purchasing module */

/* invoice module */
(function () {
  var API = "/api/dashboard/invoices";
  var M = window.InvoiceMath;
  var $ = function (id) { return document.getElementById(id); };
  var st = { type: "", page: 1, size: 200, sort: "date", desc: true, look: null, loaded: false, cur: null, form: null, lines: [], removed: [],
             busy: false, initial: "", seq: 0, opener: null, lineErrs: null, ro: false, linesBody: null, totalsEl: null, msg: null };
  /* The types, statuses and status changes come from Access (T_Invoice_Types, T_Invoice_Statuses, T_Invoice_StatusFlow) through /lookups; these are what
     shows until they arrive. A type's role says how it is worked out (Deposit, Final, Invoice, Quote); a status's role says what it does (Pending, Paid Partial, Paid in Full, Void). */
  var CAT = { types: [["Deposit", "Deposit"], ["Final", "Final"], ["Invoice", "Invoice"], ["Quote", "Quote"]],
              statuses: [["Pending", "Pending"], ["Paid Partial", "Paid Partial"], ["Paid in Full", "Paid in Full"], ["Void", "Void"]],
              flow: { "Pending": ["Paid Partial", "Paid in Full", "Void"], "Paid Partial": ["Pending", "Paid in Full", "Void"], "Paid in Full": ["Pending", "Paid Partial"], "Void": [] } };
  function setCatalog(c) {
    if (!c) return;
    if (c.types && c.types.length) CAT.types = c.types.map(function (t) { return [t.name, t.behaves_as]; });
    if (c.statuses && c.statuses.length) CAT.statuses = c.statuses.map(function (s) { return [s.name, s.role]; });
    if (c.flow) CAT.flow = c.flow;
    var sel = $("iv-status");                    // the status filter lists the statuses of T_Invoice_Statuses
    if (sel) { var keep = sel.value; sel.textContent = ""; sel.appendChild(el("option", { value: "" }, "All statuses"));
               CAT.statuses.forEach(function (s) { sel.appendChild(el("option", { value: s[0] }, s[0])); }); sel.value = keep; }
  }
  function roleIn(list, name) { var n = String(name || "").trim().toLowerCase(), r = list.filter(function (x) { return x[0].toLowerCase() === n; })[0]; return r ? r[1] : ""; }
  function nameFor(list, role) { var r = list.filter(function (x) { return x[1] === role; })[0]; return r ? r[0] : role; }
  function typeRole(name) { return roleIn(CAT.types, name); }
  function statusRole(name) { return roleIn(CAT.statuses, name || nameFor(CAT.statuses, "Pending")); }
  function typeNames() { return CAT.types.map(function (t) { return t[0]; }); }
  function flowFrom(status) { return CAT.flow[status] || []; }
  function calcSettings() {            // what invoice_math needs: the settings plus how each type is worked out
    var s = {}, look = st.look && st.look.settings || {};
    Object.keys(look).forEach(function (k) { s[k] = look[k]; });
    s.roles = {}; CAT.types.forEach(function (t) { s.roles[t[0].toLowerCase()] = t[1]; });
    return s;
  }
  var GROUPS = [
    ["Invoice", [["invoice_type", "Type", "type"], ["invoice_no", "Invoice number", "number"], ["invoice_date", "Invoice date", "date"],
                 ["status", "Status", "status"], ["ship_via", "Ship via", "ship_vias"], ["freight_terms", "Freight terms", "ship_terms"],
                 ["product_type", "Product type", "product_types"]]],
    ["Customer and job", [["inquiry_id", "Job", "jobs"], ["bill_to_id", "Bill to", "contacts"], ["ship_to_id", "Ship to (blank = bill to)", "contacts"],
                          ["attention", "Attention"], ["customer_po", "Customer PO"], ["project_line1", "Project (line 1)"],
                          ["project_line2", "Project (line 2)"], ["project_line3", "Project (line 3)"]]],
    ["Terms and payment", [["payment_terms", "Payment terms", "payment_terms"], ["validity", "Validity (e.g. 15 Days)"], ["expiry_date", "Expiry date", "date"],
                           ["allowed_payment_methods", "Allowed payment methods", "multi"], ["used_payment_method", "Used payment method", "payment_methods"],
                           ["qb_invoice_no", "QuickBooks invoice no."], ["qb_invoice_date", "QuickBooks invoice date", "date"],
                           ["auto_reminder", "Send automatic reminder", "flag"]]],
    ["Shipping", [["shipping_agent", "Shipping agent"], ["shipping_company", "Trucking company"], ["shipping_quote", "Quoted freight", "money"],
                  ["ship_date", "Ship date", "date"], ["bol_no", "BOL no."], ["tracking_no", "Tracking no."]]],
    ["Project specification (printed on the Install Cover)", [["spec_configuration", "Configuration"], ["spec_finish", "Finish"], ["spec_frame", "Frame type"],
                  ["spec_panel", "Panel type"], ["spec_sill", "Sill type"], ["spec_glass", "Glass type"], ["installed_by", "Installed by"]]],
    ["Notes", [["notes", "Notes (printed)", "area"]]],
    ["Amounts", [["freight_cost", "Freight cost", "money"], ["freight_markup", "Freight mark-up %", "money"], ["tax_state", "State tax %", "money"],
                 ["tax_county", "County tax %", "money"], ["tax_district", "District tax %", "money"],
                 ["tax_amount", "Sales tax amount (blank = worked out from the rates)", "money"], ["deposit_percent", "Deposit % (blank = 50)", "money", "deposit"],
                 ["non_taxable", "Non-taxable amount", "money"], ["previous_payments", "Previous payments", "money", "final"],
                 ["cc_percent", "Card fee %", "money", "card"], ["cc_fixed", "Card fixed fee", "money", "card"]]]
  ];
  var LISTS = { jobs: 1, contacts: 1 };
  var PICKS = { ship_vias: 1, ship_terms: 1, product_types: 1, payment_methods: 1, payment_terms: 1 };   /* a typed box with suggestions: a value not in the list is still allowed */
  var ENRICHED = { inquiry_id: "job", bill_to_id: "customer", ship_to_id: "ship_to" };
  var LINE_KEYS = ["qty", "description", "unit_price", "notes"];
  var LINE_NUM = { qty: 1, unit_price: 1 };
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
  function money(v) { return v == null || v === "" ? "" : M.format(M.lineAmount(null, v)); }   // dollars -> "$1,234.56" (half-up cents)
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
  function notice(msg) { var n = $("iv-notice"); n.textContent = msg || ""; n.hidden = !msg; }
  function dialog(title, message, buttons) {
    var d = $("iv-dialog"); d.textContent = ""; d.className = "";
    d.appendChild(el("h3", {}, title));
    (Array.isArray(message) ? message : [message]).forEach(function (m) { d.appendChild(el("p", {}, m)); });
    var row = el("div", { "class": "iv-dlg-row" });
    buttons.forEach(function (b) { row.appendChild(btn(b[0], "btn", function () { d.close(); if (b[1]) b[1](); })); });
    d.appendChild(row); d.showModal();
  }
  function unknownText(u) {      // saved invoices that use a type or status the Access lists no longer have
    var a = ((u && u.types) || []).map(function (n) { return n + " (type)"; }).concat(((u && u.statuses) || []).map(function (n) { return n + " (status)"; }));
    return a.length ? "Some invoices still use names that are not in the Access lists: " + a.join(", ") + ". They keep working as before; change the same word on those invoices to match." : "";
  }
  function missingText(missing) {
    return missing && missing.length ? "The invoice tables are not in the Access database yet (" + missing.join(", ") +
      "). Run add_invoice_tables_to_access.py on the back end (see the Invoice Tables README); until then invoices cannot be saved." : "";
  }

  /* ---------- lookups ---------- */
  function labelOf(list, x) {
    if (list === "jobs") return [x.name, x.customer, x.inquiry_no].filter(has).join(" - ");
    if (list === "contacts") return [x.name, x.contact, x.place].filter(has).join(" - ");
    return x.name || String(x.id);
  }
  function pickList(kind) {                   // the company's own freight terms (FOBO ...) come first, then the short list
    var look = st.look || {}, own = kind === "ship_terms" ? look.freight_terms || [] : [], seen = {};
    return own.concat(look[kind] || []).filter(function (o) { return seen[o.name] ? false : (seen[o.name] = true); });
  }
  function optionsFor(sel, list, val, known) {
    var items = (st.look && st.look[list]) || [];
    sel.appendChild(el("option", { value: "" }, ""));
    items.forEach(function (x) { sel.appendChild(el("option", { value: String(x.id) }, labelOf(list, x))); });
    // a stored id missing from the list gets its own option, so the form round-trips it instead of blanking it
    if (val !== "" && !items.some(function (x) { return String(x.id) === val; })) sel.appendChild(el("option", { value: val }, known || "(unknown)"));
    sel.value = val;
  }
  function choices(sel, values, val) {         // type and status always have a value: no blank option
    values.forEach(function (v) { sel.appendChild(el("option", { value: v }, v)); });
    if (val !== "" && values.indexOf(val) < 0) sel.appendChild(el("option", { value: val }, val));
    sel.value = val;
  }
  function loadLookups() {
    return api("GET", API + "/lookups").then(function (l) {
      st.look = l; st.owner = !!l.is_owner;
      setCatalog(l.catalog);
      HELP = l.help || HELP;
      notice(missingText(l.missing) || unknownText(l.unknown_names) || (l.synced_at ? "" : "The invoice lists have not been copied from Access yet; they appear after the next refresh."));
    });
  }

  /* ---------- list ---------- */
  var FIELD_IDS = { number: "iv-f-number", customer_q: "iv-f-customer", job_q: "iv-f-job", notes: "iv-f-notes-q" };       // not iv-f-notes: the card's Notes field has that id
  function filters() {
    var p = new URLSearchParams(), q = $("iv-search").value.trim();
    if (q) p.set("q", q);
    [["iv-status", "status"], ["iv-from", "date_from"], ["iv-to", "date_to"]].forEach(function (m) { if ($(m[0]).value) p.set(m[1], $(m[0]).value); });
    if (st.type) p.set("invoice_type", st.type);
    Object.keys(FIELD_IDS).forEach(function (k) { var v = $(FIELD_IDS[k]).value.trim(); if (v) p.set(k, v); });
    return p;
  }
  function qs() {
    var p = filters();
    p.set("sort", st.sort); p.set("desc", st.desc); p.set("page", st.page); p.set("page_size", st.size);
    return p.toString();
  }
  function markSort() {
    Array.prototype.forEach.call(document.querySelectorAll("#detail-invoices th[data-sort]"), function (th) {
      var on = th.getAttribute("data-sort") === st.sort;
      th.setAttribute("aria-sort", on ? (st.desc ? "descending" : "ascending") : "none");
    });
  }
  function renderChips(counts) {
    var box = $("iv-chips"), cur = st.type;
    box.textContent = "";
    (counts || []).forEach(function (c) {
      var on = c.invoice_type === cur;
      var b = btn(c.invoice_type + " (" + c.count + ")", "iv-chip" + (on ? " active" : ""), function () { st.type = on ? "" : c.invoice_type; reload(); });
      b.setAttribute("aria-pressed", on ? "true" : "false");
      box.appendChild(b);
    });
  }
  function dash(v) { return Number(v) === 0 ? "—" : money(v); }   // a zero amount in the list is a dash, not $0.00
  // The Status list offers only the statuses the search and the other filters still leave (its own choice always stays).
  var facetSeq = 0;
  function narrowFilters() {
    var seq = ++facetSeq, p = new URLSearchParams(qs());
    ["sort", "desc", "page", "page_size"].forEach(function (k) { p.delete(k); });
    api("GET", API + "/facets?" + p.toString()).then(function (f) {
      if (seq !== facetSeq) return;
      Array.prototype.forEach.call($("iv-status").options, function (o) {
        o.disabled = o.hidden = !!o.value && (f.statuses || []).indexOf(o.value) < 0 && o.value !== $("iv-status").value;
      });
    }).catch(function () { /* the list just stays as it was */ });
  }
  function isOpen(status) { var r = statusRole(status); return r === "Pending" || r === "Paid Partial"; }
  /* ---------- the views: the invoice list, the payments log and the filed documents ---------- */
  var VIEWS = ["invoices", "payments", "documents"];
  function setView(v) {
    st.view = v;
    VIEWS.forEach(function (n) {
      $("iv-view-" + n).hidden = n !== v; $("iv-tab-" + n).setAttribute("aria-selected", n === v ? "true" : "false");
    });
    $("iv-chips").hidden = v !== "invoices";
    load().catch(function () {});
  }
  function loadPayments() {
    return api("GET", API + "/payments-log?" + filters().toString()).then(function (r) {
      var body = $("iv-pay-rows"), items = r.items || [];
      body.textContent = "";
      items.forEach(function (d) {
        var tr = el("tr", { tabindex: "0", "data-id": String(d.id) });
        [day(d.paid_on), d.invoice_no, d.customer, [d.job, d.job_no].filter(has).join(" - ")].forEach(function (v) { tr.appendChild(el("td", {}, v || "")); });
        tr.appendChild(el("td", { "class": "iv-num" }, dash(d.total_due)));
        tr.appendChild(el("td", { "class": "iv-num" }, d.paid == null ? "" : dash(d.paid)));
        tr.appendChild(el("td", {}, d.method || ""));
        tr.appendChild(el("td", d.log_status === "Open" ? { "class": "iv-open" } : {}, d.log_status || ""));
        tr.appendChild(el("td", { "class": "iv-num" }, d.days_open === "" || d.days_open == null ? "" : String(d.days_open)));
        tr.addEventListener("click", function () { openCard(d.id, tr); });
        tr.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); openCard(d.id, tr); } });
        body.appendChild(tr);
      });
      var more = $("iv-pay-more"); more.hidden = !(r.matched > items.length);
      more.textContent = r.matched > items.length ? "Showing the newest " + items.length + " of " + r.matched + " invoices. Narrow the filters (a date range or a customer) to see the rest." : "";
      $("iv-pay-empty").hidden = items.length > 0; $("iv-pay-empty").textContent = "No payments match these filters.";
    }).catch(function (e) { $("iv-pay-rows").textContent = ""; $("iv-pay-empty").hidden = false; $("iv-pay-empty").textContent = errText(e, "The payments could not be listed."); });
  }
  function loadDocuments() {
    return api("GET", API + "/documents?q=" + encodeURIComponent($("iv-search").value.trim())).then(function (r) {
      var body = $("iv-doc-rows"), items = r.items || [];
      body.textContent = "";
      items.forEach(function (d) {
        var tr = el("tr", {}), a = el("a", { href: API + "/documents/file?path=" + encodeURIComponent(d.path), target: "_blank", rel: "noopener" }, d.file), td = el("td", {});
        td.appendChild(a);
        [day(String(d.modified).slice(0, 10)), d.customer, d.invoice_no, d.kind, d.revision ? "Rev " + d.revision : ""].forEach(function (v) { tr.appendChild(el("td", {}, v || "")); });
        tr.appendChild(td); body.appendChild(tr);
      });
      $("iv-doc-empty").hidden = items.length > 0;
    }).catch(function (e) { $("iv-doc-rows").textContent = ""; $("iv-doc-empty").hidden = false; $("iv-doc-empty").textContent = errText(e, "The documents could not be listed."); });
  }
  function load() {
    if (st.view === "payments") return loadPayments();
    if (st.view === "documents") return loadDocuments();
    narrowFilters();
    return api("GET", API + "?" + qs()).then(function (r) {
      var body = $("iv-rows"), items = r.items || [], first = (r.page - 1) * r.page_size;
      body.textContent = "";
      items.forEach(function (d, i) {
        var tr = el("tr", { tabindex: "0", "data-id": String(d.id) });
        if (statusRole(d.status) === "Void") tr.className = "iv-muted";
        tr.appendChild(el("td", { "class": "rs" }, String(first + i + 1)));
        [day(d.invoice_date), d.invoice_type, d.invoice_no, d.customer, [d.job, d.job_no].filter(has).join(" - "), d.status].forEach(function (v) {
          // an open invoice (not Paid, not Void) shows its status in red, as the meeting asked; the word is still there for those who cannot see colour
          tr.appendChild(el("td", v && v === d.status && isOpen(v) && typeRole(d.invoice_type) !== "Quote" ? { "class": "iv-open" } : {}, v || ""));
        });
        tr.appendChild(el("td", { "class": "iv-num" }, dash(d.total_due)));
        tr.appendChild(el("td", { "class": "iv-num" }, dash(d.balance)));
        tr.addEventListener("click", function () { openCard(d.id, tr); });
        tr.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); openCard(d.id, tr); } });
        body.appendChild(tr);
      });
      var from = items.length ? first + 1 : 0, to = first + items.length;
      $("iv-count").textContent = "Showing " + from + (items.length ? "-" + to : "") + " of " + r.total;
      $("iv-prev").disabled = r.page <= 1; $("iv-next").disabled = to >= r.total;
      $("iv-empty").hidden = items.length > 0; $("iv-empty").textContent = "No invoices match these filters.";
      if (r.missing && r.missing.length) notice(missingText(r.missing));
      renderChips(r.counts);
      if (window.queueSticky) window.queueSticky();
    });
  }
  function reload() {
    st.page = 1;
    load().catch(function (e) { $("iv-empty").hidden = false; $("iv-empty").textContent = errText(e, "Could not load invoices."); });
  }

  /* ---------- card ---------- */
  function cardOpen() { return $("iv-modal-bg").classList.contains("open"); }
  function focusables() {
    return Array.prototype.filter.call($("iv-modal").querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])'),
      function (n) { return !n.disabled && !n.hidden && n.type !== "hidden" && n.offsetParent !== null; });
  }
  function closeCard() {
    $("iv-modal-bg").classList.remove("open"); st.seq += 1; st.form = null; st.initial = "";
    var o = st.opener; st.opener = null;
    if (!o || !o.isConnected) o = $("iv-add");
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
    if (dirty()) dialog("Discard your changes?", "You have unsaved changes to this invoice.", [["Keep editing", null], ["Discard", closeCard]]);
    else closeCard();
  }
  function openCard(id, opener, draft) {
    if (!cardOpen()) st.opener = opener || document.activeElement;
    var modal = $("iv-modal"), seq = st.seq = st.seq + 1;
    $("iv-modal-bg").classList.add("open"); st.form = null;
    modal.textContent = ""; modal.appendChild(el("p", { "class": "iv-loading", role: "status" }, id ? "Loading..." : "New invoice"));
    modal.focus();
    var blank = { invoice_type: nameFor(CAT.types, "Final"), status: nameFor(CAT.statuses, "Pending"), invoice_date: today(), ship_via: st.look && st.look.settings && st.look.settings.default_ship_via || "Will-Call",
                  freight_markup: st.look && st.look.settings ? st.look.settings.freight_markup : 15, lines: [] };
    (id ? api("GET", API + "/" + id) : Promise.resolve(draft || blank)).then(function (c) {
      if (seq !== st.seq) return;
      renderCard(c, null, null);
    }).catch(function (e) {
      if (seq !== st.seq) return;
      modal.textContent = ""; modal.appendChild(el("p", { role: "alert", "class": "iv-loading" }, errText(e, "Could not open the invoice.")));
      modal.appendChild(btn("Close", "btn", closeCard));
    });
  }
  function lineState(l, i) {
    var s = {};
    LINE_KEYS.forEach(function (k) { s[k] = sval(l[k]); });
    return { id: l.id || null, pos: i, start: s, cur: JSON.parse(JSON.stringify(s)), ctl: null };
  }
  /* ---------- the "i" button: what each field is for ---------- */
  var HELP = {};                       // field key -> what the "i" button says; the texts live in Access (T_Invoice_FieldHelp), /lookups sends them

  var HELP_EXTRA = [["Lines", [["line_qty", "Qty"], ["line_description", "Description"], ["line_unit_price", "Unit price"], ["line_notes", "Notes"]]],
                    ["Payments (on a saved invoice)", [["pay_date", "Payment date"], ["pay_amount", "Payment amount"], ["pay_method", "Payment method"], ["pay_reference", "Payment reference"]]]];
  var HELP_LABELS = { "Quantity": "line_qty", "Description": "line_description", "Unit price": "line_unit_price", "Notes": "line_notes",
                      "Payment date": "pay_date", "Payment amount": "pay_amount", "Payment method": "pay_method", "Payment reference": "pay_reference" };
  function helpKey(t) {
    var f = t.closest && t.closest(".iv-field");
    return f && f.getAttribute("data-key") || HELP_LABELS[String(t.getAttribute && t.getAttribute("aria-label") || "").split(",")[0]] || "";
  }
  function helpDialog() {
    var d = $("iv-dialog"), sections = GROUPS.map(function (g) { return [g[0], g[1].map(function (f) { return [f[0], f[1]]; })]; }).concat(HELP_EXTRA), label = {};
    d.textContent = ""; d.className = "iv-help";
    sections.forEach(function (s) { s[1].forEach(function (f) { label[f[0]] = f[1]; }); });
    var hd = el("div", { "class": "iv-help-head" }), body = el("div", { "class": "iv-help-body" });
    hd.appendChild(el("h3", {}, "About the fields"));
    var hx = btn("Close", "btn modal-x", function () { d.close(); }); hx.setAttribute("aria-label", "Close"); hx.textContent = "×"; hd.appendChild(hx);
    d.appendChild(hd); d.appendChild(body);
    if (st.lastKey && HELP[st.lastKey]) {
      var now = el("div", { "class": "iv-help-now" });
      now.appendChild(el("strong", {}, "The field you were on: " + label[st.lastKey]));
      now.appendChild(el("p", {}, HELP[st.lastKey]));
      body.appendChild(now);
    }
    sections.forEach(function (s) {
      body.appendChild(el("h4", {}, s[0]));
      var dl = el("dl", {});
      s[1].forEach(function (f) { dl.appendChild(el("dt", {}, f[1])); dl.appendChild(el("dd", {}, HELP[f[0]] || "")); });
      body.appendChild(dl);
    });
    var row = el("div", { "class": "iv-dlg-row" });
    row.appendChild(btn("Close", "btn", function () { d.close(); }));
    d.appendChild(row); d.showModal();
  }
  /* ---------- the section stepper above the card: one dot per box, a check when it is done, an amber mark when a required field is missing ---------- */
  var STEP_NAMES = { "Customer and job": "Customer", "Terms and payment": "Terms", "Payments for this job": "Payments", "Packages and crates": "Packages" };
  var STEP_REQUIRED = { "Invoice": ["invoice_type", "invoice_no", "invoice_date"], "Customer and job": ["inquiry_id", "bill_to_id"] };   // the same fields the Hub needs to save
  function buildSteps(c, body, form) {
    var nav = el("nav", { "class": "iv-steps", "aria-label": "Invoice sections" }), list = el("ol", {}), items = [], cur = 0;
    var reqKeys = STEP_REQUIRED["Invoice"].concat(STEP_REQUIRED["Customer and job"]), bar, fill, txt;
    function val(k) { var f = form[k]; return !f ? "" : f.type === "checkbox" ? (f.checked ? "1" : "") : String(f.value == null ? "" : f.value).trim(); }
    function keysOf(title) { var g = GROUPS.filter(function (x) { return x[0] === title; })[0]; return g ? g[1].map(function (f) { return f[0]; }) : []; }
    function state(it) {
      var req = STEP_REQUIRED[it.title];
      if (req) return req.every(function (k) { return val(k) !== ""; }) ? "ok" : "need";
      if (it.title === "Lines") return st.lines.some(function (ln) { var v = ln.ctl ? collectLine(ln) : ln.cur; return has(v.description) || has(v.qty); }) ? "ok" : "empty";
      if (it.bx.querySelector(".iv-pays li")) return "ok";                    // payments and packages already on the invoice
      return keysOf(it.title).some(function (k) { return val(k) !== ""; }) ? "ok" : "empty";
    }
    function refresh() {
      items.forEach(function (it) {
        var s = state(it);
        it.b.setAttribute("data-state", s);
        it.b.setAttribute("aria-label", it.name + ", " + (s === "ok" ? "done" : s === "need" ? "needs attention" : "empty"));
      });
      if (bar) {
        var n = reqKeys.filter(function (k) { return val(k) !== ""; }).length, p = Math.round(100 * n / reqKeys.length);
        fill.style.width = p + "%"; bar.setAttribute("aria-valuenow", String(p)); txt.textContent = p + "% (" + n + " of " + reqKeys.length + " required fields)";
      }
    }
    function show(i, focus) {                       // only the chosen section is on the card
      cur = Math.max(0, Math.min(i, items.length - 1));
      items.forEach(function (it, k) {
        it.bx.hidden = k !== cur;
        if (k === cur) it.b.setAttribute("aria-current", "step"); else it.b.removeAttribute("aria-current");
      });
      [].forEach.call(items[cur].bx.querySelectorAll(".iv-lines textarea"), grow);      // a text cell measured while hidden has no height
      body.scrollTop = 0;
      if (st.backBtn) st.backBtn.disabled = cur === 0;
      if (st.nextBtn) st.nextBtn.disabled = cur === items.length - 1;
      var f = focus && items[cur].bx.querySelector("input:not([disabled]), select:not([disabled]), textarea:not([disabled])");
      if (f) f.focus({ preventScroll: true });
    }
    [].forEach.call(body.querySelectorAll(".iv-box"), function (bx, i) {
      var title = bx.querySelector("h4").textContent, name = STEP_NAMES[title] || (title.indexOf("Project") === 0 ? "Spec" : title);
      var li = el("li", {}), b = btn(name, "iv-step", function () { show(i, true); });
      li.appendChild(b); list.appendChild(li); items.push({ bx: bx, b: b, title: title, name: name });
    });
    nav.appendChild(list);
    var side = el("div", { "class": "iv-steps-side" });
    st.dueEl = el("span", { "class": "iv-due", "aria-live": "polite" }); side.appendChild(st.dueEl);
    if (!c.id) {                      // a new invoice also shows how much of what it needs is filled in
      bar = el("div", { "class": "iv-prog", role: "progressbar", "aria-label": "Required fields filled in", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": "0" });
      fill = el("span", {}); bar.appendChild(fill); txt = el("span", { "class": "iv-prog-txt" }); side.appendChild(bar); side.appendChild(txt);
    }
    nav.appendChild(side);
    body.addEventListener("input", refresh); body.addEventListener("change", refresh);
    st.refreshSteps = refresh;
    st.stepShow = function (d) { show(cur + d, true); };
    st.stepSync = function () { show(cur, false); };
    var firstErr = items.filter(function (it) { return [].some.call(it.bx.querySelectorAll(".iv-err"), function (e) { return e.textContent.trim(); }); })[0];
    cur = firstErr ? items.indexOf(firstErr) : 0;            // a save that failed opens on the first section with a problem
    refresh(); show(cur, false);
    return nav;
  }
  function box(title) { var b = el("section", { "class": "iv-box" }); b.appendChild(el("h4", {}, title)); return b; }
  function renderCard(c, errors, draft) {
    var modal = $("iv-modal"), form = {}, locked = !!c.locked && !c.revising;
    modal.textContent = ""; st.form = null; st.cur = c; st.refreshSteps = null; st.stepShow = null; st.stepSync = null; st.backBtn = null; st.nextBtn = null; st.dueEl = null;
    if (!draft) { st.lines = (c.lines || []).map(lineState); st.removed = []; }
    var head = el("div", { "class": "modal-head" }), h = el("h3", { id: "iv-title" }, c.invoice_no || "New invoice");
    if (c.invoice_type) h.appendChild(el("span", { "class": "schip synced" }, c.invoice_type));
    if (Number(c.revision) > 1) h.appendChild(el("span", { "class": "schip" }, "Rev " + c.revision));
    if (c.id && c.status) h.appendChild(el("span", { "class": "schip" + (statusRole(c.status) === "Void" ? " discarded" : isOpen(c.status) && typeRole(c.invoice_type) !== "Quote" ? " declined" : "") }, c.status));
    head.appendChild(h);
    var x = btn("Close", "btn modal-x", requestClose); x.setAttribute("aria-label", "Close"); x.textContent = "×";
    var info = btn("i", "btn modal-x ghost iv-info", helpDialog); info.setAttribute("aria-label", "About the fields"); info.title = "About the fields";
    var acts = el("div", { "class": "iv-head-acts" }); acts.appendChild(info); acts.appendChild(x); head.appendChild(acts);
    if (!modal._help) { modal._help = true; modal.addEventListener("focusin", function (e) { var k = helpKey(e.target); if (k) st.lastKey = k; }); }
    st.lastKey = "";
    modal.appendChild(head);
    var body = el("div", { "class": "m-body m-body--card" });
    if (c.revising) body.appendChild(el("p", { "class": "iv-note", role: "alert" }, "Attention: you are changing " + (c.invoice_no || "this invoice") + " (" + String(c.status).toLowerCase() +
      "). Saving makes it Revision " + ((Number(c.revision) || 1) + 1) + " and replaces its amounts; send the customer the new copy."));
    if (locked) body.appendChild(el("p", { "class": "iv-note", role: "note" }, "This invoice " + (statusRole(c.status) === "Pending" ? "has been printed for the customer" : "is " + String(c.status).toLowerCase()) +
      ": only its status and notes can change. Edit it as a new revision to change anything else."));
    GROUPS.forEach(function (g) {
      var bx = box(g[0]), grid = el("div", { "class": "iv-grid" });
      g[1].forEach(function (f) { grid.appendChild(fieldEl(c, f, errors, draft, form, locked)); });
      bx.appendChild(grid);
      if (g[0] === "Amounts" && c.tax_notice) bx.appendChild(el("p", { "class": "iv-note" }, c.tax_notice + " (information only: the tax amount is typed)."));
      body.appendChild(bx);
      if (g[0] === "Notes") body.appendChild(linesBox(errors, locked));
      if (g[0] === "Amounts") { st.totalsEl = el("div", { "class": "iv-totals", "aria-live": "polite" }); bx.appendChild(st.totalsEl); }
    });
    if (c.id && c.inquiry_id) body.appendChild(paymentsBox(c));
    if (c.id && c.inquiry_id) body.appendChild(packagesBox(c));
    st.msg = el("p", { "class": "iv-msg", role: "status" }); body.appendChild(st.msg);
    var parts = [], by1 = has(c.created_by) ? " by " + c.created_by : "";
    if (c.date_created || by1) parts.push("Created" + (c.date_created ? " " + stamp(c.date_created) : "") + by1 + ".");
    if (c.date_modified) parts.push("Last changed " + stamp(c.date_modified) + ".");
    if (parts.length) body.appendChild(el("p", { "class": "iv-audit" }, parts.join(" ")));
    modal.appendChild(buildSteps(c, body, form)); modal.appendChild(body);
    var foot = el("div", { "class": "m-foot" });
    if (c.id && !c.locked) foot.appendChild(btn("Delete", "btn ghost iv-danger", function () { askDelete(c); }));
    if (c.id && locked && st.owner) foot.appendChild(btn("Edit as new revision", "btn ghost", function () { askRevise(c); }));
    if (c.id && locked && statusRole(c.status) === "Pending" && c.issued_on) foot.appendChild(btn("Reopen to edit", "btn ghost", function () { reopen(c); }));
    if (c.id) foot.appendChild(btn("PDF", "btn ghost", function () { makePdf(c, "invoice"); }));
    if (c.id) foot.appendChild(btn("Quote", "btn ghost", function () { makePdf(c, "quote"); }));
    if (c.id) foot.appendChild(btn("Packing slip", "btn ghost", function () { makePdf(c, "packing"); }));
    if (c.id) foot.appendChild(btn("Install cover", "btn ghost", function () { makePdf(c, "cover"); }));
    if (c.id) foot.appendChild(btn("Crate labels", "btn ghost", function () { askCrates(c); }));
    if (c.id && typeRole(c.invoice_type) === "Deposit") {
      foot.appendChild(btn("Make final invoice", "btn ghost", function () { fromDeposit(c, false); }));
      foot.appendChild(btn("Make card invoice", "btn ghost", function () { fromDeposit(c, true); }));
    }
    st.backBtn = btn("Back", "btn ghost", function () { st.stepShow(-1); }); st.nextBtn = btn("Next section", "btn ghost", function () { st.stepShow(1); });
    foot.appendChild(st.backBtn); foot.appendChild(st.nextBtn);
    foot.appendChild(btn("Cancel", "btn ghost", requestClose));
    foot.appendChild(btn("Save", "btn", function () { save(c); }));
    modal.appendChild(foot);
    st.stepSync();
    modal.setAttribute("aria-labelledby", "iv-title");
    st.form = form;
    showTypeFields();
    updateTotals();
    if (!draft) st.initial = snapshot();        // after a failed save the card still differs from what Access holds
    var first = modal.querySelector(".m-body input:not([disabled]), .m-body select:not([disabled]), .m-body textarea:not([disabled])");
    (first || focusables()[0] || modal).focus();
  }
  /* A list of more than 15 choices gets a search box: type to narrow it, pick with the mouse or Enter. The select behind it keeps the
     value (so saving, the unsaved-changes check and the totals work as before) and fires its change event when a choice is made. */
  function searchable(sel) {
    var id = sel.id, opts = [].slice.call(sel.options), box = el("div", { "class": "iv-combo" }), shown = [], act = 0, typed = false;
    var q = el("input", { type: "text", "class": "ctl", id: id + "-q", role: "combobox", "aria-autocomplete": "list", "aria-expanded": "false",
                          "aria-controls": id + "-list", autocomplete: "off", placeholder: "Search..." });
    var list = el("ul", { "class": "iv-combo-list", id: id + "-list", role: "listbox", hidden: "" });
    function label() { var o = sel.options[sel.selectedIndex]; return o && o.value !== "" ? o.text : ""; }
    function mark() {
      [].forEach.call(list.children, function (li, i) { li.classList.toggle("active", i === act); });
      var li = list.children[act];
      if (li && li.id) { q.setAttribute("aria-activedescendant", li.id); li.scrollIntoView({ block: "nearest" }); }
    }
    function render() {
      var t = q.value.trim().toLowerCase();
      shown = opts.filter(function (o) { return !typed || !t || (o.value !== "" && o.text.toLowerCase().indexOf(t) >= 0); });
      list.textContent = "";
      act = 0;
      shown.forEach(function (o, i) {
        var li = el("li", { role: "option", id: id + "-o" + i, "aria-selected": String(o.value === sel.value) }, o.value === "" ? "(none)" : o.text);
        li.addEventListener("mousedown", function (e) { e.preventDefault(); pick(o); });
        if (!typed && o.value === sel.value) act = i;
        list.appendChild(li);
      });
      if (!shown.length) list.appendChild(el("li", { "class": "iv-combo-none", role: "presentation" }, "No match"));
      mark();
    }
    function open() { list.hidden = false; q.setAttribute("aria-expanded", "true"); render(); }
    function close() { list.hidden = true; q.setAttribute("aria-expanded", "false"); typed = false; q.value = label(); }
    function pick(o) { sel.value = o.value; sel.dispatchEvent(new Event("change", { bubbles: true })); close(); }
    list.addEventListener("mousedown", function (e) { e.preventDefault(); });      // grabbing the scroll bar must not take focus away and close the list
    q.addEventListener("focus", function () { q.select(); open(); });
    q.addEventListener("click", function () { if (list.hidden) open(); });
    q.addEventListener("input", function () { typed = true; open(); });
    q.addEventListener("blur", close);
    q.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) { open(); return; }
        if (shown.length) { act = (act + (e.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length; mark(); }
      } else if (e.key === "Enter") {
        if (!list.hidden) { e.preventDefault(); if (shown[act]) pick(shown[act]); }
      } else if (e.key === "Escape" && !list.hidden) { e.stopPropagation(); close(); }
    });
    ["aria-invalid", "aria-describedby"].forEach(function (a) { if (sel.hasAttribute(a)) q.setAttribute(a, sel.getAttribute(a)); });
    var lab = sel.parentNode.querySelector("label"); if (lab) lab.setAttribute("for", id + "-q");
    sel.style.display = "none"; q.value = label();
    sel.parentNode.insertBefore(box, sel); box.appendChild(q); box.appendChild(list);
  }
  function fieldEl(c, f, errs, draft, form, locked) {
    var key = f[0], kind = f[2] || "text", id = "iv-f-" + key, wrap = el("div", { "class": "iv-field" + (kind === "area" ? " wide" : ""), "data-key": key });
    var start = kind === "date" ? day(c[key]) : sval(c[key]), val = draft && draft[key] != null ? draft[key] : start, input;
    if (!c.id) start = "";                       // a new invoice (or a prefilled draft) sends every value it has
    wrap.appendChild(el("label", { "for": id }, f[1]));
    if (LISTS[kind]) { input = el("select", { id: id, "class": "ctl" }); optionsFor(input, kind, val, c[ENRICHED[key]]); }
    else if (PICKS[kind]) {                          // a list from Access as a drop-down like the others; a saved value that left the list stays
      input = el("select", { id: id, "class": "ctl" }); input.appendChild(el("option", { value: "" }, ""));
      var names = pickList(kind).map(function (o) { return o.name; });
      if (val !== "" && names.indexOf(val) < 0) names.push(val);
      names.forEach(function (nm) { input.appendChild(el("option", { value: nm }, nm)); });
      input.value = val;
    }
    else if (kind === "type") { input = el("select", { id: id, "class": "ctl" }); choices(input, typeNames(), val); }
    else if (kind === "status") {
      var now = c.id ? (c.status || nameFor(CAT.statuses, "Pending")) : nameFor(CAT.statuses, "Pending");
      input = el("select", { id: id, "class": "ctl" }); choices(input, [now].concat(c.id ? flowFrom(now) : []), val);
    }
    else if (kind === "area") { input = el("textarea", { id: id, "class": "ctl", rows: "3" }); input.value = val; }
    else if (kind === "flag") {
      input = el("select", { id: id, "class": "ctl" });
      [["", ""], ["true", "Yes"], ["false", "No"]].forEach(function (o) { input.appendChild(el("option", { value: o[0] }, o[1])); });
      input.value = val;
    }
    else if (kind === "multi") {                   // tick boxes; the field itself holds "ACH; Check"
      input = el("input", { id: id, type: "hidden" }); input.value = val;
      var group = el("div", { "class": "iv-checks", role: "group", "aria-label": f[1] }), have = val.split(";").map(function (x) { return x.trim(); });
      ((st.look && st.look.payment_methods) || []).forEach(function (o) {
        var cb = el("input", { type: "checkbox" }), lab = el("label", { "class": "iv-check" });
        cb.checked = have.indexOf(o.name) >= 0; cb.disabled = !!locked;
        cb.addEventListener("change", function () {
          input.value = Array.prototype.filter.call(group.querySelectorAll("input"), function (x) { return x.checked; })
            .map(function (x) { return x.parentNode.textContent.trim(); }).join("; ");
          input.dispatchEvent(new Event("input", { bubbles: true }));
        });
        lab.appendChild(cb); lab.appendChild(document.createTextNode(" " + o.name)); group.appendChild(lab);
      });
      wrap.appendChild(group);
    }
    else {
      input = el("input", { id: id, "class": "ctl", type: kind === "date" ? "date" : kind === "money" ? "number" : "text" });
      if (kind === "money") input.setAttribute("step", "any");
      input.value = val;
    }
    input.dataset.start = start; input.dataset.kind = kind;
    if (f[3]) wrap.dataset.only = f[3];
    if (locked && key !== "status" && key !== "notes") input.disabled = true;
    if (input.tagName === "SELECT" && input.options.length && input.options[0].value === "" && (LISTS[kind] || PICKS[kind] || kind === "flag"))
      input.options[0].text = kind === "flag" ? "(not set)" : key === "inquiry_id" || key === "bill_to_id" ? "Choose..." : "(none)";     // empty = nothing chosen
    form[key] = input;
    input.addEventListener("input", function () { if (key === "invoice_type" || key === "used_payment_method") showTypeFields(); updateTotals(); });
    input.addEventListener("change", function () { if (key === "invoice_type" || key === "used_payment_method") showTypeFields(); updateTotals(); });
    var errBox = el("div", { "class": "iv-err", id: "iv-e-" + key, role: "alert" }, errs && errs[key] ? errs[key] : "");
    if (kind === "number" && !locked) {
      var row = el("div", { "class": "iv-inline" }); row.appendChild(input);
      row.appendChild(btn("Suggest number", "btn sm ghost", function () { nextNumber(form, errBox); }));
      wrap.appendChild(row);
    } else wrap.appendChild(input);
    if (errs && errs[key]) input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", errBox.id);
    if (input.tagName === "SELECT" && !input.disabled && [].filter.call(input.options, function (o) { return o.value !== ""; }).length > 15) searchable(input);
    wrap.appendChild(errBox);
    return wrap;
  }
  function showTypeFields() {                   // previous payments on final and card invoices; the card fee on card invoices only
    if (!st.form) return;
    var t = typeRole(st.form.invoice_type.value), card = M.isCard({ used_payment_method: st.form.used_payment_method && st.form.used_payment_method.value });
    Array.prototype.forEach.call($("iv-modal").querySelectorAll("[data-only]"), function (w) {
      w.hidden = w.dataset.only === "card" ? !card : w.dataset.only === "deposit" ? t !== "Deposit" : t === "Deposit" || t === "Quote";
    });
  }
  function nextNumber(form, errBox) {
    errBox.textContent = "";
    function go() {
      api("GET", API + "/next-number").then(function (r) {
        if (r.invoice_no) form.invoice_no.value = r.invoice_no;
        else errBox.textContent = "No number to suggest (no plain number yet, or the suggestion is switched off). Type the number.";
      }).catch(function (e) { errBox.textContent = errText(e, "Could not suggest a number."); });
    }
    if (form.invoice_no.value.trim()) dialog("Replace the number?", "This invoice already has a number. Replace it with the suggested one?", [["Replace", go], ["Keep it", null]]);
    else go();
  }

  /* ---------- lines and live totals ---------- */
  function linesBox(errs, locked) {
    var b = box("Lines"), wrap = el("div", { "class": "iv-lines-wrap" }), table = el("table", { "class": "dsheet iv-lines" });
    var thead = el("thead", {}), hr = el("tr", {});
    ["#", "Qty", "Description", "Unit price", "Amount", "Notes", ""].forEach(function (t) { hr.appendChild(el("th", {}, t)); });
    thead.appendChild(hr); table.appendChild(thead);
    st.linesBody = el("tbody", {}); table.appendChild(st.linesBody);
    wrap.appendChild(table); b.appendChild(wrap);
    b.appendChild(el("p", { "class": "iv-lbl" }, "A line with a price and no quantity is a lump sum."));
    if (!locked) b.appendChild(btn("Add line", "btn sm", addLine));
    st.lineErrs = errs || null; st.ro = locked;
    renderLines();
    return b;
  }
  function renderLines() {
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    var body = st.linesBody;
    body.textContent = "";
    if (!st.lines.length) {
      var tr = el("tr", {}); tr.appendChild(el("td", { colspan: "7", "class": "iv-lbl" }, "No lines yet.")); body.appendChild(tr);
    }
    st.lines.forEach(function (ln, i) { body.appendChild(lineRow(ln, i)); });
    st.lines.forEach(function (ln) { if (ln.ctl) { grow(ln.ctl.description); grow(ln.ctl.notes); } });
    updateTotals();
  }
  function grow(t) { t.style.height = "auto"; t.style.height = t.scrollHeight + 2 + "px"; }   // a text cell is as tall as what is typed in it
  function growCell(t) { t.setAttribute("rows", "1"); t.addEventListener("input", function () { grow(t); }); return t; }
  function cellInput(type, val, label) { var n = el("input", { type: type, "class": "ctl", "aria-label": label }); n.value = val; return n; }
  /* Find a part in the parts list and fill the line from it (its description and, when the person may see prices, its sales price). The
     lines stay free text: nothing links the invoice to the part. A person without the Parts page simply gets no suggestions. */
  function partPicker(ln, n, td) {
    if (st.ro) return;
    var listId = "iv-parts-" + n, dl = el("datalist", { id: listId }), found = {}, wait = null;
    var pick = el("input", { type: "search", "class": "ctl iv-pick", list: listId, placeholder: "Find a part (number or name)", autocomplete: "off",
                             "aria-label": "Find a part for line " + n });
    pick.addEventListener("input", function () {
      var label = pick.value, part = found[label];
      if (part) {                                                       // one of the suggestions was chosen
        ln.ctl.description.value = part.part_description || part.cbf_part_no || "";
        if (part.sales_price != null && String(ln.ctl.unit_price.value).trim() === "") ln.ctl.unit_price.value = part.sales_price;
        [ln.ctl.description, ln.ctl.unit_price].forEach(function (x) { x.dispatchEvent(new Event("input", { bubbles: true })); });
        pick.value = "";
        return;
      }
      clearTimeout(wait);
      if (label.trim().length < 2) return;
      wait = setTimeout(function () {
        fetch("/api/dashboard/parts?page_size=8&discontinued=no&q=" + encodeURIComponent(label.trim()), { credentials: "same-origin" })
          .then(function (r) { return r.ok ? r.json() : { items: [] }; })
          .then(function (r) {
            dl.textContent = ""; found = {};
            (r.items || []).forEach(function (p) {
              var text = (p.cbf_part_no || "") + (p.part_description ? " - " + p.part_description : "");
              found[text] = p; dl.appendChild(el("option", { value: text }));
            });
          }).catch(function () { /* no suggestions */ });
      }, 250);
    });
    td.appendChild(pick); td.appendChild(dl);
  }
  function lineRow(ln, i) {
    var tr = el("tr", {}), c = ln.cur, ctl = ln.ctl = {}, errs = st.lineErrs || {}, n = i + 1;
    function cell(node, key, cls) {
      var td = el("td", cls ? { "class": cls } : {}), msg = errs["lines." + i + "." + key];
      td.appendChild(node);
      if (msg) { node.setAttribute("aria-invalid", "true"); td.appendChild(el("div", { "class": "iv-err", role: "alert" }, msg)); }
      tr.appendChild(td);
    }
    tr.appendChild(el("td", { "class": "rs" }, String(n)));
    ctl.qty = cellInput("number", c.qty, "Quantity, line " + n); ctl.qty.setAttribute("step", "any"); cell(ctl.qty, "qty", "iv-num");
    ctl.description = growCell(el("textarea", { "class": "ctl", "aria-label": "Description, line " + n })); ctl.description.value = c.description;
    cell(ctl.description, "description");
    partPicker(ln, n, tr.lastChild);
    ctl.unit_price = cellInput("number", c.unit_price, "Unit price, line " + n); ctl.unit_price.setAttribute("step", "any");
    cell(ctl.unit_price, "unit_price", "iv-num");
    ln.ext = el("td", { "class": "iv-num" }); tr.appendChild(ln.ext);
    ctl.notes = growCell(el("textarea", { "class": "ctl", "aria-label": "Notes, line " + n })); ctl.notes.value = c.notes; cell(ctl.notes, "notes");
    var acts = el("td", { "class": "iv-lineacts" });
    if (!st.ro) {
      var up = btn("Up", "btn sm ghost", function () { move(i, -1); }), down = btn("Down", "btn sm ghost", function () { move(i, 1); });
      up.setAttribute("aria-label", "Move line " + n + " up"); down.setAttribute("aria-label", "Move line " + n + " down");
      up.disabled = i === 0 || (!ln.id && !!st.lines[i - 1].id); down.disabled = i === st.lines.length - 1 || (!!ln.id && !st.lines[i + 1].id);
      var rm = btn("Remove", "btn sm ghost", function () { removeLine(i); }); rm.setAttribute("aria-label", "Remove line " + n);
      acts.appendChild(up); acts.appendChild(down); acts.appendChild(rm);
    }
    tr.appendChild(acts);
    [ctl.qty, ctl.unit_price].forEach(function (inp) { inp.addEventListener("input", function () { updateExt(ln); updateTotals(); }); });
    if (st.ro) Object.keys(ctl).forEach(function (k) { ctl[k].disabled = true; });
    updateExt(ln);
    return tr;
  }
  function updateExt(ln) { var a = M.lineAmount(ln.ctl.qty.value, ln.ctl.unit_price.value); ln.ext.textContent = a == null ? "" : M.format(a); }
  function updateTotals() {
    if (!st.form || !st.totalsEl) return;
    var v = collect(st.form);
    if (st.cur && st.cur.id && statusRole(st.cur.status) !== "Pending" && v.tax_amount === "") v.tax_amount = "0";   // a paid or void invoice never works its tax out again
    var t = M.totals(v.invoice_type, v, st.lines.map(function (ln) { return ln.ctl ? collectLine(ln) : ln.cur; }), calcSettings());
    var pct = String(v.deposit_percent).trim() === "" ? String(st.look && st.look.settings && st.look.settings.deposit_percent || 50) : String(Number(v.deposit_percent));
    var rows = typeRole(v.invoice_type) === "Deposit"
      ? [["Project subtotal", t.subtotal], ["Freight", "TBD"], ["Sales tax", "TBD"], ["Total due (" + pct + "% deposit)", t.total_due]]
      : [["Project subtotal", t.subtotal], ["Freight billed", t.freight_billed], ["Total before tax", t.before_tax], ["Sales tax", t.tax_amount],
         ["Total after tax", t.after_tax], ["Less previous payments", -t.previous_payments]]
        .concat(M.isCard(v) ? [["Card charge", t.cc_charge]] : []).concat([["Total due", t.total_due]]);
    st.totalsEl.textContent = "";
    rows.forEach(function (r, i) {
      var line = el("div", { "class": "iv-trow" + (i === rows.length - 1 ? " iv-tdue" : "") });
      line.appendChild(el("span", {}, r[0])); line.appendChild(el("span", {}, typeof r[1] === "number" ? M.format(r[1]) : r[1]));
      st.totalsEl.appendChild(line);
    });
    if (st.dueEl) st.dueEl.textContent = "Amount due " + M.format(t.total_due);
    if (st.refreshSteps) st.refreshSteps();
    // the QuickBooks breakup the client enters each invoice by (workbook sheet Basics: MAT-DEP, MAT-FINAL, FRT; tax is worked out in QuickBooks)
    var qb = M.qbBreakup(v.invoice_type, t, v, calcSettings());
    var head = el("div", { "class": "iv-trow iv-qbhead" }); head.appendChild(el("span", {}, "QuickBooks breakup")); head.appendChild(el("span", {}, "")); st.totalsEl.appendChild(head);
    qb.forEach(function (r) {
      var line = el("div", { "class": "iv-trow iv-qb" });
      line.appendChild(el("span", {}, r[0] + (r[2] ? " (taxed)" : ""))); line.appendChild(el("span", {}, M.format(r[1]))); st.totalsEl.appendChild(line);
    });
  }
  function move(i, d) {
    var j = i + d, t;
    if (j < 0 || j >= st.lines.length) return;
    if (st.lines[Math.min(i, j)].id && !st.lines[Math.max(i, j)].id) return;   // a new line stays below the saved ones (the server numbers it last)
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    t = st.lines[i]; st.lines[i] = st.lines[j]; st.lines[j] = t;
    st.lineErrs = null; renderLines();
  }
  function removeLine(i) { if (st.busy) return; if (st.lines[i].id) st.removed.push(st.lines[i].id); st.lines.splice(i, 1); st.lineErrs = null; renderLines(); }
  function addLine() {
    var blank = { qty: "", description: "", unit_price: "", notes: "" };
    st.lines.push({ id: null, pos: -1, start: blank, cur: JSON.parse(JSON.stringify(blank)), ctl: null });
    renderLines();
    st.lines[st.lines.length - 1].ctl.qty.focus();
  }

  /* ---------- payments (no card or bank details: date, amount, reference only) ---------- */
  /* ---------- packages (crates): size and weight; the freight class and NMFC number are worked out by the server ---------- */
  function packagesBox(c) {
    var b = box("Packages and crates"), msg = el("p", { "class": "iv-err", role: "status" }), list = el("ul", { "class": "iv-pays" });
    var type = el("select", { "class": "ctl", "aria-label": "Package type" });
    ((st.look && st.look.package_types && st.look.package_types.length ? st.look.package_types.map(function (o) { return o.name; })
      : ["Panel", "Framing", "Glass", "Hardware"])).forEach(function (n) { type.appendChild(el("option", { value: n }, n)); });
    var dims = ["Length", "Width", "Height", "Weight"].map(function (n) {
      var i = cellInput("number", "", n + (n === "Weight" ? " (lb)" : " (in)")); i.setAttribute("step", "any"); i.setAttribute("placeholder", n); return i;
    });
    var add = btn("Add package", "btn sm", function () {
      if (st.busy) return;
      var v = { package_type: type.value };
      ["length", "width", "height", "weight"].forEach(function (k, i) { v[k] = dims[i].value.trim() === "" ? null : Number(dims[i].value); });
      st.busy = true; add.disabled = true; msg.textContent = "";
      api("POST", API + "/jobs/" + c.inquiry_id + "/packages", { values: v }).then(function (r) { dims.forEach(function (d) { d.value = ""; }); render(r); })
        .catch(function (e) { msg.textContent = errText(e, "The package was not saved."); })
        .then(function () { st.busy = false; add.disabled = false; });
    });
    function render(r) {
      list.textContent = "";
      if (!(r.items || []).length) list.appendChild(el("li", { "class": "iv-lbl" }, "No packages recorded for this job."));
      (r.items || []).forEach(function (p) {
        var li = el("li", {});
        li.appendChild(el("span", {}, "No. " + p.number + "  " + p.package_type + "  " + p.length + " x " + p.width + " x " + p.height + " in, " + p.weight + " lb  -  class " +
          (p.rounded_class || p.freight_class) + (p.nmfc ? ", NMFC " + p.nmfc : "") + (p.special_service ? ", " + p.special_service : "")));
        var del = btn("Delete", "btn sm ghost", function () {
          if (st.busy) return;
          st.busy = true; del.disabled = true;
          api("DELETE", API + "/jobs/" + c.inquiry_id + "/packages/" + p.id).then(render)
            .catch(function (e) { msg.textContent = errText(e, "The package was not deleted."); })
            .then(function () { st.busy = false; del.disabled = false; });
        });
        del.setAttribute("aria-label", "Delete package " + p.number);
        li.appendChild(del); list.appendChild(li);
      });
    }
    var row = el("div", { "class": "iv-payrow" });
    row.appendChild(type); dims.forEach(function (d) { row.appendChild(d); }); row.appendChild(add);
    b.appendChild(list); b.appendChild(row); b.appendChild(msg);
    api("GET", API + "/jobs/" + c.inquiry_id + "/packages").then(render).catch(function (e) { msg.textContent = errText(e, "Could not load the packages."); });
    return b;
  }
  function STATUS_NOT_MOVED(what) { return "The payment was " + what + ", but the invoice status was not updated. Open the invoice and set the status by hand."; }
  function paymentsBox(c) {
    var b = box("Payments for this job"), msg = el("p", { "class": "iv-err", role: "status" }), list = el("ul", { "class": "iv-pays" });
    var bal = el("p", { "class": "iv-balance", "aria-live": "polite" });
    var date = cellInput("date", today(), "Payment date"), amount = cellInput("number", "", "Payment amount"), ref = cellInput("text", "", "Payment reference");
    var method = el("select", { "class": "ctl", "aria-label": "Payment method" });
    method.appendChild(el("option", { value: "" }, "Method"));
    ((st.look && st.look.payment_methods) || []).forEach(function (o) { method.appendChild(el("option", { value: o.name }, o.name)); });
    amount.setAttribute("step", "any"); ref.setAttribute("placeholder", "Reference (check no., note)");
    var add = btn("Record payment", "btn sm", function () {
      if (st.busy) return;
      var values = { inquiry_id: c.inquiry_id, invoice_id: c.id, pay_date: date.value, amount: amount.value.trim() === "" ? null : Number(amount.value), reference: ref.value, method: method.value || null };
      st.busy = true; add.disabled = true; msg.textContent = "";
      api("POST", API + "/payments", { values: values }).then(function (r) { amount.value = ""; ref.value = ""; render(r); load().catch(function () {}); if (r.status_updated === false) msg.textContent = STATUS_NOT_MOVED("recorded"); })
        .catch(function (e) { msg.textContent = errText(e, "The payment was not recorded."); })
        .then(function () { st.busy = false; add.disabled = false; });
    });
    function render(r) {
      list.textContent = "";
      if (!(r.items || []).length) list.appendChild(el("li", { "class": "iv-lbl" }, "No payments recorded for this job."));
      (r.items || []).forEach(function (p) {
        var li = el("li", {});
        li.appendChild(el("span", {}, day(p.pay_date) + "  " + money(p.amount) + (p.method ? "  " + p.method : "") + (p.reference ? "  " + p.reference : "") + (p.invoice_id === c.id ? "  (this invoice)" : "")));
        var del = btn("Delete", "btn sm ghost", function () {
          dialog("Delete this payment?", day(p.pay_date) + " " + money(p.amount) + ". This cannot be undone.", [["Cancel", null], ["Delete", function () {
            if (st.busy) return;
            st.busy = true; del.disabled = true;
            api("DELETE", API + "/payments/" + p.id).then(function (x) { render(x); load().catch(function () {}); if (x.status_updated === false) msg.textContent = STATUS_NOT_MOVED("deleted"); })
              .catch(function (e) { msg.textContent = errText(e, "The payment was not deleted."); })
              .then(function () { st.busy = false; del.disabled = false; });
          }]]);
        });
        del.setAttribute("aria-label", "Delete payment of " + money(p.amount) + " on " + day(p.pay_date));
        li.appendChild(del); list.appendChild(li);
      });
      var x = r.balance || {};
      bal.textContent = "Job billed " + M.format(Math.round((x.invoiced || 0) * 100)) + ", received " + M.format(Math.round((x.received || 0) * 100)) +
        ", outstanding " + M.format(Math.round((x.outstanding || 0) * 100)) + ".";
    }
    var row = el("div", { "class": "iv-payrow" });
    [date, amount, method, ref].forEach(function (n) { row.appendChild(n); });
    row.appendChild(add);
    b.appendChild(list); b.appendChild(bal); b.appendChild(row); b.appendChild(msg);
    api("GET", API + "/jobs/" + c.inquiry_id + "/payments").then(render).catch(function (e) { msg.textContent = errText(e, "Could not load the payments."); });
    return b;
  }

  /* ---------- saving ---------- */
  function typed(kind, raw) { raw = String(raw).trim(); if (raw === "") return null; return LISTS[kind] || kind === "money" ? Number(raw) : raw; }
  function headPayload(c) {
    var values = {}, n = 0;
    Object.keys(st.form).forEach(function (k) {
      var inp = st.form[k], v = inp.value, was = inp.dataset.start;  // the field's own starting value, so an untouched field is never sent
      if (c.id ? v !== was : String(v).trim() !== "") { values[k] = typed(inp.dataset.kind, v); n += 1; }
    });
    return n ? values : null;
  }
  function typedLine(k, raw) { raw = String(raw).trim(); if (raw === "") return null; return LINE_NUM[k] ? Number(raw) : raw; }
  function linesPayload() {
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
    var m = $("iv-modal");
    if (m) Array.prototype.forEach.call(m.querySelectorAll(".m-foot button, .iv-lines button"), function (b) {
      if (on) { b.dataset.was = b.disabled ? "1" : "0"; b.disabled = true; }
      else if (b.dataset.was) { b.disabled = b.dataset.was === "1"; delete b.dataset.was; }
    });
  }
  function save(c) {
    if (st.busy) return;
    var head = headPayload(c), lp = linesPayload(), draft = collect(st.form);
    if (c.id && !head && !lp) { st.msg.textContent = "Nothing to save."; return; }
    st.msg.textContent = "Saving...";
    setBusy(true);
    // lines not sent and not in `removed` are kept as they are, so an unchanged line set is simply not sent
    var req = c.id ? api("PUT", API + "/" + c.id, { values: head || {}, lines: lp || [], removed: st.removed.slice(), expected_modified: c.date_modified, revise: !!c.revising })
                   : api("POST", API, { values: head || {}, lines: lp || [] });
    req.then(function (r) {
      renderCard(r, null, null);
      st.msg.textContent = "Saved.";
      load().catch(function () {});
    }).catch(function (e) {
      var d = (e && e.body && e.body.detail) || {};
      if (e.status === 409 && d.code === "duplicate_invoice_number") {
        var m = d.matches || [];
        dialog("This number is already used", m.map(function (x) { return (x.invoice_no || "") + " (invoice " + x.id + ")"; }).concat(["Pick another number."]), [["OK", null]]);
      } else if (e.status === 409 && d.code === "conflict") {
        dialog("Changed by someone else", d.message || "This invoice was changed. Reload it and try again.", [["Reload", function () { openCard(c.id); }]]);
      } else if (e.status === 422 && d.fields) {
        renderCard(c, d.fields, draft);
        st.msg.textContent = "Fix the highlighted fields.";
      } else {
        dialog("Not saved", errText(e), [["OK", null]]);
      }
    }).then(function () { setBusy(false); });
  }
  function askDelete(c) {
    api("GET", API + "/" + c.id + "/references").then(function (r) {
      var refs = r.refs || [];
      if (refs.length) {
        dialog("Cannot delete", ["This invoice has:"].concat(refs.map(function (x) { return x.where; })).concat(["Void it instead."]), [["OK", null]]);
      } else {
        dialog("Delete permanently?", "Delete invoice " + (c.invoice_no || "") + " and its lines permanently? This cannot be undone.", [["Cancel", null], ["Delete", function () {
          if (st.busy) return;
          setBusy(true);
          api("DELETE", API + "/" + c.id).then(function () { st.form = null; closeCard(); load().catch(function () {}); })
            .catch(function (e) { dialog("Not deleted", errText(e), [["OK", null]]); }).then(function () { setBusy(false); });
        }]]);
      }
    }).catch(function (e) { dialog("Could not check", errText(e), [["OK", null]]); });
  }
  function askCrates(c) {
    var d = $("iv-dialog"); d.textContent = "";
    d.appendChild(el("h3", {}, "Crate labels"));
    d.appendChild(el("p", {}, "How many crates are there? One page of four labels is made for each crate (the count of the packages recorded for the job is filled in)."));
    var inp = el("input", { type: "number", min: "1", max: "30", step: "1", value: "1", "aria-label": "Number of crates" });
    d.appendChild(inp);
    var row = el("div", { "class": "iv-dlg-row" });
    row.appendChild(btn("Cancel", "btn ghost", function () { d.close(); }));
    row.appendChild(btn("Make labels", "btn", function () {
      var n = parseInt(inp.value, 10);
      if (!(n >= 1 && n <= 30)) { inp.focus(); return; }
      d.close(); makePdf(c, "labels", n);
    }));
    d.appendChild(row); d.showModal(); inp.focus(); inp.select();
    if (c.inquiry_id) api("GET", API + "/jobs/" + c.inquiry_id + "/packages").then(function (r) {      // the crates already recorded for the job
      var n = (r.items || []).length;
      if (n >= 1 && n <= 30 && inp.value === "1") inp.value = String(n);
    }).catch(function () { /* the count stays 1 */ });
  }
  function askRevise(c) {       // the owner may change any invoice; a printed, paid or void one becomes the next revision
    var n = (Number(c.revision) || 1) + 1;
    dialog("Edit this invoice as Revision " + n + "?", ["This invoice is " + String(c.status).toLowerCase() + (c.issued_on ? " and was printed on " + day(c.issued_on) : "") + ".",
      "Saving your changes makes it Revision " + n + " and works its amounts out again. Payments already recorded stay as they are.", "The earlier PDF stays in the documents folder; the new one is filed beside it."],
      [["Cancel", null], ["Edit as Revision " + n, function () { c.revising = true; renderCard(c, null, null); }]]);
  }
  function reopen(c) {          // a printed invoice is locked; reopening lets the office change it, so the customer's copy may no longer match
    dialog("Reopen this invoice?", "It was printed for the customer on " + day(c.issued_on) + ". If you change it, send the customer a new copy.",
      [["Cancel", null], ["Reopen", function () {
        api("PUT", API + "/" + c.id, { values: { issued_on: "" }, expected_modified: c.date_modified })
          .then(function () { load().catch(function () {}); openCard(c.id, st.opener); })
          .catch(function (e) { dialog("Not reopened", errText(e), [["OK", null]]); });
      }]]);
  }
  function makePdf(c, kind, crates) {
    if (st.busy) return;
    if (dirty()) { dialog("Save first", "Save your changes before making the PDF.", [["OK", null]]); return; }
    var w = window.open("", "_blank");
    setBusy(true);  // opened now, while the click still counts, so a popup blocker lets it through
    st.msg.textContent = "Making the PDF...";
    var made = false;
    fetch(API + "/" + c.id + "/pdf?kind=" + (kind || "invoice") + (crates ? "&crates=" + crates : ""), { method: "POST", credentials: "same-origin" }).then(function (r) {
      if (!r.ok) return r.json().then(function (j) { throw { status: r.status, body: j }; }, function () { throw { status: r.status, body: null }; });
      var savedTo = r.headers.get("X-Saved-To"), bad = r.headers.get("X-Save-Error");
      return r.blob().then(function (b) {
        var url = URL.createObjectURL(b);
        made = true;
        if (w) w.location = url; else window.open(url, "_blank");
        st.msg.textContent = savedTo ? "PDF saved to " + decodeURIComponent(savedTo) + "."
          : "The PDF opened but was not saved to the invoice folder: " + decodeURIComponent(bad || "unknown error") + ".";
      });
    }).catch(function (e) {
      if (w) w.close();
      st.msg.textContent = "";
      dialog("No PDF", errText(e, "Could not make the PDF."), [["OK", null]]);
    }).then(function () {
      setBusy(false);
      if ((kind || "invoice") === "invoice" && !c.locked && made) { load().catch(function () {}); openCard(c.id, st.opener); }   // the PDF locked it: show the locked card
    });
  }
  function fromDeposit(c, card) {
    if (dirty()) { dialog("Save first", "Save your changes before making the next invoice.", [["OK", null]]); return; }
    api("GET", API + "/drafts/final?from_id=" + c.id + (card ? "&card=true" : "")).then(function (d) { openCard(null, null, d); })
      .catch(function (e) { dialog("Could not start the invoice", errText(e), [["OK", null]]); });
  }
  function depositFromJob() {
    var d = $("iv-dialog"), sel = el("select", { "class": "ctl", "aria-label": "Job" });
    d.textContent = "";
    d.appendChild(el("h3", {}, "Deposit invoice from a job"));
    d.appendChild(el("p", {}, "Pick the job. The card opens with its customer, the project name and the next number; add the lines and save."));
    optionsFor(sel, "jobs", "", "");
    d.appendChild(sel);
    var row = el("div", { "class": "iv-dlg-row" });
    row.appendChild(btn("Cancel", "btn", function () { d.close(); }));
    var go = btn("Open", "btn", function () {
      if (!sel.value) return;
      go.disabled = true;
      api("GET", API + "/drafts/deposit?inquiry_id=" + encodeURIComponent(sel.value)).then(function (x) { d.close(); openCard(null, $("iv-deposit"), x); })
        .catch(function (e) { d.close(); dialog("Could not start the invoice", errText(e), [["OK", null]]); })
        .then(function () { go.disabled = false; });
    });
    row.appendChild(go); d.appendChild(row); d.showModal(); sel.focus();
  }

  /* ---------- wiring ---------- */
  (function () {
    var bg = $("iv-modal-bg"), modal = $("iv-modal");
    modal.setAttribute("role", "dialog"); modal.setAttribute("aria-modal", "true"); modal.setAttribute("aria-labelledby", "iv-title");
    bg.addEventListener("click", function (e) { if (e.target === bg) requestClose(); });
    document.addEventListener("keydown", function (e) {
      if (!cardOpen() || $("iv-dialog").open) return;
      if (e.key === "Escape") { e.preventDefault(); requestClose(); return; }
      if (e.key !== "Tab") return;
      var f = focusables(); if (!f.length) return;
      var inside = modal.contains(document.activeElement);
      if (e.shiftKey && (!inside || document.activeElement === f[0])) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (!inside || document.activeElement === f[f.length - 1])) { e.preventDefault(); f[0].focus(); }
    });
  })();
  $("iv-search").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(reload, 250); });
  function syncFields() {
    var n = Object.keys(FIELD_IDS).filter(function (k) { return $(FIELD_IDS[k]).value.trim() !== ""; }).length;
    $("iv-fields-toggle").textContent = n ? "Search by field (" + n + ")" : "Search by field";
    $("iv-f-clear").disabled = !n;
  }
  function setFieldsOpen(open) {
    $("iv-fields").hidden = !open; $("iv-fields-toggle").setAttribute("aria-expanded", open ? "true" : "false");
    try { localStorage.setItem("hubInvoiceFields", open ? "1" : "0"); } catch (e) { /* private mode */ }
    if (window.queueSticky) window.queueSticky();
  }
  Object.keys(FIELD_IDS).forEach(function (k) {
    $(FIELD_IDS[k]).addEventListener("input", function () { syncFields(); clearTimeout(timer); timer = setTimeout(reload, 250); });
  });
  $("iv-f-clear").addEventListener("click", function () {
    Object.keys(FIELD_IDS).forEach(function (k) { $(FIELD_IDS[k]).value = ""; });
    clearTimeout(timer); syncFields(); reload(); $(FIELD_IDS.number).focus();
  });
  $("iv-fields-toggle").addEventListener("click", function () { setFieldsOpen($("iv-fields").hidden); });
  var savedFields = "1";
  try { savedFields = localStorage.getItem("hubInvoiceFields") || "1"; } catch (e) { /* private mode */ }
  setFieldsOpen(savedFields !== "0"); syncFields();
  ["iv-status", "iv-from", "iv-to"].forEach(function (id) { $(id).addEventListener("change", reload); });
  $("iv-prev").addEventListener("click", function () { st.page -= 1; load(); });
  $("iv-next").addEventListener("click", function () { st.page += 1; load(); });
  $("iv-add").addEventListener("click", function () { openCard(null, $("iv-add")); });
  $("iv-deposit").addEventListener("click", depositFromJob);
  Array.prototype.forEach.call(document.querySelectorAll("#detail-invoices th[data-sort]"), function (th) {
    th.addEventListener("click", function () {
      var k = th.getAttribute("data-sort"); st.desc = st.sort === k ? !st.desc : k === "date"; st.sort = k; st.page = 1; markSort(); load();
    });
  });
  if (window.exportWire) {
    window.exportWire("iv-export", function (fmt) { return API + "/export?format=" + encodeURIComponent(fmt) + "&" + filters().toString(); });
  }
  function reportButton(id, path, file, title) {      // a CSV report of the invoices listed (the lines report, the payment log)
    $(id).addEventListener("click", function () {
      fetch(API + "/" + path + "?format=csv&" + filters().toString(), { credentials: "same-origin" })
        .then(function (r) { if (!r.ok) return r.json().then(function (j) { throw { status: r.status, body: j }; }, function () { throw { status: r.status, body: null }; }); return r.blob(); })
        .then(function (blob) {
          var a = el("a", { href: URL.createObjectURL(blob), download: file });
          document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
        })
        .catch(function (e) { dialog(title, errText(e, "The report could not be made."), [["OK", null]]); });
    });
  }
  reportButton("iv-lines-export", "export-lines", "invoice-lines.csv", "Lines report");
  reportButton("iv-log-export", "export-payment-log", "invoice-payment-log.csv", "Payment log");
  markSort();
  function show() {
    if (st.loaded) { reload(); return; }
    st.loaded = true;
    loadLookups().then(load).catch(function (e) {
      st.loaded = false; $("iv-empty").hidden = false; $("iv-empty").textContent = "Could not load invoices: " + errText(e, "the Hub did not answer.");
    });
  }
  VIEWS.forEach(function (n) { $("iv-tab-" + n).addEventListener("click", function () { setView(n); }); });
  window.addEventListener("hashchange", function () { if (location.hash === "#invoices") show(); });
  if (location.hash === "#invoices") show();
})();
/* end invoice module */

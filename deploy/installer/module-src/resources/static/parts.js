/* parts module */
(function () {
  var API = "/api/dashboard/parts";
  var $ = function (id) { return document.getElementById(id); };
  var st = { page: 1, size: 2000, sort: "cbf", desc: false, look: null, loaded: false, cur: null, initial: "" };
  var GROUPS = [
    ["Details", [["cbf_part_no", "CBF part no", "number"], ["part_type_id", "Type", "type"], ["vendor_id", "Vendor", "vendor"],
                 ["vendor_part_no", "Vendor part no"], ["manufacturer_part_no", "Manufacturer part no"], ["finish_id", "Finish", "finish"],
                 ["part_description", "Description"], ["purpose", "Purpose"], ["website", "Website"]]],
    ["Pricing", [["list_purchase_price", "List purchase price", "money"], ["effective_purchase_price", "Effective purchase price", "money"],
                 ["sales_price", "Sales price", "money"], ["price_uom_id", "Price unit", "uom"], ["price_section", "Price section"],
                 ["finish_multiplier", "Finish multiplier", "int"], ["finish_setup_cost", "Finish setup cost"], ["makeup", "Make-up"],
                 ["standard_warranty", "Standard warranty"], ["extended_warranty", "Extended warranty"],
                 ["extended_warranty_cost", "Extended warranty cost"]]],
    ["Size and stock", [["thickness", "Thickness", "int"], ["width", "Width", "int"], ["breadth", "Breadth", "int"], ["length", "Length", "int"],
                        ["weight", "Weight", "int"], ["weight_uom", "Weight unit"], ["thermal_performance", "Thermal performance"],
                        ["lead_time_days", "Lead time (days)", "int"], ["reorder_level", "Reorder level", "int"],
                        ["target_level", "Target level", "int"], ["minimum_order_quantity", "Minimum order quantity", "int"],
                        ["quantity_per_unit", "Quantity per unit", "int"]]]
  ];
  var NOTES = ["notes", "Notes", "area"];
  var KIND_LIST = { type: "types", vendor: "vendors", uom: "uoms" };
  var ENRICHED = { part_type_id: "part_type", vendor_id: "vendor", finish_id: "finish", price_uom_id: "price_uom" };
  var ACTS = { discontinue: "/discontinue", restore: "/restore" };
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
  function filters() {
    var p = new URLSearchParams(), q = $("pt-search").value.trim();
    if (q) p.set("q", q);
    [["pt-type", "part_type_id"], ["pt-vendor", "vendor_id"], ["pt-finish", "finish_id"]].forEach(function (m) {
      if ($(m[0]).value) p.set(m[1], $(m[0]).value);
    });
    p.set("discontinued", $("pt-disc").value || "no");
    if ($("pt-pricing").checked && $("pt-priced").value) p.set("priced", "true");
    return p;
  }
  function qs() {
    var p = filters();
    p.set("sort", st.sort); p.set("desc", st.desc); p.set("page", st.page); p.set("page_size", st.size);
    return p.toString();
  }
  function money(v) { return v == null || v === "" ? "" : "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
  function has(v) { return v != null && String(v).trim() !== ""; }
  function stamp(t) { return t ? String(t).replace("T", " ").slice(0, 19) : ""; }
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
  function notice(msg) { var n = $("pt-notice"); n.textContent = msg || ""; n.hidden = !msg; }

  /* ---------- lookups ---------- */
  function fillSelect(sel, items, label) {
    var keep = sel.value;
    sel.textContent = "";
    sel.appendChild(el("option", { value: "" }, label));
    items.forEach(function (x) { sel.appendChild(el("option", { value: String(x.id) }, label_of(x))); });
    sel.value = keep;
  }
  function label_of(x) { return x.name || [x.code, x.color || x.description].filter(has).join(" - ") || String(x.id); }
  function loadLookups() {
    return api("GET", API + "/lookups").then(function (l) {
      st.look = l;
      fillSelect($("pt-type"), l.types || [], "All types");
      fillSelect($("pt-vendor"), l.vendors || [], "All vendors");
      fillSelect($("pt-finish"), l.finishes || [], "All finishes");
      notice(l.finishes_error ? "The finish list could not be refreshed from DnM DB; showing the last copy." : "");
    });
  }
  function nameOf(kind, id) {
    var list = kind === "finish" ? st.look.finishes : st.look[KIND_LIST[kind]], i;
    for (i = 0; i < (list || []).length; i++) if (list[i].id === id) return label_of(list[i]);
    return "";
  }

  /* ---------- list ---------- */
  function markSort() {
    Array.prototype.forEach.call(document.querySelectorAll("#detail-parts th[data-sort]"), function (th) {
      var on = th.getAttribute("data-sort") === st.sort;
      th.setAttribute("aria-sort", on ? (st.desc ? "descending" : "ascending") : "none");
    });
  }
  function renderChips(counts) {
    var box = $("pt-chips"), cur = $("pt-type").value;
    box.textContent = "";
    (counts || []).forEach(function (c) {
      var id = c.part_type_id == null ? "" : String(c.part_type_id);
      var b = btn(c.part_type + " (" + c.count + ")", "pt-chip" + (id && id === cur ? " active" : ""), function () {
        $("pt-type").value = id === cur ? "" : id; reload();
      });
      b.setAttribute("aria-pressed", id && id === cur ? "true" : "false");
      if (!id) b.disabled = true;
      box.appendChild(b);
    });
  }
  function load() {
    return api("GET", API + "?" + qs()).then(function (r) {
      var body = $("pt-rows"), items = r.items || [], first = (r.page - 1) * r.page_size;
      body.textContent = "";
      items.forEach(function (p, i) {
        var tr = el("tr", { tabindex: "0", "data-id": String(p.id) });
        if (p.discontinued) tr.className = "pt-muted";
        tr.appendChild(el("td", { "class": "rs" }, String(first + i + 1)));
        var no = el("td", {}, p.cbf_part_no || "");
        if (p.duplicate_number) no.appendChild(el("span", { "class": "pt-dup", title: "Another part has the same number" }, "duplicate"));
        tr.appendChild(no);
        [p.part_type, p.vendor, p.vendor_part_no, p.finish, p.part_description].forEach(function (v) { tr.appendChild(el("td", {}, v || "")); });
        [p.purchase_price, p.sales_price].forEach(function (v) { tr.appendChild(el("td", { "class": "pt-price-col" }, money(v))); });
        tr.addEventListener("click", function () { openCard(p.id, tr); });
        tr.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); openCard(p.id, tr); } });
        body.appendChild(tr);
      });
      var from = items.length ? first + 1 : 0, to = first + items.length;
      $("pt-count").textContent = "Showing " + from + (items.length ? "-" + to : "") + " of " + r.total;
      $("pt-prev").disabled = r.page <= 1; $("pt-next").disabled = to >= r.total;
      $("pt-empty").hidden = items.length > 0; $("pt-empty").textContent = "No parts match these filters.";
      renderChips(r.counts);
      if (window.queueSticky) window.queueSticky();
    });
  }
  // The three lists only offer what still has parts under the other filters (a part number typed in leaves only its vendors and finishes).
  function applyFacets() {
    var seq = st.facetSeq = (st.facetSeq || 0) + 1;
    return api("GET", API + "/facets?" + filters().toString()).then(function (f) {
      if (seq !== st.facetSeq) return;      // a newer search is already on its way
      [["pt-type", "types", "All types", st.look.types], ["pt-vendor", "vendors", "All vendors", st.look.vendors], ["pt-finish", "finishes", "All finishes", st.look.finishes]].forEach(function (m) {
        var sel = $(m[0]), keep = sel.value, ok = {};
        (f[m[1]] || []).forEach(function (id) { ok[String(id)] = true; });
        fillSelect(sel, (m[3] || []).filter(function (x) { return ok[String(x.id)] || String(x.id) === keep; }), m[2]);
        sel.value = keep;
      });
    }).catch(function () { /* the lists stay as they were */ });
  }
  function refresh() { applyFacets(); return load(); }
  function reload() { st.page = 1; refresh().catch(function (e) { $("pt-empty").hidden = false; $("pt-empty").textContent = errText(e, "Could not load parts."); }); }
  // One table for both: the pricing switch only adds the two price columns (and the choice of which parts to list), so nothing else moves.
  function setPricing() {
    var on = $("pt-pricing").checked;
    $("pt-table-view").classList.toggle("pt-pricing", on);
    $("pt-priced").hidden = !on;
    if (!on) $("pt-priced").value = "";
    reload();
  }

  /* ---------- prompts ---------- */
  function dialog(title, message, buttons) {
    var d = $("pt-dialog"); d.textContent = "";
    d.appendChild(el("h3", {}, title));
    (Array.isArray(message) ? message : [message]).forEach(function (m) { d.appendChild(el("p", {}, m)); });
    var row = el("div", { "class": "pt-dlg-row" });
    buttons.forEach(function (b) { row.appendChild(btn(b[0], "btn", function () { d.close(); if (b[1]) b[1](); })); });
    d.appendChild(row); d.showModal();
  }

  /* ---------- card ---------- */
  function cardOpen() { return $("pt-modal-bg").classList.contains("open"); }
  function focusables() {
    return Array.prototype.filter.call($("pt-modal").querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])'),
      function (n) { return !n.disabled && !n.hidden && n.offsetParent !== null; });
  }
  function closeCard() {
    $("pt-modal-bg").classList.remove("open"); st.seq = (st.seq || 0) + 1; st.form = null; st.initial = "";
    var o = st.opener; st.opener = null;
    if (!o || !o.isConnected) o = $("pt-add");
    o.focus();
  }
  function dirty() { return !!st.form && JSON.stringify(collect(st.form)) !== st.initial; }
  function requestClose() {
    if (dirty()) dialog("Discard your changes?", "You have unsaved changes to this part.", [["Keep editing", null], ["Discard", closeCard]]);
    else closeCard();
  }
  function openCard(id, opener) {
    if (!cardOpen()) st.opener = opener || document.activeElement;
    var modal = $("pt-modal"), seq = st.seq = (st.seq || 0) + 1;
    $("pt-modal-bg").classList.add("open"); st.form = null;
    modal.textContent = ""; modal.appendChild(el("p", { "class": "pt-loading", role: "status" }, id ? "Loading..." : "New part"));
    modal.focus();
    (id ? api("GET", API + "/" + id) : Promise.resolve({})).then(function (c) {
      if (seq !== st.seq) return;
      st.cur = c; renderCard(c, !id, null);
    }).catch(function (e) {
      if (seq !== st.seq) return;
      modal.textContent = ""; modal.appendChild(el("p", { role: "alert", "class": "pt-loading" }, errText(e, "Could not open the part.")));
      modal.appendChild(btn("Close", "btn", closeCard));
    });
  }
  function collect(form) {
    var out = {};
    Object.keys(form).forEach(function (k) { out[k] = form[k].value; });
    return out;
  }
  function typed(kind, raw) {
    raw = String(raw).trim();
    if (raw === "") return null;
    if (kind === "type" || kind === "vendor" || kind === "finish" || kind === "uom" || kind === "int" || kind === "money") return Number(raw);
    return raw;
  }
  function shown(c, key, kind) {
    if (kind === "money") return money(c[key]);
    if (kind === "type" || kind === "vendor" || kind === "finish" || kind === "uom") return c[ENRICHED[key]] || (c[key] != null ? nameOf(kind, c[key]) : "");
    return has(c[key]) ? String(c[key]) : "";
  }
  function fieldEl(c, f, errs, draft, form) {
    var key = f[0], kind = f[2], id = "pt-f-" + key, wrap = el("div", { "class": "pt-field" + (kind === "area" ? " wide" : "") });
    var val = draft && draft[key] != null ? draft[key] : (c[key] == null ? "" : String(c[key])), input;
    wrap.appendChild(el("label", { "for": id }, f[1]));
    if (kind === "type" || kind === "vendor" || kind === "uom" || kind === "finish") {
      input = el("select", { id: id, "class": "ctl" });
      input.appendChild(el("option", { value: "" }, ""));
      var opts = kind === "finish" ? st.look.finishes : st.look[KIND_LIST[kind]] || [];
      opts.forEach(function (x) { input.appendChild(el("option", { value: String(x.id) }, label_of(x))); });
      // a stored id missing from the list gets its own option, so the form round-trips it instead of blanking it
      if (val !== "" && !opts.some(function (x) { return String(x.id) === val; })) input.appendChild(el("option", { value: val }, c[ENRICHED[key]] || "(unknown)"));
      input.value = val;
    } else if (kind === "area") {
      input = el("textarea", { id: id, "class": "ctl", rows: "4" }); input.value = val;
    } else {
      input = el("input", { id: id, "class": "ctl", type: kind === "money" || kind === "int" ? "number" : "text" });
      if (kind === "money" || kind === "int") { input.setAttribute("step", "any"); input.setAttribute("inputmode", "decimal"); }
      input.value = val;
    }
    form[key] = input; input.dataset.start = draft ? (c[key] == null ? "" : String(c[key])) : input.value;
    if (kind === "number") {
      var row = el("div", { "class": "pt-inline" }); row.appendChild(input);
      row.appendChild(btn("Generate", "btn sm ghost", function () { generate(form, errBox); }));
      wrap.appendChild(row);
    } else wrap.appendChild(input);
    var errBox = el("div", { "class": "pt-err", id: "pt-e-" + key, role: "alert" }, errs && errs[key] ? errs[key] : "");
    if (errs && errs[key]) input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", errBox.id);
    wrap.appendChild(errBox);
    return wrap;
  }
  function generate(form, errBox) {
    var p = new URLSearchParams(), t = form.part_type_id.value;
    errBox.textContent = "";
    if (!t) { errBox.textContent = "Choose a part type first."; return; }
    p.set("part_type_id", t);
    if (form.vendor_id.value) p.set("vendor_id", form.vendor_id.value);
    if (form.vendor_part_no.value.trim()) p.set("vendor_part", form.vendor_part_no.value.trim());
    if (form.finish_id.value) p.set("finish_id", form.finish_id.value);
    api("GET", API + "/next-number?" + p.toString()).then(function (r) { form.cbf_part_no.value = r.cbf_part_no || ""; })
      .catch(function (e) { errBox.textContent = errText(e, "Could not make a part number."); });
  }

  function box(title, id) {
    var b = el("section", { "class": "pt-box" });
    b.appendChild(el("h4", id ? { id: id } : {}, title));
    return b;
  }
  function renderCard(c, editing, errors, draft) {
    var modal = $("pt-modal"), form = {};
    modal.textContent = ""; st.form = null; st.cur = c;
    var head = el("div", { "class": "modal-head" }), h = el("h3", { id: "pt-title" }, c.cbf_part_no || "New part");
    if (c.part_type) h.appendChild(el("span", { "class": "schip synced" }, c.part_type));
    if (c.discontinued) h.appendChild(el("span", { "class": "schip discarded" }, "Discontinued"));
    head.appendChild(h);
    var x = btn("Close", "btn modal-x", requestClose); x.setAttribute("aria-label", "Close"); x.textContent = "×"; head.appendChild(x);
    modal.appendChild(head);
    var body = el("div", { "class": "m-body m-body--card" });
    GROUPS.concat([["Notes", [NOTES]]]).forEach(function (g) {
      var bx = box(g[0]), grid = el("div", { "class": editing ? "pt-grid" : "pt-grid pt-view" });
      g[1].forEach(function (f) {
        if (editing) { grid.appendChild(fieldEl(c, f, errors, draft, form)); return; }
        var v = shown(c, f[0], f[2]);
        var cell = el("div", { "class": "pt-field" + (f[2] === "area" ? " wide" : "") });
        cell.appendChild(el("div", { "class": "pt-lbl" }, f[1])); cell.appendChild(el("div", { "class": "pt-val" }, v || "—"));
        grid.appendChild(cell);
      });
      bx.appendChild(grid); body.appendChild(bx);
    });
    if (!editing && c.id) { body.appendChild(priceBox(c)); body.appendChild(docsBox(c)); body.appendChild(pictureBox(c)); }
    var parts = [], by1 = has(c.created_by) ? " by " + c.created_by : "", by2 = has(c.modified_by) ? " by " + c.modified_by : "";
    if (c.date_created || by1) parts.push("Created" + (c.date_created ? " " + stamp(c.date_created) : "") + by1 + ".");
    if (c.date_modified || by2) parts.push("Last changed" + (c.date_modified ? " " + stamp(c.date_modified) : "") + by2 + ".");
    if (parts.length) body.appendChild(el("p", { "class": "pt-audit" }, parts.join(" ")));
    modal.appendChild(body);
    var foot = el("div", { "class": "m-foot" });
    if (editing) {
      foot.appendChild(btn("Cancel", "btn ghost", c.id ? function () { renderCard(c, false, null); } : requestClose));
      foot.appendChild(btn("Save", "btn", function () { submit(c, form, false); }));
    } else {
      foot.appendChild(btn("Delete permanently", "btn ghost pt-danger", function () { askDelete(c); }));
      foot.appendChild(btn(c.discontinued ? "Restore" : "Discontinue", "btn ghost", function () { act(c, c.discontinued ? "restore" : "discontinue"); }));
      foot.appendChild(btn("Edit", "btn", function () { renderCard(c, true, null); }));
    }
    modal.appendChild(foot);
    modal.setAttribute("aria-labelledby", "pt-title");
    if (editing) { st.form = form; st.initial = JSON.stringify(collect(form)); }
    var first = editing ? modal.querySelector("input, select, textarea") : null;
    (first || focusables()[0] || modal).focus();
  }
  function pictureBox(c) {
    var b = box("Picture"), usable = has(c.cbf_part_no), msg = el("p", { "class": "pt-err", role: "status" }), holder = el("div", {});
    var input = el("input", { type: "file", accept: "image/jpeg,image/png,image/gif,image/webp,image/bmp", hidden: "hidden" });
    if (c.has_image && usable) {
      var img = el("img", { src: "/api/parts/" + encodeURIComponent(c.cbf_part_no) + "/image", alt: "Picture of " + c.cbf_part_no, "class": "pt-pic" });
      // the picture file can be missing on this PC even when Access lists one: say so instead of a broken icon
      img.addEventListener("error", function () { img.replaceWith(el("p", { "class": "pt-lbl" }, "No picture available")); });
      holder.appendChild(img);
    }
    else holder.appendChild(el("p", { "class": "pt-lbl" }, "No picture"));
    b.appendChild(holder);
    function done(r) { renderCard(r, false, null); refresh().catch(function () {}); }
    var pick = btn(c.has_image ? "Replace picture" : "Add picture", "btn sm", function () { input.value = ""; input.click(); });
    pick.disabled = !usable;
    input.addEventListener("change", function () {
      var f = input.files && input.files[0];
      if (!f) return;
      var fd = new FormData(); fd.append("file", f, f.name);
      msg.textContent = "Uploading...";
      fetch(API + "/" + c.id + "/picture", { method: "POST", body: fd, credentials: "same-origin" }).then(function (r) {
        return r.json().then(function (j) { return { ok: r.ok, j: j }; }, function () { return { ok: r.ok, j: {} }; });
      }).then(function (x) { if (x.ok) done(x.j); else msg.textContent = errText({ body: x.j }, "The picture was not saved."); },
              function () { msg.textContent = "The connection was lost, so the picture was not saved."; });
    });
    b.appendChild(pick);
    if (c.has_image && usable) {
      b.appendChild(btn("Remove picture", "btn sm ghost", function () {
        dialog("Remove the picture?", "The picture file is moved to the _removed folder inside the pictures folder, so it can be put back.", [["Cancel", null], ["Remove", function () {
          api("DELETE", API + "/" + c.id + "/picture").then(done).catch(function (e) { dialog("Not removed", errText(e, "The picture was not removed."), [["OK", null]]); });
        }]]);
      }));
    }
    if (!usable) b.appendChild(el("p", { "class": "pt-lbl" }, "Give the part a CBF part number to add a picture."));
    b.appendChild(input); b.appendChild(msg);
    return b;
  }

  /* ---------- price history ---------- */
  function priceChart(rows) {
    var pts = rows.filter(function (r) { return r.doc_type_id === 7 && r.unit_price > 0 && r.doc_date; })
      .sort(function (a, b) { return a.doc_date < b.doc_date ? -1 : a.doc_date > b.doc_date ? 1 : 0; });
    if (pts.length < 2) return null;
    var NS = "http://www.w3.org/2000/svg", uid = "pt-g" + Math.random().toString(36).slice(2, 8);
    var wrap = el("div", { "class": "pt-hchart" }), tip = el("div", { "class": "pt-tip", role: "status", "aria-live": "polite" });
    tip.hidden = true;
    var svg = null, geo = null, act = pts.length - 1, drawn = false, lastW = 0;
    function s(tag, a) { var n = document.createElementNS(NS, tag); Object.keys(a || {}).forEach(function (k) { n.setAttribute(k, a[k]); }); return n; }
    function mon(d) { return new Date(d).toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" }); }
    var t0 = Date.parse(pts[0].doc_date), t1 = Date.parse(pts[pts.length - 1].doc_date) || t0 + 1;
    var lo = Math.min.apply(null, pts.map(function (p) { return p.unit_price; })), hi = Math.max.apply(null, pts.map(function (p) { return p.unit_price; }));
    if (hi === lo) { hi += 1; lo = Math.max(0, lo - 1); }
    var pad = (hi - lo) * 0.18; hi += pad; lo = Math.max(0, lo - pad);

    function showTip(i) {
      act = i; var p = pts[i], g = geo; if (!g) return;
      var pt = g.pt[i];
      g.guide.setAttribute("x1", pt.x); g.guide.setAttribute("x2", pt.x); g.guide.style.opacity = "1";
      g.ring.setAttribute("cx", pt.x); g.ring.setAttribute("cy", pt.y); g.ring.style.opacity = "1";
      tip.textContent = "";
      tip.appendChild(el("div", { "class": "pt-tip-price" }, money(p.unit_price)));
      tip.appendChild(el("div", { "class": "pt-tip-line" }, [p.doc_date, p.doc_no ? "Invoice " + p.doc_no : ""].filter(has).join("  ·  ")));
      if (has(p.vendor)) tip.appendChild(el("div", { "class": "pt-tip-line" }, p.vendor));
      var prev = i ? pts[i - 1].unit_price : null, d = prev == null ? null : p.unit_price - prev, bits = ["Qty " + p.qty];
      tip.appendChild(el("div", { "class": "pt-tip-line" }, bits.join("")));
      if (d == null) tip.appendChild(el("div", { "class": "pt-tip-chg" }, "First invoice"));
      else if (Math.abs(d) < 0.005) tip.appendChild(el("div", { "class": "pt-tip-chg" }, "No change from the previous invoice"));
      else tip.appendChild(el("div", { "class": "pt-tip-chg " + (d > 0 ? "up" : "down") }, (d > 0 ? "\u25B2 +" : "\u25BC -") + money(Math.abs(d)) + " (" + (d > 0 ? "+" : "") + (d / prev * 100).toFixed(1) + "%) vs previous"));
      tip.hidden = false;
      var w = tip.offsetWidth, h = tip.offsetHeight;
      tip.style.left = Math.max(4, Math.min(g.W - w - 4, pt.x - w / 2)) + "px";
      tip.style.top = (pt.y - h - 14 < 0 ? pt.y + 16 : pt.y - h - 14) + "px";
    }
    function hideTip() { tip.hidden = true; if (geo) { geo.guide.style.opacity = "0"; geo.ring.style.opacity = "0"; } }

    function render() {
      var W = wrap.clientWidth; if (!W) return;
      lastW = W;
      var H = W < 420 ? 190 : 230, L = 56, R = 22, T = 26, B = 30, base = H - B;
      function X(d) { return L + (Date.parse(d) - t0) / (t1 - t0) * (W - L - R); }
      function Y(v) { return T + (hi - v) / (hi - lo) * (base - T); }
      if (svg) svg.remove();
      svg = s("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, "class": "pt-chart", tabindex: "0", role: "img",
        "aria-label": "Vendor invoice unit price over time, " + pts.length + " invoices, from " + money(pts[0].unit_price) + " on " + pts[0].doc_date + " to " + money(pts[pts.length - 1].unit_price) + " on " + pts[pts.length - 1].doc_date + ". Use the left and right arrow keys to step through the invoices." });
      var defs = s("defs"), gr = s("linearGradient", { id: uid, x1: 0, y1: 0, x2: 0, y2: 1 });
      gr.appendChild(s("stop", { offset: "0%", "stop-color": "var(--brand)", "stop-opacity": "0.28" }));
      gr.appendChild(s("stop", { offset: "100%", "stop-color": "var(--brand)", "stop-opacity": "0" }));
      defs.appendChild(gr); svg.appendChild(defs);
      for (var k = 0; k <= 3; k++) {
        var v = lo + (hi - lo) * k / 3, yy = Y(v);
        svg.appendChild(s("line", { x1: L, x2: W - R, y1: yy, y2: yy, "class": "pt-cgrid" }));
        var yt = s("text", { x: L - 8, y: yy + 4, "text-anchor": "end", "class": "pt-ctext" }); yt.textContent = "$" + v.toFixed(2); svg.appendChild(yt);
      }
      for (var j = 0; j < 4; j++) {
        var td = t0 + (t1 - t0) * j / 3, xt = s("text", { x: L + (W - L - R) * j / 3, y: H - 8, "text-anchor": j === 0 ? "start" : j === 3 ? "end" : "middle", "class": "pt-ctext" });
        xt.textContent = mon(td); svg.appendChild(xt);
      }
      var pt = pts.map(function (p) { return { x: X(p.doc_date), y: Y(p.unit_price) }; });
      var line = pt.map(function (q, i) { return (i ? "L" : "M") + q.x.toFixed(1) + " " + q.y.toFixed(1); }).join(" ");
      svg.appendChild(s("path", { d: line + " L" + pt[pt.length - 1].x.toFixed(1) + " " + base + " L" + pt[0].x.toFixed(1) + " " + base + " Z", fill: "url(#" + uid + ")", "class": "pt-carea" + (drawn ? "" : " draw") }));
      var guide = s("line", { x1: 0, x2: 0, y1: T, y2: base, "class": "pt-cguide" }); svg.appendChild(guide);
      svg.appendChild(s("path", { d: line, pathLength: "1", "class": "pt-cline" + (drawn ? "" : " draw") }));
      pt.forEach(function (q, i) {
        var end = i === 0 || i === pt.length - 1;
        svg.appendChild(s("circle", { cx: q.x, cy: q.y, r: end ? 5.5 : 4, "class": "pt-cdot" + (end ? " end" : "") }));
      });
      [[0, "start"], [pt.length - 1, "end"]].forEach(function (e) {
        var q = pt[e[0]], nb = pt[e[0] === 0 ? 1 : e[0] - 1], below = e[0] === 0 ? nb.y < q.y : nb.y > q.y;   // keep the label on the side the line is not
        var lb = s("text", { x: q.x, y: below ? q.y + 21 : q.y - 11, "text-anchor": e[1], "class": "pt-cval" }); lb.textContent = money(pts[e[0]].unit_price); svg.appendChild(lb);
      });
      var ring = s("circle", { cx: 0, cy: 0, r: 8, "class": "pt-cring" }); svg.appendChild(ring);
      var hit = s("rect", { x: L, y: 0, width: W - L - R, height: H, fill: "transparent", "class": "pt-chit" }); svg.appendChild(hit);
      geo = { W: W, pt: pt, guide: guide, ring: ring };
      function nearest(e) {
        var r = svg.getBoundingClientRect(), x = e.clientX - r.left, bi = 0, bd = 1e9;
        pt.forEach(function (q, i) { var d = Math.abs(q.x - x); if (d < bd) { bd = d; bi = i; } });
        return bi;
      }
      hit.addEventListener("pointermove", function (e) { showTip(nearest(e)); });
      hit.addEventListener("pointerdown", function (e) { showTip(nearest(e)); });
      svg.addEventListener("pointerleave", function (e) { if (e.pointerType !== "touch") hideTip(); });
      svg.addEventListener("focus", function () { showTip(act); });
      svg.addEventListener("blur", hideTip);
      svg.addEventListener("keydown", function (e) {
        var n = e.key === "ArrowLeft" ? act - 1 : e.key === "ArrowRight" ? act + 1 : e.key === "Home" ? 0 : e.key === "End" ? pts.length - 1 : null;
        if (n == null) return; e.preventDefault(); showTip(Math.max(0, Math.min(pts.length - 1, n)));
      });
      wrap.insertBefore(svg, tip); drawn = true; tip.hidden = true;
    }
    wrap.appendChild(tip);
    if (window.ResizeObserver) new ResizeObserver(function () { if (wrap.clientWidth && wrap.clientWidth !== lastW) render(); }).observe(wrap);
    return { el: wrap, render: render };
  }

  function priceBox(c) {
    var b = box("Price history"), msg = el("p", { "class": "pt-lbl", role: "status" }, "Loading..."), kpis = el("div", { "class": "pt-kpis" }), steps = el("p", { "class": "pt-hsteps" });
    var all = el("input", { type: "checkbox", id: "pt-hall" }), lab = el("label", { "class": "pt-hall", "for": "pt-hall" }, "Show unpriced documents (quote requests, POs, packing lists)");
    var tbl = el("table", { "class": "pt-htable" }), body = el("tbody"), data = null, view = "graph", chart = null;
    var holder = el("div", {}), wrap = el("div", { "class": "pt-hwrap" }), row = el("div", {}), tabs = el("div", { "class": "pt-hview", role: "group", "aria-label": "Show the price history as" }), tabBtn = {};
    [["graph", "Graph"], ["table", "Table"]].forEach(function (m) {
      tabBtn[m[0]] = btn(m[1], "btn sm ghost", function () { view = m[0]; showView(); });
      tabs.appendChild(tabBtn[m[0]]);
    });
    function showView() {
      if (!chart) view = "table";
      tabs.hidden = !chart; holder.hidden = view !== "graph"; wrap.hidden = row.hidden = view !== "table";
      steps.hidden = view !== "graph" || !steps.textContent;
      msg.hidden = view === "graph" && !!chart;
      Object.keys(tabBtn).forEach(function (k) { tabBtn[k].setAttribute("aria-pressed", String(k === view)); tabBtn[k].classList.toggle("on", k === view); });
      if (chart && view === "graph") chart.render();
    }
    function kpi(label, r, extra) {
      var k = el("div", { "class": "pt-kpi" });
      k.appendChild(el("div", { "class": "pt-kpi-l" }, label));
      var v = el("div", { "class": "pt-kpi-v" }, money(r.unit_price)); if (extra) v.appendChild(extra); k.appendChild(v);
      k.appendChild(el("div", { "class": "pt-kpi-m" }, [r.doc_date, r.doc_no ? "Invoice " + r.doc_no : ""].filter(has).join("  ·  ")));
      var more = [r.vendor, r.qty != null ? "Qty " + r.qty : ""].filter(has).join("  ·  "); if (more) k.appendChild(el("div", { "class": "pt-kpi-m" }, more));
      return k;
    }
    function draw() {
      body.textContent = ""; var n = 0;
      (data ? data.rows : []).forEach(function (r) {
        if (!all.checked && !(r.unit_price > 0)) return;
        n++; var tr = el("tr");
        [r.doc_date, r.doc_type, null, r.qty, r.doc_no, r.vendor].forEach(function (v, i) {
          tr.appendChild(el("td", i === 2 || i === 3 ? { style: "text-align:right" } : {}, i === 2 ? (r.unit_price > 0 ? money(r.unit_price) : "") : (v == null ? "" : String(v))));
        });
        body.appendChild(tr);
      });
      tbl.hidden = !n; msg.textContent = n ? "" : (data && data.rows.length ? "No priced documents. Tick the box to see the unpriced ones." : "No purchase documents use this part yet.");
    }
    all.addEventListener("change", draw);
    var hr = el("tr"); ["Date", "Type", "Unit price", "Qty", "Number", "Vendor"].forEach(function (h) { hr.appendChild(el("th", { scope: "col" }, h)); });
    tbl.appendChild(el("thead")).appendChild(hr); tbl.appendChild(body); tbl.hidden = true;
    api("GET", API + "/" + c.id + "/price-history").then(function (r) {
      data = r; var s = r.summary;
      if (s.latest) {
        var chip = null;
        if (s.first && s.invoice_count > 1) chip = el("span", { "class": "pt-chg " + (s.change_pct > 0 ? "up" : s.change_pct < 0 ? "down" : "") }, (s.change_pct > 0 ? "\u25B2 +" : s.change_pct < 0 ? "\u25BC " : "") + s.change_pct + "% since first");
        if (s.invoice_count > 1) kpis.appendChild(kpi("First purchase", s.first));
        kpis.appendChild(kpi(s.invoice_count > 1 ? "Latest purchase" : "Only purchase", s.latest, chip));
        if (s.steps.length > 1) steps.textContent = "Price steps: " + s.steps.map(function (x) { return money(x.unit_price); }).join("  \u203A  ");
      }
      chart = priceChart(r.rows); if (chart) holder.appendChild(chart.el);
      draw(); showView();
    }).catch(function (e) { msg.textContent = errText(e, "Could not load the price history."); });
    wrap.appendChild(tbl); row.appendChild(all); row.appendChild(lab);
    b.appendChild(kpis); b.appendChild(steps); b.appendChild(tabs); b.appendChild(holder); b.appendChild(msg); b.appendChild(wrap); b.appendChild(row);
    tabs.hidden = true; holder.hidden = true; steps.hidden = true; wrap.hidden = row.hidden = true;
    return b;
  }

  /* ---------- documents ---------- */
  function docsBox(c) {
    var b = box("Documents"), usable = has(c.cbf_part_no), msg = el("p", { "class": "pt-err", role: "status" }), list = el("ul", { "class": "pt-docs" });
    var input = el("input", { type: "file", multiple: "multiple", hidden: "hidden" });
    var drop = el("div", { "class": "pt-drop", tabindex: usable ? "0" : "-1", role: "button" }, usable ? "Drop files here or choose files" : "Give the part a CBF part number to add documents.");
    var add = btn("Add", "btn sm", pick); add.disabled = !usable;
    function pick() { if (usable) { input.value = ""; input.click(); } }
    function render(items) {
      list.textContent = "";
      if (!items.length) list.appendChild(el("li", { "class": "pt-lbl" }, "No documents."));
      items.forEach(function (d) {
        var li = el("li", {}), base = API + "/" + c.id + "/documents/" + d.id + "/download";
        li.appendChild(el("span", { "class": "pt-docname" }, d.name + (d.size != null ? " (" + Math.max(1, Math.round(d.size / 1024)) + " KB)" : "")));
        var acts = el("span", { "class": "pt-docacts" });
        acts.appendChild(el("a", { "class": "btn sm ghost", href: base + "?inline=1", target: "_blank", rel: "noopener noreferrer" }, "View"));
        acts.appendChild(el("a", { "class": "btn sm ghost", href: base, download: d.name }, "Download"));
        acts.appendChild(btn("Delete", "btn sm ghost", function () {
          dialog("Delete " + d.name + "?", "This removes the file from the shared folder.", [["Cancel", null], ["Delete", function () {
            api("DELETE", API + "/" + c.id + "/documents/" + d.id).then(refreshDocs)
              .catch(function (e) { msg.textContent = errText(e, "Could not delete " + d.name + "."); });
          }]]);
        }));
        li.appendChild(acts); list.appendChild(li);
      });
    }
    function refreshDocs() {
      if (!usable) { render([]); return Promise.resolve(); }
      return api("GET", API + "/" + c.id + "/documents").then(function (r) { render(r.items || []); })
        .catch(function (e) { msg.textContent = errText(e, "Could not load documents."); });
    }
    function upload(files) {
      files = Array.prototype.slice.call(files || []);
      if (!usable || !files.length) return;
      var errs = [];
      msg.textContent = "Uploading...";
      (function next() {
        if (!files.length) { msg.textContent = errs.join(" "); refreshDocs(); return; }
        var f = files.shift(), fd = new FormData(); fd.append("file", f, f.name);
        fetch(API + "/" + c.id + "/documents", { method: "POST", body: fd, credentials: "same-origin" }).then(function (r) {
          return r.ok ? null : r.json().then(function (j) { return errText({ body: j }, f.name + " was not saved."); }, function () { return f.name + " was not saved."; });
        }, function () { return f.name + ": the connection was lost."; }).then(function (err) { if (err) errs.push(err); next(); });
      })();
    }
    input.addEventListener("change", function () { upload(input.files); });
    drop.addEventListener("click", pick);
    drop.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
    ["dragenter", "dragover"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { upload(e.dataTransfer && e.dataTransfer.files); });
    b.appendChild(drop); b.appendChild(add); b.appendChild(input); b.appendChild(msg); b.appendChild(list);
    refreshDocs();
    return b;
  }

  /* ---------- saving ---------- */
  function submit(c, form, force) {
    var raw = collect(form), values = {}, n = 0;
    Object.keys(form).forEach(function (k) {
      var kind = null;
      GROUPS.concat([["", [NOTES]]]).forEach(function (g) { g[1].forEach(function (f) { if (f[0] === k) kind = f[2]; }); });
      var was = form[k].dataset.start;  // the form's own starting value, so an untouched field is never sent
      if (c.id ? raw[k] !== was : raw[k].trim() !== "") { values[k] = typed(kind, raw[k]); n += 1; }
    });
    if (c.id && !n) { renderCard(c, false, null); return; }
    var req = c.id ? api("PUT", API + "/" + c.id, { values: values, expected_modified: c.date_modified, force: force })
                   : api("POST", API, { values: values, force: force });
    req.then(function (r) { renderCard(r, false, null); refresh().catch(function () {}); }).catch(function (e) {
      var d = (e && e.body && e.body.detail) || {};
      if (e.status === 409 && d.code === "duplicate_part_number") {
        var m = d.matches || [];
        dialog("Another part already uses this part number", m.map(function (x) { return (x.cbf_part_no || "") + (x.part_description ? " - " + x.part_description : ""); }).concat(["Save it anyway?"]), [
          ["Save anyway", function () { submit(c, form, true); }],
          ["Open existing", function () { if (m[0]) openCard(m[0].id); }],
          ["Back", null]]);
      } else if (e.status === 409 && d.code === "conflict") {
        dialog("Changed by someone else", d.message || "This part was changed. Reload it and try again.", [["Reload", function () { openCard(c.id); }]]);
      } else if (e.status === 422 && d.fields) renderCard(c, true, d.fields, raw);
      else dialog("Not saved", errText(e), [["OK", null]]);
    });
  }
  function act(c, what) {
    api("POST", API + "/" + c.id + ACTS[what]).then(function (r) { renderCard(r, false, null); refresh().catch(function () {}); })
      .catch(function (e) { dialog("Not saved", errText(e), [["OK", null]]); });
  }
  function askDelete(c) {
    api("GET", API + "/" + c.id + "/references").then(function (r) {
      var refs = r.refs || [];
      if (refs.length) {
        dialog("Cannot delete", ["This part is in use:"].concat(refs.map(function (x) { return /\d/.test(x.where) ? x.where : x.where + ": " + x.count; }))
          .concat(["Discontinue it instead."]), [["OK", null]]);
      } else {
        dialog("Delete permanently?", "Delete permanently? This cannot be undone.", [["Cancel", null], ["Delete", function () {
          api("DELETE", API + "/" + c.id).then(function () { closeCard(); refresh().catch(function () {}); })
            .catch(function (e) { dialog("Not deleted", errText(e), [["OK", null]]); });
        }]]);
      }
    }).catch(function (e) { dialog("Could not check", errText(e), [["OK", null]]); });
  }

  /* ---------- wiring ---------- */
  (function () {
    var bg = $("pt-modal-bg"), modal = $("pt-modal");
    modal.setAttribute("role", "dialog"); modal.setAttribute("aria-modal", "true"); modal.setAttribute("aria-labelledby", "pt-title");
    bg.addEventListener("click", function (e) { if (e.target === bg) requestClose(); });
    document.addEventListener("keydown", function (e) {
      if (!cardOpen() || $("pt-dialog").open) return;
      if (e.key === "Escape") { e.preventDefault(); requestClose(); return; }
      if (e.key !== "Tab") return;
      var f = focusables(); if (!f.length) return;
      var inside = modal.contains(document.activeElement);
      if (e.shiftKey && (!inside || document.activeElement === f[0])) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (!inside || document.activeElement === f[f.length - 1])) { e.preventDefault(); f[0].focus(); }
    });
  })();
  $("pt-search").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(reload, 250); });
  ["pt-type", "pt-vendor", "pt-finish", "pt-disc", "pt-priced"].forEach(function (id) { $(id).addEventListener("change", reload); });
  $("pt-prev").addEventListener("click", function () { st.page -= 1; load(); });
  $("pt-next").addEventListener("click", function () { st.page += 1; load(); });
  $("pt-add").addEventListener("click", function () { openCard(null, $("pt-add")); });
  $("pt-hardware").addEventListener("click", function () {
    var w = window.open("", "_blank");   // opened now, while the click still counts, so a popup blocker lets it through
    fetch(API + "/hardware-price-sheet?format=pdf", { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) return r.json().then(function (j) { throw { status: r.status, body: j }; }, function () { throw { status: r.status, body: null }; });
      return r.blob().then(function (b) { var u = URL.createObjectURL(b); if (w) w.location = u; else window.open(u, "_blank"); });
    }).catch(function (e) { if (w) w.close(); dialog("No price sheet", errText(e, "Could not make the price sheet."), [["OK", null]]); });
  });
  /* ---------- duplicates: same part number on more than one row; the oldest row is the original ---------- */
  var DUP_COLS = [["Part no", "cbf_part_no"], ["Vendor part no", "vendor_part_no"], ["Description", "part_description"], ["Type", "part_type"],
                  ["Vendor", "vendor"], ["Finish", "finish"], ["List price", "list_purchase_price", "money"], ["Sales price", "sales_price", "money"]];
  function dupBubble(n) { var b = $("pt-dups-n"); b.textContent = n > 99 ? "99+" : String(n); b.hidden = !n; }
  function loadDupCount() {
    if (!$("pt-dups")) return Promise.resolve();              // a worker's page has no Duplicates button
    return api("GET", API + "/duplicates/count").then(function (j) { dupBubble(j.count); }).catch(function () { /* the button works without the bubble */ });
  }
  function usesText(c) {
    var k = Object.keys(c.uses || {});
    return k.length ? k.map(function (a) { return c.uses[a] + " " + a; }).join(", ") : "not used";
  }
  function dupMovedText(r) {
    var parts = Object.keys(r.moved || {}).map(function (t) { return r.moved[t] + " " + ({ T_PurchaseDocDetails: "purchase lines", T_MTODocDetails: "MTO lines", T_InventoryLog: "inventory counts" })[t]; });
    return (r.total || 0) + " use" + (r.total === 1 ? "" : "s") + " switched (" + parts.join(", ") + ").";
  }
  function dupRow(c, original, g) {
    var tr = el("tr", original ? { "class": "pt-dup-orig" } : {});
    var first = el("td", {}, original ? "Original" : "Duplicate");
    tr.appendChild(first);
    DUP_COLS.forEach(function (col) {
      var v = c[col[1]], td = el("td", col[2] ? { "class": "num" } : {}, col[2] === "money" ? money(v) : (v == null ? "" : String(v)));
      if (!original && g.original[col[1]] !== c[col[1]]) td.classList.add("pt-dup-diff");     // a value that differs from the original's
      tr.appendChild(td);
    });
    tr.appendChild(el("td", {}, c.discontinued ? "Yes" : "No"));
    var used = el("td", {}, usesText(c) + " ");
    if (c.used_total) used.appendChild(btn("Documents", "btn sm ghost", function () { dupDocs(tr, c); }));
    tr.appendChild(used);
    if (!original) first.appendChild(btn("Switch", "btn sm", function () {
      dialog("Switch " + c.cbf_part_no + " (entry " + c.id + ") to the original (entry " + g.original.id + ")?",
        ["Everything that uses this duplicate (" + usesText(c) + ") will use the original instead. This cannot be undone from here.", "The duplicate stays in the parts list, unused."],
        [["Cancel", null], ["Switch", function () { dupSwitch(c, g); }]]);
    }));
    return tr;
  }
  function dupLink(label, go) {
    var a = btn(label, "pt-dup-link", function () { $("pt-dups-dialog").close(); go(); });
    return a;
  }
  function dupSection(title, sec, make) {
    var box = el("div", { "class": "pt-dup-docs-sec" });
    box.appendChild(el("h4", {}, title + " (" + sec.total + ")"));
    if (!sec.items.length) box.appendChild(el("p", { "class": "note" }, "None."));
    var ul = el("ul");
    sec.items.forEach(function (x) { var li = el("li"); li.appendChild(make(x)); ul.appendChild(li); });
    box.appendChild(ul);
    if (sec.total > sec.items.length) box.appendChild(el("p", { "class": "note" }, "Newest " + sec.items.length + " shown."));
    return box;
  }
  function dupDocs(tr, c) {          // the documents that use this part, each one a link that opens it
    var next = tr.nextElementSibling;
    if (next && next.classList.contains("pt-dup-docs")) { next.remove(); return; }
    var row = el("tr", { "class": "pt-dup-docs" }), td = el("td", { colspan: String(DUP_COLS.length + 3) }, "Loading...");
    row.appendChild(td); tr.after(row);
    api("GET", API + "/duplicates/" + c.id + "/documents").then(function (d) {
      td.textContent = "";
      var grid = el("div", { "class": "pt-dup-docs-grid" });
      grid.appendChild(dupSection("Purchase documents", d.purchasing, function (x) {
        return dupLink((x.doc_code || x.doc_type) + " " + x.doc_no + " · " + x.date + " · " + x.status + " · qty " + x.qty, function () { window.hubOpenPurchase(x.doc_id); });
      }));
      grid.appendChild(dupSection("MTO documents", d.mto, function (x) {
        return dupLink("MTO " + x.doc_id + (x.job ? " · " + x.job : "") + " · " + x.date + " · " + (x.status === "Close" ? "Closed" : x.status) + " · asked " + x.requested + ", pulled " + x.pulled,
          function () { window.hubOpenMto(x.doc_id); });
      }));
      grid.appendChild(dupSection("Inventory counts", d.inventory, function (x) {
        return dupLink(x.date + " · counted " + x.qty + (x.lines > 1 ? " (" + x.lines + " lines)" : ""), function () { window.hubOpenInventory(x.date); });
      }));
      td.appendChild(grid);
    }).catch(function (e) { td.textContent = errText(e, "Could not load the documents."); });
  }
  function dupSwitch(c, g) {
    api("POST", API + "/duplicates/switch", { duplicate_id: c.id, original_id: g.original.id })
      .then(function (r) { dupOpen(dupMovedText(r)); loadDupCount(); })
      .catch(function (e) { dialog("Not switched", errText(e, "Nothing was changed."), [["OK", null]]); });
  }
  function dupSwitchAll(n) {
    dialog("Switch all " + n + " duplicate" + (n === 1 ? "" : "s") + " to their originals?",
      ["Every purchase line, MTO line and inventory count that uses a duplicate will use its original (the oldest entry with that part number) instead. This cannot be undone from here."],
      [["Cancel", null], ["Switch all", function () {
        api("POST", API + "/duplicates/switch-all", {})
          .then(function (r) { dupOpen(r.switched + " duplicate" + (r.switched === 1 ? "" : "s") + " switched: " + dupMovedText(r)); loadDupCount(); })
          .catch(function (e) { dialog("Not switched", errText(e, "Nothing was changed."), [["OK", null]]); });
      }]]);
  }
  function dupOpen(message) {
    var d = $("pt-dups-dialog");
    api("GET", API + "/duplicates").then(function (j) {
      d.textContent = "";
      var head = el("div", { "class": "pt-dups-head" });
      head.appendChild(el("h3", { id: "pt-dups-title" }, "Duplicate parts (" + j.count + ")"));
      var tools = el("div", {});
      if (j.count) tools.appendChild(btn("Switch all", "btn", function () { dupSwitchAll(j.count); }));
      tools.appendChild(btn("Close", "btn ghost", function () { d.close(); }));
      head.appendChild(tools);
      d.appendChild(head);
      d.appendChild(el("p", { "class": "note" }, "Each part number below is used by more than one entry. The oldest entry is the original. Changed values are highlighted. " + j.note));
      if (message) d.appendChild(el("p", { "class": "pt-dups-done", role: "status" }, message));
      if (!j.groups.length) d.appendChild(el("p", {}, "No duplicate parts."));
      j.groups.forEach(function (g) {
        var wrap = el("div", { "class": "tablewrap" }), table = el("table", { "class": "pt-dups-table" }), hr = el("tr");
        ["", ].concat(DUP_COLS.map(function (c) { return c[0]; }), ["Discontinued", "Used in"]).forEach(function (h) { hr.appendChild(el("th", {}, h)); });
        table.appendChild(el("thead")).appendChild(hr);
        var body = el("tbody");
        body.appendChild(dupRow(g.original, true, g));
        g.duplicates.forEach(function (c) { body.appendChild(dupRow(c, false, g)); });
        table.appendChild(body); wrap.appendChild(table); d.appendChild(wrap);
      });
      if (!d.open) d.showModal();
    }).catch(function (e) { dialog("Duplicates unavailable", errText(e, "Could not load the duplicate parts."), [["OK", null]]); });
  }
  if ($("pt-dups")) $("pt-dups").addEventListener("click", function () { dupOpen(""); });
  $("pt-pricing").addEventListener("change", setPricing);
  Array.prototype.forEach.call(document.querySelectorAll("#detail-parts th[data-sort]"), function (th) {
    th.addEventListener("click", function () {
      var k = th.getAttribute("data-sort"); st.desc = st.sort === k ? !st.desc : false; st.sort = k; st.page = 1; markSort(); load();
    });
  });
  if (window.exportWire) {
    window.exportWire("pt-export", function (fmt) { return API + "/price-list/export?view=" + ($("pt-pricing").checked ? "price" : "list") + "&format=" + encodeURIComponent(fmt) + "&" + filters().toString(); });
  }
  markSort();
  function show() {
    if (st.loaded) { reload(); loadDupCount(); return; }
    st.loaded = true;
    loadDupCount();
    loadLookups().then(refresh).catch(function (e) {
      st.loaded = false; $("pt-empty").hidden = false; $("pt-empty").textContent = "Could not load parts: " + errText(e, "the Hub did not answer.");
    });
  }
  window.addEventListener("hashchange", function () { if (location.hash === "#parts") show(); });
  if (location.hash === "#parts") show();
})();
/* end parts module */

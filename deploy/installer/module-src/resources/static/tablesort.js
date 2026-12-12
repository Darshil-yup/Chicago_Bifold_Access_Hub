/* Sortable table headers, everywhere: every header of a read-only table becomes a button with an arrow (two arrows = sortable,
   one = the active direction) and aria-sort. Tables that sort on the server (a th with data-sort) keep their own handler: the
   button's click bubbles to it. Every other table is sorted here, in the browser; it stays sorted when the page reloads its rows.
   Tables with fields in their rows (editable grids) are left alone. */
(function () {
  var CSS = ".tsort{display:inline-flex;align-items:center;gap:6px;margin:0;padding:0;border:0;background:none;color:inherit;font:inherit;" +
    "letter-spacing:inherit;text-transform:inherit;cursor:pointer;text-align:inherit}" +
    ".tsort:hover{color:var(--text,inherit)}.tsort:focus-visible{outline:2px solid var(--brand,#0b4a8f);outline-offset:3px;border-radius:3px}" +
    ".tsort::after{content:'';flex:none;width:10px;height:15px;background:currentColor;opacity:.6;" +
    "-webkit-mask:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 8 12'%3E%3Cpath d='M4 0l4 5H0zM4 12L0 7h8z'/%3E%3C/svg%3E\") center/contain no-repeat;" +
    "mask:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 8 12'%3E%3Cpath d='M4 0l4 5H0zM4 12L0 7h8z'/%3E%3C/svg%3E\") center/contain no-repeat}" +
    "th[aria-sort=ascending] .tsort,th[aria-sort=descending] .tsort{color:var(--brand,#0b4a8f)}" +
    "th[aria-sort=ascending] .tsort::after{opacity:1;-webkit-mask-image:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 8 12'%3E%3Cpath d='M4 3l4 6H0z'/%3E%3C/svg%3E\");" +
    "mask-image:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 8 12'%3E%3Cpath d='M4 3l4 6H0z'/%3E%3C/svg%3E\")}" +
    "th[aria-sort=descending] .tsort::after{opacity:1;-webkit-mask-image:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 8 12'%3E%3Cpath d='M4 9L0 3h8z'/%3E%3C/svg%3E\");" +
    "mask-image:url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 8 12'%3E%3Cpath d='M4 9L0 3h8z'/%3E%3C/svg%3E\")}" +
    ".tsort:hover::after{opacity:1}" +
    "th[aria-sort=ascending],th[aria-sort=descending]{background:rgba(11,74,143,.09);box-shadow:inset 0 -3px 0 var(--brand,#0b4a8f)}" +
    "@media (max-width:720px){.tsort{min-height:40px}}";
  var st = document.createElement("style"); st.textContent = CSS; document.head.appendChild(st);

  var SKIP_HEAD = /^(#|actions?|select|open|edit)?$/i;      // no sorting on a row number, a button column or an empty header

  function rowsOf(tbody) { return Array.prototype.filter.call(tbody.children, function (r) { return r.tagName === "TR"; }); }
  function isDetail(r) { return r.cells.length === 1 && r.cells[0].colSpan > 1; }   // an opened row's extra lines travel with the row above
  function editable(table) { return !!table.querySelector("tbody input:not([type=checkbox]):not([type=radio]), tbody select, tbody textarea"); }

  function unwrap(th) {
    var b = th.querySelector(":scope > .tsort");
    if (!b) return;
    while (b.firstChild) th.insertBefore(b.firstChild, b);
    b.remove(); th.removeAttribute("data-ts");
    if (th.getAttribute("aria-sort") === "none" && !th.hasAttribute("data-sort")) th.removeAttribute("aria-sort");
  }

  function key(text) {
    var s = String(text || "").replace(/\s+/g, " ").trim();
    if (!s || s === "—" || s === "-") return { e: 1 };
    var n = s.replace(/[$,%\s]/g, "").replace(/^\((.*)\)$/, "-$1");
    if (/^-?\d+(\.\d+)?$/.test(n)) return { n: parseFloat(n) };
    if (/^\d{4}-\d{2}-\d{2}/.test(s)) return { s: s.slice(0, 19) };            // ISO dates and timestamps sort as text, correctly
    var m = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/);
    if (m) return { s: m[3] + "-" + ("0" + m[1]).slice(-2) + "-" + ("0" + m[2]).slice(-2) };
    return { s: s.toLowerCase() };
  }
  function cmp(a, b) {
    if (a.n != null && b.n != null) return a.n - b.n;
    var x = a.n != null ? String(a.n) : a.s, y = b.n != null ? String(b.n) : b.s;
    return x < y ? -1 : x > y ? 1 : 0;
  }

  function apply(table) {
    var s = table._ts, tbody = table.tBodies[0];
    if (!s || !tbody) return;
    var rows = rowsOf(tbody), groups = [];
    rows.forEach(function (r) { if (isDetail(r) && groups.length) groups[groups.length - 1].push(r); else groups.push([r]); });
    if (groups.length < 2) return;
    var keyed = groups.map(function (g, i) { return { g: g, i: i, k: key(g[0].cells[s.col] ? g[0].cells[s.col].textContent : "") }; });
    keyed.sort(function (a, b) {
      if (a.k.e || b.k.e) return ((a.k.e ? 1 : 0) - (b.k.e ? 1 : 0)) || a.i - b.i;   // blanks last in either direction
      return (s.desc ? -cmp(a.k, b.k) : cmp(a.k, b.k)) || a.i - b.i;
    });
    keyed.forEach(function (o) { o.g.forEach(function (r) { tbody.appendChild(r); r._ts = 1; }); });
  }

  function mark(table) {
    var s = table._ts;
    Array.prototype.forEach.call(table.querySelectorAll("thead th[data-ts]"), function (th) {
      th.setAttribute("aria-sort", s && Number(th.getAttribute("data-ts")) === s.col ? (s.desc ? "descending" : "ascending") : "none");
    });
  }

  function enhance(table) {
    var head = table.tHead;
    if (!head || !head.rows.length || table.hasAttribute("data-nosort") || table.closest("[data-nosort]")) return;
    var hr = head.rows[head.rows.length - 1];
    if (editable(table)) { Array.prototype.forEach.call(hr.cells, unwrap); return; }
    Array.prototype.forEach.call(hr.cells, function (th, i) {
      if (th.querySelector(".tsort, .ds-sort") || th.hasAttribute("data-ts")) return;
      var label = th.textContent.replace(/\s+/g, " ").trim();
      if (SKIP_HEAD.test(label) || th.classList.contains("rs") || th.querySelector("input, button, select")) return;
      var server = th.hasAttribute("data-sort");
      var b = document.createElement("button");
      b.type = "button"; b.className = "tsort";
      b.title = server ? "Sort by " + label : "Sort by " + label + " (click again to reverse)";
      while (th.firstChild) b.appendChild(th.firstChild);
      th.appendChild(b);
      th.setAttribute("data-ts", String(i));
      if (!th.hasAttribute("aria-sort")) th.setAttribute("aria-sort", "none");
      if (!server) b.addEventListener("click", function () {
        var cur = table._ts;
        table._ts = { col: i, desc: !!(cur && cur.col === i && !cur.desc) };
        mark(table); apply(table);
      });
    });
  }

  var queued = false;
  function sweep() {
    queued = false;
    Array.prototype.forEach.call(document.querySelectorAll("table"), function (t) {
      enhance(t);
      var s = t._ts, tb = t.tBodies[0];
      if (s && tb && tb.firstElementChild && !tb.firstElementChild._ts) apply(t);     // the page rebuilt the rows: sort them again
    });
  }
  new MutationObserver(function () { if (!queued) { queued = true; requestAnimationFrame(sweep); } })
    .observe(document.documentElement, { subtree: true, childList: true });
  if (document.readyState !== "loading") sweep(); else document.addEventListener("DOMContentLoaded", sweep);
})();

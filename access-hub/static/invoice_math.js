/* invoice money math for the live totals on the invoice card: the same rules as invoice_rules.py (test_invoice_page.py runs both on
   the same cases). Amounts are whole cents and inputs exact counts of 1/10000 (Access Currency), so no float rounding creeps in:
   each value is rounded half-up to four decimals, a line amount half-up to cents, the totals are sums of the rounded lines, the deposit
   is half the subtotal, freight = cost x (1 + mark-up %), tax is the typed amount, the card bill is rounded UP to the cent.
   shortcut: exact while a line's qty x price stays under about $90 million (2^53 / 10^8); use BigInt if invoices ever get that big. */
(function (root) {
  var DEFAULT_CC_PERCENT = "3.4", DEFAULT_CC_FIXED = "0.30";

  function units(v) {                       // exact 1/10000 units, rounded half-up like Decimal.quantize(0.0001); null when blank or bad
    if (v === null || v === undefined) return null;
    var s = typeof v === "number" ? (isFinite(v) ? v.toFixed(5) : "") : String(v).trim();
    if (/^[+-]?(\d+\.?\d*|\.\d+)e[+-]?\d+$/i.test(s)) {   // exponent notation: the server's Decimal accepts it, so expand it exactly
      var n = Number(s);
      s = isFinite(n) ? n.toFixed(5) : "";
    }
    var m = /^([+-]?)(\d*)(?:\.(\d*))?$/.exec(s);
    if (!s || !m || (m[2] === "" && !m[3])) return null;
    var frac = ((m[3] || "") + "00000").slice(0, 5);
    var n = Number((m[2] || "0") + frac.slice(0, 4)) + (frac.charAt(4) >= "5" ? 1 : 0);
    return m[1] === "-" ? -n : n;
  }
  function divHalfUp(n, d) {                // n / d rounded half away from zero (Python ROUND_HALF_UP); d even, both exact integers
    var a = Math.abs(n), q = Math.floor(a / d), r = a - q * d;
    if (r * 2 >= d) q += 1;
    return n < 0 ? -q : q;
  }
  function divUp(n, d) {                    // n / d rounded up (n >= 0, d > 0), integers only
    var q = Math.floor(n / d), r = n - q * d;
    if (r < 0) { q -= 1; r += d; }
    if (r >= d) { q += 1; r -= d; }
    return r > 0 ? q + 1 : q;
  }
  function lineAmount(qty, price) {         // cents; a price with no quantity is a lump sum; no price, no amount (null)
    var p = units(price), q = units(qty);
    if (p === null) return null;
    return q === null ? divHalfUp(p, 100) : divHalfUp(q * p, 1000000);
  }
  function subtotal(lines) {
    return (lines || []).reduce(function (t, ln) { return t + (lineAmount(ln.qty, ln.unit_price) || 0); }, 0);
  }
  function depositDue(sub, percent, dflt) {      // 50% (the setting invoice_deposit_percent) unless the invoice carries its own deposit percent (exact: percent in 1/10000 units)
    var p = units(percent);
    if (p === null) p = units(dflt);
    return divHalfUp(sub * (p === null ? 500000 : p), 1000000);
  }
  function freightBilled(cost, markup) {
    var c = units(cost), m = units(markup) || 0;
    return c === null ? 0 : divHalfUp(c * (1000000 + m), 100000000);
  }
  function cents(v) { return divHalfUp(units(v) || 0, 100); }
  function taxAmount(values, sub) {        // a typed amount wins; else (subtotal - non-taxable) x (state + county + district %) (invoice_rules.tax_amount)
    var typed = units(values.tax_amount);
    if (typed !== null) return divHalfUp(typed, 100);
    var rate = (units(values.tax_state) || 0) + (units(values.tax_county) || 0) + (units(values.tax_district) || 0);
    if (rate <= 0 || sub === undefined || sub === null) return 0;
    return divHalfUp(Math.max(sub - cents(values.non_taxable), 0) * rate, 1000000);
  }
  function cardFee(amount, percent, fixed) { // [billed, charge] in cents; nothing due, nothing charged
    if (amount <= 0) return [amount, 0];
    var p = units(percent) || 0, f = units(fixed) || 0;
    var billed = divUp((amount * 100 + f) * 10000, 1000000 - p);
    return [billed, billed - amount];
  }
  function isCard(values) {                 // the card charge: the customer pays by credit card
    return String((values || {}).used_payment_method || "").trim().toLowerCase() === "credit card";
  }
  function roleOf(type, defaults) {          // how a type is worked out: defaults.roles maps each type name (lower case) to Deposit / Final / Invoice / Quote
    var r = (defaults || {}).roles;
    return (r && r[String(type || "").trim().toLowerCase()]) || type;
  }
  function totals(type, values, lines, defaults) {   // defaults: the settings ({cc_percent, cc_fixed, deposit_percent, roles}), else 3.4 / 0.30 / 50
    values = values || {}; defaults = defaults || {};
    var sub = subtotal(lines), fb = freightBilled(values.freight_cost, values.freight_markup), tax = taxAmount(values, sub);
    var prev = cents(values.previous_payments);
    var role = roleOf(type, defaults);
    var out = { subtotal: sub, freight_billed: fb, tax_amount: tax, before_tax: sub + fb, after_tax: sub + fb + tax, previous_payments: prev, cc_charge: 0 };
    if (role === "Deposit") { out.total_due = depositDue(sub, values.deposit_percent, defaults.deposit_percent); return out; }
    if (role === "Quote") { out.total_due = out.after_tax; return out; }       // a quote: nothing paid against it, no card charge
    var due = out.after_tax - prev;
    if (isCard(values)) {
      var pct = values.cc_percent == null || String(values.cc_percent).trim() === "" ? (defaults.cc_percent == null ? DEFAULT_CC_PERCENT : defaults.cc_percent) : values.cc_percent;
      var fixed = values.cc_fixed == null || String(values.cc_fixed).trim() === "" ? (defaults.cc_fixed == null ? DEFAULT_CC_FIXED : defaults.cc_fixed) : values.cc_fixed;
      var fee = cardFee(due, pct, fixed);
      due = fee[0]; out.cc_charge = fee[1];
    }
    out.total_due = due;
    return out;
  }
  function qbBreakup(type, t, values, defaults) {     // [item, cents, taxed] as the workbook's "QuickBooks Invoice Breakup" lists them (no labour line: the Hub has none)
    var rows = [];
    if (roleOf(type, defaults) === "Deposit") return [["MAT-DEP", t.total_due, false]];
    if (t.previous_payments) rows.push(["MAT-DEP", -t.previous_payments, false]);
    rows.push(["MAT-FINAL", t.subtotal, true]);
    if (t.freight_billed) rows.push(["FRT", t.freight_billed, false]);
    if (t.tax_amount) rows.push(["Sales tax", t.tax_amount, false]);
    if (t.cc_charge) rows.push(["CC-FEE", t.cc_charge, false]);
    return rows;
  }
  function format(c) {                      // cents -> "$1,234.56" / "-$3.25"
    var a = Math.abs(c), d = Math.floor(a / 100), r = a - d * 100;
    return (c < 0 ? "-$" : "$") + d.toLocaleString("en-US") + "." + (r < 10 ? "0" : "") + r;
  }
  var api = { units: units, lineAmount: lineAmount, subtotal: subtotal, depositDue: depositDue, freightBilled: freightBilled,
              taxAmount: taxAmount, cardFee: cardFee, totals: totals, roleOf: roleOf, isCard: isCard, qbBreakup: qbBreakup, format: format };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.InvoiceMath = api;
})(this);

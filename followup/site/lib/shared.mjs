import { createHmac, timingSafeEqual } from "node:crypto";
import options from "../options.json" with { type: "json" };

export const OPTIONS = options.options;
export const TOKEN_PURPOSE = options.tokenPurpose;

export function json(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

function safeEqual(a, b) {
  const x = Buffer.from(String(a));
  const y = Buffer.from(String(b));
  return x.length === y.length && timingSafeEqual(x, y);
}

/**
 * Same format as the Hub (mailer/action_token.py): "<id>.<expiry>.<mac>", where
 * mac = first 32 hex chars of HMAC-SHA256(secret, purpose + "<id>.<expiry>").
 * Returns {id} or {error: "invalid" | "expired"}.
 */
export function verifyToken(token, secret, now = Date.now()) {
  const m = /^(\d+)\.(\d+)\.([0-9a-f]{32})$/.exec(String(token || "").trim());
  if (!m || !secret) return { error: "invalid" };
  const [, id, expiry, mac] = m;
  const expected = createHmac("sha256", secret).update(TOKEN_PURPOSE + `${id}.${expiry}`).digest("hex").slice(0, 32);
  if (!safeEqual(mac, expected)) return { error: "invalid" };
  if (Number(expiry) * 1000 < now) return { error: "expired" };
  return { id: Number(id) };
}

export function clip(text, n) {
  return String(text ?? "").split(/\s+/).filter(Boolean).join(" ").slice(0, n);
}

// At most `max` stored answers per link per window: a forwarded link cannot be used to flood the office with alert e-mails.
export function nextRate(rec, now, windowMs = 60 * 60 * 1000, max = 5) {
  const open = rec && now - rec.since < windowMs;
  if (open && rec.count >= max) return { allowed: false, rec };
  return { allowed: true, rec: open ? { since: rec.since, count: rec.count + 1 } : { since: now, count: 1 } };
}

export function bearerOk(req, key) {
  const h = req.headers.get("authorization") || "";
  return Boolean(key) && h.startsWith("Bearer ") && safeEqual(h.slice(7).trim(), key);
}

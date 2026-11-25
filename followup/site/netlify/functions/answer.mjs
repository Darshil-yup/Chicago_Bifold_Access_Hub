import { createHash, randomUUID } from "node:crypto";
import { getStore } from "@netlify/blobs";
import { OPTIONS, json, verifyToken, clip, nextRate } from "../../lib/shared.mjs";


const DUPLICATE_WINDOW_MS = 10 * 60 * 1000;

export default async (req) => {
  if (req.method !== "POST") return json({ error: "method" }, 405);

  let body;
  try {
    const raw = await req.text();
    if (raw.length > 8000) return json({ error: "too_large" }, 413);
    body = JSON.parse(raw);
  } catch {
    return json({ error: "bad_request" }, 400);
  }

  // Honeypot: real people never see this field. Pretend it worked so bots learn nothing.
  if (body.website) return json({ ok: true });

  const checked = verifyToken(body.token, process.env.FOLLOWUP_SECRET);
  if (checked.error) return json({ error: checked.error }, 400);

  const key = String(Number(body.option));
  const opt = OPTIONS[key];
  if (!opt) return json({ error: "bad_option" }, 400);

  // Only reasons this answer actually offers; the note only where the answer asks for one.
  const reasons = (Array.isArray(body.reasons) ? body.reasons : [])
    .map(String).filter((r) => opt.reasons.includes(r)).slice(0, 6);
  const note = opt.note ? clip(body.note, 1000) : "";

  const answers = getStore({ name: "answers", consistency: "strong" });
  const fingerprint = createHash("sha256")
    .update(JSON.stringify([checked.id, key, reasons, note])).digest("hex").slice(0, 24);

  // A double-click or a refresh must not count as two answers.
  const recent = await answers.get(`dup-${fingerprint}`, { type: "json" }).catch(() => null);
  if (recent && Date.now() - recent.at < DUPLICATE_WINDOW_MS) {
    return json({ ok: true, message: opt.thanks, duplicate: true });
  }

  const at = Date.now();
  const rate = nextRate(await answers.get(`rate-${checked.id}`, { type: "json" }).catch(() => null), at);
  if (!rate.allowed) return json({ error: "too_many" }, 429);
  await answers.setJSON(`rate-${checked.id}`, rate.rec);
  await answers.setJSON(`dup-${fingerprint}`, { at });
  await answers.setJSON(`ans-${String(at).padStart(14, "0")}-${randomUUID()}`, {
    inquiry_id: checked.id, option: Number(key), reasons, note, at,
  });
  return json({ ok: true, message: opt.thanks });
};

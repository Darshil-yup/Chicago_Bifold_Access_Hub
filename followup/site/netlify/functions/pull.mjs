import { getStore } from "@netlify/blobs";
import { json, bearerOk } from "../../lib/shared.mjs";


// The Hub PC calls this outbound, so nothing on the shop network is exposed to the internet.
//   GET                      -> up to 100 answers not yet collected
//   POST {"ack": ["id",..]}  -> delete answers the Hub has stored
export default async (req) => {
  if (!bearerOk(req, process.env.FOLLOWUP_PULL_KEY)) return json({ error: "unauthorized" }, 401);
  const answers = getStore({ name: "answers", consistency: "strong" });

  if (req.method === "GET") {
    const { blobs } = await answers.list({ prefix: "ans-" });
    const keys = blobs.map((b) => b.key).sort().slice(0, 100);
    const items = [];
    for (const key of keys) {
      const value = await answers.get(key, { type: "json" }).catch(() => null);
      if (value) items.push({ id: key, ...value });
    }
    return json({ answers: items });
  }

  if (req.method === "POST") {
    let body;
    try { body = await req.json(); } catch { return json({ error: "bad_request" }, 400); }
    const ids = (Array.isArray(body.ack) ? body.ack : []).map(String).filter((k) => k.startsWith("ans-")).slice(0, 200);
    await Promise.all(ids.map((k) => answers.delete(k)));
    return json({ ok: true, deleted: ids.length });
  }

  return json({ error: "method" }, 405);
};

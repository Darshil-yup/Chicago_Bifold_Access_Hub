import test from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { verifyToken, TOKEN_PURPOSE, clip, nextRate } from "../lib/shared.mjs";

const SECRET = "unit-test-secret";
const mint = (id, expiry, secret = SECRET) =>
  `${id}.${expiry}.` + createHmac("sha256", secret).update(TOKEN_PURPOSE + `${id}.${expiry}`).digest("hex").slice(0, 32);
const future = Math.floor(Date.now() / 1000) + 3600;

test("a good token verifies and returns the inquiry id", () => {
  assert.deepEqual(verifyToken(mint(3314, future), SECRET), { id: 3314 });
});
test("a token signed with another secret is refused", () => {
  assert.equal(verifyToken(mint(3314, future, "other"), SECRET).error, "invalid");
});
test("tampering with the id breaks the signature", () => {
  const t = mint(3314, future).replace(/^3314/, "3315");
  assert.equal(verifyToken(t, SECRET).error, "invalid");
});
test("an expired token says so", () => {
  assert.equal(verifyToken(mint(3314, 1000), SECRET).error, "expired");
});
test("no secret configured means nothing verifies", () => {
  assert.equal(verifyToken(mint(3314, future), "").error, "invalid");
});
test("junk is invalid", () => {
  for (const t of ["", "abc", "1.2", "1.2.zz", null, undefined]) assert.equal(verifyToken(t, SECRET).error, "invalid");
});
test("clip collapses whitespace and limits length", () => {
  assert.equal(clip("  a \n b  ", 10), "a b");
  assert.equal(clip("x".repeat(50), 5), "xxxxx");
});

test("a link can store five answers an hour, then waits, then starts over", () => {
  let rec = null;
  for (let i = 0; i < 5; i++) { const r = nextRate(rec, 1000 + i); assert.equal(r.allowed, true); rec = r.rec; }
  assert.equal(nextRate(rec, 2000).allowed, false);
  assert.equal(nextRate(rec, 1000 + 3600_000 + 1).allowed, true);
});

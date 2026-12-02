import { test } from "node:test";
import assert from "node:assert/strict";
import { needsUnlock, pathAllowed, pinMatches, pinRateLimited, signUnlock, verifyUnlock, UNLOCK_SECONDS } from "../src/lib/guard.ts";

process.env.JANGO_UI_SECRET = "test-secret-123";
process.env.JANGO_UI_PIN = "482913";

test("unlock cookie verifies, expires and rejects tampering", () => {
  const now = Date.now();
  const c = signUnlock(now);
  assert.equal(verifyUnlock(c, now), true);
  assert.equal(verifyUnlock(c, now + (UNLOCK_SECONDS + 5) * 1000), false);
  const [exp, mac] = c.split(".");
  assert.equal(verifyUnlock(`${Number(exp) + 9999}.${mac}`, now), false);
  assert.equal(verifyUnlock(`${exp}.${"0".repeat(mac.length)}`, now), false);
  assert.equal(verifyUnlock(undefined, now), false);
  assert.equal(verifyUnlock("garbage", now), false);
});

test("unlock fails closed when no secret is configured", () => {
  const c = signUnlock();
  const saved = process.env.JANGO_UI_SECRET;
  delete process.env.JANGO_UI_SECRET;
  assert.equal(verifyUnlock(c), false);
  process.env.JANGO_UI_SECRET = saved;
});

test("PIN comparison", () => {
  assert.equal(pinMatches("482913"), true);
  assert.equal(pinMatches("482914"), false);
  assert.equal(pinMatches(""), false);
  assert.equal(pinMatches("4829130"), false);
});

test("PIN attempts are rate limited", () => {
  const t = 1_000_000;
  const results = Array.from({ length: 7 }, () => pinRateLimited(t));
  assert.deepEqual(results.slice(0, 5), [false, false, false, false, false]);
  assert.equal(results[5], true);
  assert.equal(pinRateLimited(t + 61_000), false);
});

test("only known Brain paths are reachable from the browser", () => {
  for (const ok of ["health", "v1/ask", "v1/sources/src-1/original", "v1/review/3/decide", "v1/entities/Coffee roast", "v1/capture/text", "v1/trips/trip-x/outcome", "v1/warranties/warranty-x/outcome"])
    assert.equal(pathAllowed(ok), true, ok);
  for (const bad of ["v1/admin", "docs", "openapi.json", "v1/../health", "v2/ask", "metrics", "v1/askx"])
    assert.equal(pathAllowed(bad), false, bad);
});

test("protected access is recognised in paths and in ask bodies", () => {
  assert.equal(needsUnlock("v1/protected/search", {}), true);
  assert.equal(needsUnlock("v1/ask", { question: "x", protected: ["health"] }), true);
  assert.equal(needsUnlock("v1/ask", { question: "x", protected: [] }), false);
  assert.equal(needsUnlock("v1/ask", { question: "x" }), false);
  assert.equal(needsUnlock("v1/search", { protected: ["health"] }), false);
});

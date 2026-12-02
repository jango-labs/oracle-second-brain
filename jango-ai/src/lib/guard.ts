// Server-side helpers: protected-data unlock cookie (HMAC, short-lived) and path allow-listing for the Brain proxy.
import { createHmac, timingSafeEqual } from "node:crypto";

export const UNLOCK_COOKIE = "jango_unlock";
export const UNLOCK_SECONDS = 15 * 60;

function secret(): string {
  return process.env.JANGO_UI_SECRET ?? "";
}

export function signUnlock(now = Date.now()): string {
  const exp = Math.floor(now / 1000) + UNLOCK_SECONDS;
  const mac = createHmac("sha256", secret()).update(String(exp)).digest("hex");
  return `${exp}.${mac}`;
}

export function verifyUnlock(value: string | undefined, now = Date.now()): boolean {
  if (!value || !secret()) return false;
  const [exp, mac] = value.split(".");
  if (!exp || !mac || Number(exp) < Math.floor(now / 1000)) return false;
  const want = createHmac("sha256", secret()).update(exp).digest("hex");
  const a = Buffer.from(mac);
  const b = Buffer.from(want);
  return a.length === b.length && timingSafeEqual(a, b);
}

export function pinMatches(pin: string): boolean {
  const want = process.env.JANGO_UI_PIN;
  if (!want || !pin) return false;
  const a = Buffer.from(pin);
  const b = Buffer.from(want);
  return a.length === b.length && timingSafeEqual(a, b);
}

/** Only these Brain paths are reachable from the browser. Everything else (and anything protected without unlock) is refused. */
const ALLOWED = /^(health|v1\/(ask|search|sources|review|jobs|entities|projects|timeline|trips|warranties|media|collection|audio|dashboard|brain-health|conversations|read|agents|connectors|email|calendar|photos|index\/status|index\/sync|capture|protected))(\/|$)/;

export function pathAllowed(sub: string): boolean {
  return ALLOWED.test(sub) && !sub.includes("..");
}

export function needsUnlock(sub: string, body: unknown): boolean {
  if (sub.startsWith("v1/protected")) return true;
  if (sub === "v1/ask" && body && typeof body === "object") {
    const p = (body as { protected?: unknown }).protected;
    return Array.isArray(p) && p.length > 0;
  }
  return false;
}

/** Simple in-memory limiter for PIN attempts (per process). */
const attempts: number[] = [];
export function pinRateLimited(now = Date.now()): boolean {
  while (attempts.length && now - attempts[0] > 60_000) attempts.shift();
  if (attempts.length >= 5) return true;
  attempts.push(now);
  return false;
}

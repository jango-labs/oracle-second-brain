import { NextRequest } from "next/server";
import { UNLOCK_COOKIE, UNLOCK_SECONDS, pinMatches, pinRateLimited, signUnlock, verifyUnlock } from "@/lib/guard";

export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  return Response.json({
    pin_configured: Boolean(process.env.JANGO_UI_PIN && process.env.JANGO_UI_SECRET),
    unlocked: verifyUnlock(req.cookies.get(UNLOCK_COOKIE)?.value),
  });
}

export async function POST(req: NextRequest) {
  if (!process.env.JANGO_UI_PIN || !process.env.JANGO_UI_SECRET)
    return Response.json({ detail: "No PIN is configured, so Protected data is disabled in the app. Run: jangobrain ui-pin set" }, { status: 403 });
  if (pinRateLimited()) return Response.json({ detail: "Too many attempts. Wait a minute." }, { status: 429 });
  const { pin } = (await req.json().catch(() => ({}))) as { pin?: string };
  if (!pin || !pinMatches(pin)) return Response.json({ detail: "Incorrect PIN" }, { status: 403 });
  const secure = req.headers.get("x-forwarded-proto") === "https";
  const res = Response.json({ unlocked: true, seconds: UNLOCK_SECONDS });
  res.headers.append("set-cookie", `${UNLOCK_COOKIE}=${signUnlock()}; Path=/; HttpOnly; SameSite=Strict; Max-Age=${UNLOCK_SECONDS}${secure ? "; Secure" : ""}`);
  return res;
}

export async function DELETE() {
  const res = Response.json({ unlocked: false });
  res.headers.append("set-cookie", `${UNLOCK_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0`);
  return res;
}

import { NextRequest } from "next/server";
import { UNLOCK_COOKIE, needsUnlock, pathAllowed, verifyUnlock } from "@/lib/guard";

export const dynamic = "force-dynamic";
const BRAIN = process.env.BRAIN_URL ?? "http://127.0.0.1:8710";

async function handler(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const sub = path.join("/");
  if (!pathAllowed(sub)) return Response.json({ detail: "not found" }, { status: 404 });
  const token = process.env.BRAIN_TOKEN;
  if (!token) return Response.json({ detail: "The Oracle has no Brain token configured" }, { status: 503 });

  const hasBody = !["GET", "HEAD"].includes(req.method);
  const ctype = req.headers.get("content-type") ?? undefined;
  const raw = hasBody ? await req.arrayBuffer() : undefined;
  let parsed: unknown = undefined;
  if (raw && ctype?.includes("json")) {
    try { parsed = JSON.parse(new TextDecoder().decode(raw)); } catch { /* upstream will reject */ }
  }
  if (needsUnlock(sub, parsed) && !verifyUnlock(req.cookies.get(UNLOCK_COOKIE)?.value)) {
    return Response.json({ detail: "Protected data is locked. Unlock with your PIN first." }, { status: 423 });
  }
  const headers: Record<string, string> = { authorization: `Bearer ${token}` };
  if (ctype) headers["content-type"] = ctype;
  let up: Response;
  try {
    up = await fetch(`${BRAIN}/${sub}${req.nextUrl.search}`, { method: req.method, headers, body: raw, cache: "no-store" });
  } catch {
    return Response.json({ detail: "The Brain service is not reachable. Check Brain Health or restart it (see OPERATIONS.md)." }, { status: 502 });
  }
  const out = new Headers();
  for (const h of ["content-type", "content-disposition", "content-length"]) {
    const v = up.headers.get(h);
    if (v) out.set(h, v);
  }
  out.set("cache-control", req.method === "GET" && sub.startsWith("v1/media/") && up.ok ? "private, max-age=86400" : "no-store");   // covers rarely change; everything else is live
  return new Response(up.body, { status: up.status, headers: out });
}

export { handler as GET, handler as POST, handler as PUT, handler as DELETE };

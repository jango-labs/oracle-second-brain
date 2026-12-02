import { NextRequest } from "next/server";

// Mobile capture endpoint (Apple Shortcut): forwards the caller's own CAPTURE token to the Brain. This route never uses the server's
// admin token, so a leaked capture token can only add items to the inbox pipeline.
export const dynamic = "force-dynamic";
const BRAIN = process.env.BRAIN_URL ?? "http://127.0.0.1:8710";
const SUB = /^(file|text|url|share)$/;

export async function POST(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const sub = path.join("/");
  if (!SUB.test(sub)) return Response.json({ detail: "not found" }, { status: 404 });
  const auth = req.headers.get("authorization");
  if (!auth?.toLowerCase().startsWith("bearer ")) return Response.json({ detail: "missing bearer token" }, { status: 401 });
  const headers: Record<string, string> = { authorization: auth };
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;
  try {
    const up = await fetch(`${BRAIN}/v1/capture/${sub}`, {
      method: "POST", headers, body: req.body, cache: "no-store", duplex: "half",
    } as RequestInit & { duplex: "half" });
    return new Response(up.body, { status: up.status, headers: { "content-type": up.headers.get("content-type") ?? "application/json" } });
  } catch {
    return Response.json({ detail: "Brain unreachable" }, { status: 502 });
  }
}

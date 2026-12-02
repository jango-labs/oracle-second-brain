import type { AskEvent } from "./types";
import { begin, end } from "./presence";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function parseError(res: Response): Promise<ApiError> {
  let msg = res.statusText;
  try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j); } catch { /* keep statusText */ }
  return new ApiError(res.status, msg);
}

export async function api<T>(path: string, init?: RequestInit & { json?: unknown; quiet?: boolean }): Promise<T> {
  const { json, quiet, ...rest } = init ?? {};
  if (!quiet) begin();
  try {
    const res = await fetch(`/api/brain/${path}`, {
      ...rest, cache: "no-store",
      headers: json !== undefined ? { "content-type": "application/json", ...(rest.headers ?? {}) } : rest.headers,
      body: json !== undefined ? JSON.stringify(json) : rest.body,
    });
    if (!res.ok) throw await parseError(res);
    const out = (await res.json()) as T;
    if (!quiet) end();
    return out;
  } catch (e) {
    if (!quiet) end((e as Error).message || "Request failed");
    throw e;
  }
}

export async function* streamAsk(body: Record<string, unknown>, signal?: AbortSignal): AsyncGenerator<AskEvent> {
  begin();
  let failed: string | undefined;
  try {
    yield* streamAskInner(body, signal);
  } catch (e) {
    if ((e as Error).name !== "AbortError") failed = (e as Error).message || "Request failed";
    throw e;
  } finally { end(failed); }
}

async function* streamAskInner(body: Record<string, unknown>, signal?: AbortSignal): AsyncGenerator<AskEvent> {
  const res = await fetch("/api/brain/v1/ask", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal, cache: "no-store" });
  if (!res.ok || !res.body) throw await parseError(res);
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i);
      buf = buf.slice(i + 2);
      if (chunk.startsWith("data: ")) yield JSON.parse(chunk.slice(6)) as AskEvent;
    }
  }
}

const asLocal = (s: string) => (/^\d{4}-\d{2}-\d{2}$/.test(s) ? new Date(`${s}T12:00:00`) : new Date(s));   // date-only values must not shift a day with the timezone
export const fmtDate = (s?: string | null) => (s ? asLocal(s).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "");
export const fmtDateTime = (s?: string | null) => (s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "");

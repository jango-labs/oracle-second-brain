// The Oracle's presence reflects REAL activity only: in-flight requests to the Brain, their outcome, nothing else.
import { useSyncExternalStore } from "react";

export type Presence = "idle" | "processing" | "complete" | "error";
type Snap = { state: Presence; message: string };

let inflight = 0;
let snap: Snap = { state: "idle", message: "" };
let timer: ReturnType<typeof setTimeout> | undefined;
const subs = new Set<() => void>();
const emit = (s: Snap) => { snap = s; subs.forEach((f) => f()); };
const settleLater = (ms: number) => { clearTimeout(timer); timer = setTimeout(() => { if (inflight === 0) emit({ state: "idle", message: "" }); }, ms); };

export function begin() { inflight += 1; clearTimeout(timer); if (snap.state !== "processing") emit({ state: "processing", message: "" }); }
export function end(error?: string) {
  inflight = Math.max(0, inflight - 1);
  if (error) { emit({ state: "error", message: error }); settleLater(8000); return; }
  if (inflight === 0 && snap.state !== "error") { emit({ state: "complete", message: "" }); settleLater(1600); }
}

const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };
export const usePresence = (): Snap => useSyncExternalStore(subscribe, () => snap, () => snap);

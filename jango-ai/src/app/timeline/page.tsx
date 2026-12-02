"use client";
import { useEffect, useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Empty, ErrorBox } from "@/components/ui";

type T = { date: string; end?: string | null; title: string; kind: string; occurrence: string; summary?: string | null; status?: string | null; sources: string[] };
const KINDS = ["", "trip", "event", "decision", "project", "change", "capture", "journal", "purchase"];

export default function Timeline() {
  const [items, setItems] = useState<T[] | null>(null);
  const [kind, setKind] = useState("");
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<T[]>(`v1/timeline${kind ? `?kind=${kind}` : ""}`).then(setItems).catch((e) => setErr(e.message)); }, [kind]);
  const tone = (o: string) => (o === "confirmed" ? "ok" : o === "cancelled" ? "bad" : o === "mentioned" ? "warn" : "info");
  return (
    <div className="stack"><h1>Timeline</h1>
      <p className="muted small">Entries show whether something is confirmed, planned or only mentioned. A mention is never treated as proof that it happened.</p>
      <div className="chips" role="group" aria-label="Filter by kind">{KINDS.map((k) => <button key={k} className="chip" aria-pressed={kind === k} onClick={() => setKind(k)}>{k || "All"}</button>)}</div>
      <ErrorBox error={err} />
      {items && items.length === 0 ? <Empty>Nothing on the timeline yet.</Empty> : null}
      <div className="tl">{(items ?? []).map((t, i) => (
        <div key={i} className={`item ${t.occurrence}`}>
          <div className="row"><strong>{t.title}</strong><Badge>{t.kind}</Badge><Badge tone={tone(t.occurrence)}>{t.occurrence}</Badge></div>
          <div className="small muted">{fmtDate(t.date)}{t.end ? ` – ${fmtDate(t.end)}` : ""}{t.status ? ` · ${t.status}` : ""}{t.sources.length ? ` · ${t.sources.length} source${t.sources.length > 1 ? "s" : ""}` : ""}</div>
          {t.summary ? <div className="small">{t.summary}</div> : null}
        </div>))}
      </div>
    </div>
  );
}

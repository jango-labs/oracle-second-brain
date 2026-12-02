"use client";
import { useEffect, useState } from "react";
import { api, fmtDateTime } from "@/lib/api";
import type { SourceRow } from "@/lib/types";
import { Badge, Empty, ErrorBox } from "@/components/ui";

const STATES = ["", "processed", "captured", "processing", "failed", "unsupported", "protected"];

export default function Sources() {
  const [rows, setRows] = useState<SourceRow[] | null>(null);
  const [state, setState] = useState("");
  const [type, setType] = useState("");
  const [q, setQ] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const load = () => { const p = new URLSearchParams(); if (state) p.set("state", state); if (type) p.set("type", type); if (q) p.set("q", q); api<SourceRow[]>(`v1/sources?${p}`).then(setRows).catch((e) => setErr(e.message)); };
  useEffect(load, [state, type]); // eslint-disable-line react-hooks/exhaustive-deps
  const tone = (s: string) => (s === "processed" ? "ok" : s === "failed" ? "bad" : s === "unsupported" || s === "protected" ? "warn" : "info");
  return (
    <div className="stack"><h1>Sources</h1>
      <p className="muted small">Every saved item is kept as an untouched original. “View original” opens exactly what you saved.</p>
      <form className="row" onSubmit={(e) => { e.preventDefault(); load(); }}>
        <input placeholder="Search titles and URLs" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search sources" style={{ maxWidth: 320 }} />
        <select value={type} onChange={(e) => setType(e.target.value)} style={{ width: "auto" }} aria-label="Type"><option value="">All types</option>{["document", "web", "image", "video", "email", "other"].map((t) => <option key={t}>{t}</option>)}</select>
        <select value={state} onChange={(e) => setState(e.target.value)} style={{ width: "auto" }} aria-label="State">{STATES.map((s) => <option key={s} value={s}>{s || "Any state"}</option>)}</select>
        <button type="submit">Search</button>
      </form>
      <ErrorBox error={err} />
      {rows && rows.length === 0 ? <Empty>No sources match.</Empty> : null}
      <div className="stack">{(rows ?? []).map((s) => (
        <div key={s.source_id} className="card stack">
          <div className="row"><strong className="grow">{s.title}</strong><Badge>{s.source_type}</Badge><Badge tone={tone(s.processing_state)}>{s.processing_state}</Badge></div>
          <div className="small muted">{fmtDateTime(s.captured_at)}{s.original_location ? ` · ${s.original_location}` : ""}</div>
          {s.user_context ? <div className="small">Why saved: {s.user_context}</div> : null}
          {s.last_error ? <div className="small" style={{ color: "var(--bad)" }}>{s.last_error}</div> : null}
          <div className="row small">
            {s.processing_state !== "protected" ? <a href={`/api/brain/v1/sources/${s.source_id}/original`} target="_blank" rel="noreferrer">View original</a> : null}
            {["failed", "unsupported"].includes(s.processing_state) ? <button onClick={() => api(`v1/sources/${s.source_id}/retry`, { method: "POST" }).then(load)}>Retry</button> : null}
          </div>
        </div>))}
      </div>
    </div>
  );
}

"use client";
import { useCallback, useEffect, useState } from "react";
import { api, fmtDateTime } from "@/lib/api";
import type { ReviewItem } from "@/lib/types";
import { Badge, Empty, ErrorBox } from "@/components/ui";

const LABEL: Record<string, string> = {
  knowledge_candidate: "Proposed knowledge", new_entity: "New note", entity_resolution: "Same entity?", conflict: "Conflict",
  supersession: "Update to existing knowledge", preference_change: "Preference change", sensitive_content: "Sensitive document",
  ingest_failed: "Processing failed", unsupported_format: "Unsupported file", capture_failed: "Capture failed",
  transcript_unavailable: "No transcript", agent_action: "Specialist proposal",
};
const CATEGORIES = ["health", "finance", "insurance", "tax", "legal", "identity"];

function Card({ it, onDone }: { it: ReviewItem; onDone: (msg: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [date, setDate] = useState("");
  const [cat, setCat] = useState("insurance");
  const p = it.payload;
  const decide = async (body: Record<string, unknown>, ok: string) => {
    setBusy(true); setErr(null);
    try { await api(`v1/review/${it.id}/decide`, { method: "POST", json: body }); onDone(ok); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const retry = async () => {
    setBusy(true);
    try { if (it.source_id) await api(`v1/sources/${it.source_id}/retry`, { method: "POST" }); onDone("Retry queued"); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const tone = ["conflict", "preference_change", "supersession"].includes(it.kind) ? "warn" : ["ingest_failed", "capture_failed"].includes(it.kind) ? "bad" : "info";
  return (
    <article className="card stack" aria-label={it.title}>
      <div className="row"><Badge tone={tone}>{LABEL[it.kind] ?? it.kind}</Badge><span className="small muted">{fmtDateTime(it.created_at)}</span></div>
      <h3 style={{ overflowWrap: "anywhere" }}>{it.title}</h3>
      <div className="small" style={{ whiteSpace: "pre-wrap" }}>{it.summary}</div>
      {it.kind === "knowledge_candidate" ? <div className="small muted">Proposed fact: “{p.fact?.statement}” — from “{p.fact?.evidence?.source_title}” ({p.fact?.evidence?.locator}) · {p.fact?.basis}</div> : null}
      {it.kind === "new_entity" ? <ul className="small">{(p.facts ?? []).map((f: { statement: string }, i: number) => <li key={i}>{f.statement}</li>)}</ul> : null}
      {it.kind === "conflict" ? <dl className="kv"><dt>Existing</dt><dd>{p.existing_statement}</dd><dt>New</dt><dd>{p.new?.statement} <span className="muted">({p.new?.evidence?.source_title}, {p.new?.evidence?.locator})</span></dd></dl> : null}
      <div className="row">
        {["knowledge_candidate", "new_entity", "supersession", "preference_change", "agent_action"].includes(it.kind) ? <>
          <button className="primary" disabled={busy} onClick={() => decide({ action: "approve" }, "Approved")}>Approve</button>
          <button disabled={busy} onClick={() => decide({ action: "reject" }, "Rejected")}>Reject</button></> : null}
        {it.kind === "entity_resolution" ? <>
          {(p.candidates ?? []).map((c: { id: string; title: string; why: string }) => <button key={c.id} className="primary" disabled={busy} onClick={() => decide({ action: "merge", merge_into: c.id }, "Merged")}>Same as {c.title}<span className="visually-hidden"> ({c.why})</span></button>)}
          <button disabled={busy} onClick={() => decide({ action: "create_new" }, "Created as new")}>Different — create new</button>
          <button disabled={busy} onClick={() => decide({ action: "reject" }, "Ignored")}>Ignore</button></> : null}
        {it.kind === "conflict" ? <>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} aria-label="Effective date of the change" style={{ width: "auto" }} />
          <button className="primary" disabled={busy} onClick={() => decide({ action: "replace", effective_from: date || undefined }, "Replaced; old fact kept as history")}>New replaces old</button>
          <button disabled={busy} onClick={() => decide({ action: "both_context" }, "Kept both")}>Both true (different contexts)</button>
          <button disabled={busy} onClick={() => decide({ action: "mark_conflicting" }, "Marked as conflicting")}>Record as conflicting</button>
          <button disabled={busy} onClick={() => decide({ action: "keep_existing" }, "Kept existing")}>Keep existing</button></> : null}
        {it.kind === "sensitive_content" ? <>
          <select value={cat} onChange={(e) => setCat(e.target.value)} style={{ width: "auto" }} aria-label="Protected category">{CATEGORIES.map((c) => <option key={c}>{c}</option>)}</select>
          <button className="primary" disabled={busy} onClick={() => decide({ action: "move_to_protected", category: cat }, "Moved to Protected (encrypted)")}>Move to Protected</button>
          <button disabled={busy} onClick={() => decide({ action: "keep" }, "Kept as is")}>Keep as is (not analysed)</button></> : null}
        {["ingest_failed", "unsupported_format"].includes(it.kind) ? <><button className="primary" disabled={busy} onClick={retry}>Retry</button><button disabled={busy} onClick={() => decide({ action: "dismiss" }, "Dismissed")}>Dismiss</button></> : null}
        {["capture_failed", "transcript_unavailable"].includes(it.kind) ? <button disabled={busy} onClick={() => decide({ action: "dismiss" }, "Dismissed")}>Dismiss</button> : null}
      </div>
      <ErrorBox error={err} />
    </article>
  );
}

export default function ReviewPage() {
  const [items, setItems] = useState<ReviewItem[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const load = useCallback(() => api<ReviewItem[]>("v1/review").then(setItems).catch((e) => setErr(e.message)), []);
  useEffect(() => { load(); }, [load]);
  const groups = (items ?? []).reduce<Record<string, ReviewItem[]>>((a, i) => { (a[i.kind] ??= []).push(i); return a; }, {});
  return (
    <div className="stack">
      <div className="row" style={{ alignItems: "baseline", gap: "1rem" }}><h1>Needs review</h1>{items ? <span className="stat" aria-label={`${items.length} waiting`}>{items.length}</span> : null}</div>
      <p className="muted">The Brain never finalizes consequential changes on its own. Nothing here has been written to your notes yet.</p>
      <ErrorBox error={err} />
      {toast ? <div className="banner ok" role="status">{toast}</div> : null}
      {items && items.length === 0 ? <Empty>All clear — nothing needs your attention.</Empty> : null}
      {Object.entries(groups).map(([kind, list]) => (
        <section key={kind} className="stack"><h2>{LABEL[kind] ?? kind} <Badge>{list.length}</Badge></h2>
          {list.map((it) => <Card key={it.id} it={it} onDone={(m) => { setToast(m); load(); setTimeout(() => setToast(null), 3000); }} />)}
        </section>
      ))}
    </div>
  );
}

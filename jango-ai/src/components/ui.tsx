"use client";
import { useEffect, useId, useRef } from "react";
import type { Evidence, SourceRef } from "@/lib/types";

export function Badge({ children, tone }: { children: React.ReactNode; tone?: "ok" | "warn" | "bad" | "info" }) {
  return <span className={`badge ${tone ?? ""}`}>{children}</span>;
}
export const stateTone = (s?: string | null) => (s === "CURRENT" ? "ok" : s === "SUPERSEDED" ? "warn" : s === "PREVIOUS" ? "warn" : undefined);
export const confTone = (c?: string | null) => (c === "EXPLICIT" || c === "CONFIRMED" ? "ok" : c === "UNCERTAIN" || c === "CONFLICTING" ? "bad" : c ? "info" : undefined);

export function SourceLink({ s }: { s: SourceRef }) {
  const label = s.title || s.source_id;
  const live = s.source_id.startsWith("email:") || s.source_id.startsWith("calendar:") || s.source_id.startsWith("photovault:");
  return (
    <span className="small">
      {s.view_original ? <a href={`/api/brain/${s.view_original.replace(/^\//, "")}`} target="_blank" rel="noreferrer">{label}</a> : <span>{label}</span>}
      {s.locator ? <span className="muted"> · {s.locator}</span> : null}
      {s.url && /^https?:/.test(s.url) ? <> · <a href={s.url} target="_blank" rel="noreferrer noopener">original site</a></> : null}
      {live ? <> <Badge tone="info">live</Badge></> : null}
    </span>
  );
}

export function EvidenceList({ items, highlight }: { items: Evidence[]; highlight?: string | null }) {
  return (
    <div>
      {items.map((e) => (
        <div key={e.id} id={`ev-${e.id}`} className={`ev ${e.state === "SUPERSEDED" ? "superseded" : ""}`} style={highlight === e.id ? { background: "var(--accent-soft)", borderRadius: 8, padding: ".6rem" } : undefined}>
          <div className="row small">
            <strong>{e.id}</strong><Badge>{e.kind}</Badge>
            {e.state ? <Badge tone={stateTone(e.state)}>{e.state}</Badge> : null}
            {e.confidence ? <Badge tone={confTone(e.confidence)}>{e.confidence}</Badge> : null}
            {e.scope !== "brain" ? <Badge tone="info">{e.scope}</Badge> : null}
            {e.effective_from || e.effective_to ? <span className="muted">{e.effective_from ?? "…"} → {e.effective_to ?? "now"}</span> : null}
          </div>
          <div className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap", margin: ".25rem 0" }}>
            {e.image ? <img className="thumb" src={`/api/brain/${e.image.replace(/^\//, "")}`} alt={`Cover or photo: ${e.title}`} loading="lazy" width={64} height={64} /> : null}
            <div className="grow">{e.text}</div>
          </div>
          <div className="stack" style={{ gap: ".15rem" }}>{e.sources.map((s) => <SourceLink key={s.source_id} s={s} />)}</div>
        </div>
      ))}
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="card muted" style={{ textAlign: "center" }}>{children}</div>;
}
export function ErrorBox({ error }: { error: string | null }) {
  return error ? <div className="banner error" role="alert">{error}</div> : null;
}

/** Native <dialog> confirmation: focus moves in, Esc or Cancel closes, focus returns to the opener. Cancel is focused first. */
export function ConfirmDialog({ title, body, action, onYes, onClose }: { title: string; body: React.ReactNode; action: string; onYes: () => void; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const ignoreClose = useRef(false);   // a close() we issue from cleanup (StrictMode remount) must not read as the user closing it
  useEffect(() => {
    const d = ref.current!;
    const opener = document.activeElement as HTMLElement | null;
    if (!d.open) d.showModal();
    return () => { if (d.open) { ignoreClose.current = true; d.close(); } opener?.isConnected && opener.focus(); };
  }, []);
  return (
    <dialog ref={ref} className="dlg" aria-labelledby={id} onClose={() => { if (ignoreClose.current) { ignoreClose.current = false; return; } onClose(); }} onMouseDown={(e) => { if (e.target === ref.current) onClose(); }}>
      <div className="dlg-in">
        <h2 id={id}>{title}</h2>
        <div className="small">{body}</div>
        <div className="dlg-foot"><button autoFocus onClick={onClose}>Cancel</button><button className="danger-solid" onClick={() => { onClose(); onYes(); }}>{action}</button></div>
      </div>
    </dialog>
  );
}

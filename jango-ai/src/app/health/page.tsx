"use client";
import { useEffect, useState } from "react";
import { api, fmtDateTime } from "@/lib/api";
import { Badge, ErrorBox } from "@/components/ui";

type H = {
  status: string; time: string;
  issues: { level: string; code: string; message: string }[];
  services: { brain_worker: { state: string; last_beat_age_seconds?: number }; local_model?: { reachable: boolean; chat_model: string; embed_model: string; loaded: { name: string; size_mb: number }[] };
    launchd?: Record<string, { loaded: boolean; state?: string | null; port?: number | null }> };
  counts: { sources: number; sources_by_state: Record<string, number>; knowledge_objects: number; relationships: number; facts: number; capture_duplicates_caught: number };
  jobs: { queued: number; running: number; failed: number; succeeded: number };
  unprocessed_sources: number; review: { open: number; conflicts: number; by_kind: Record<string, number> };
  broken_source_references: number; orphaned_knowledge: number; potential_duplicate_entities: number;
  index: { chunks?: number; embedded?: number; nodes?: number; edges?: number; embed_model?: string; last_sync?: string; error?: string };
  last_processing_run: { run_id: string; finished_at: string; status: string } | null;
  last_snapshot: { id: string; created_at: string; verified: boolean; age_hours: number } | null;
  time_machine: { configured: boolean; latest?: string; note?: string }; disk: { free_gb: number; total_gb: number };
};

const Row = ({ k, v }: { k: string; v: React.ReactNode }) => (<><dt>{k}</dt><dd>{v}</dd></>);

export default function HealthPage() {
  const [h, setH] = useState<H | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => api<H>("v1/brain-health").then(setH).catch((e) => setErr(e.message));
  useEffect(() => { load(); const t = setInterval(load, 30_000); return () => clearInterval(t); }, []);
  if (err) return <div className="stack"><h1>Brain Health</h1><ErrorBox error={err} /></div>;
  if (!h) return <p className="muted">Checking…</p>;
  const svc = h.services;
  return (
    <div className="stack">
      <div className="row"><h1 className="grow">Brain Health</h1><button onClick={load}>Refresh</button></div>
      <div className={`banner ${h.status}`} role="status">{h.status === "ok" ? "Everything is healthy." : h.status === "degraded" ? "Working, with warnings." : "Attention needed."}</div>
      {h.issues.length ? <section className="card stack"><h2>Issues</h2>{h.issues.map((i) => <div key={i.code} className="row"><Badge tone={i.level === "error" ? "bad" : i.level === "warning" ? "warn" : "info"}>{i.level}</Badge><span className="grow">{i.message}</span></div>)}</section> : null}
      <div className="grid">
        <section className="card"><h2>Services</h2><dl className="kv">
          <Row k="Brain worker" v={<Badge tone={svc.brain_worker.state === "ok" ? "ok" : "bad"}>{svc.brain_worker.state}</Badge>} />
          <Row k="Local model" v={svc.local_model ? <><Badge tone={svc.local_model.reachable ? "ok" : "bad"}>{svc.local_model.reachable ? "reachable" : "down"}</Badge> {svc.local_model.chat_model}</> : "n/a"} />
          <Row k="Model in memory" v={svc.local_model?.loaded.length ? svc.local_model.loaded.map((m) => `${m.name} (${(m.size_mb / 1024).toFixed(1)} GB)`).join(", ") : "none (unloads when idle)"} />
          {svc.launchd ? Object.entries(svc.launchd).map(([n, s]) => <Row key={n} k={n} v={<Badge tone={s.loaded ? "ok" : "warn"}>{s.loaded ? (s.state ?? "loaded") : "not installed"}</Badge>} />) : null}
        </dl></section>
        <section className="card"><h2>Knowledge</h2><dl className="kv">
          <Row k="Sources" v={`${h.counts.sources} (${Object.entries(h.counts.sources_by_state).map(([k, v]) => `${v} ${k}`).join(", ") || "none"})`} />
          <Row k="Knowledge objects" v={h.counts.knowledge_objects} /><Row k="Facts" v={h.counts.facts} /><Row k="Relationships" v={h.counts.relationships} />
          <Row k="Duplicates caught" v={h.counts.capture_duplicates_caught} /><Row k="Orphaned notes" v={h.orphaned_knowledge} /><Row k="Possible duplicate entities" v={h.potential_duplicate_entities} />
          <Row k="Broken source references" v={h.broken_source_references} />
        </dl></section>
        <section className="card"><h2>Processing</h2><dl className="kv">
          <Row k="Jobs" v={`${h.jobs.queued} queued · ${h.jobs.running} running · ${h.jobs.failed} failed`} /><Row k="Unprocessed sources" v={h.unprocessed_sources} />
          <Row k="Review items" v={`${h.review.open} open (${h.review.conflicts} conflicts)`} />
          <Row k="Last processing run" v={h.last_processing_run ? fmtDateTime(h.last_processing_run.finished_at) : "never"} />
        </dl></section>
        <section className="card"><h2>Search index</h2><dl className="kv">
          <Row k="Chunks" v={h.index.chunks ?? "?"} /><Row k="Embedded" v={`${h.index.embedded ?? 0} / ${h.index.chunks ?? 0}`} /><Row k="Graph" v={`${h.index.nodes ?? 0} nodes · ${h.index.edges ?? 0} edges`} />
          <Row k="Embedding model" v={h.index.embed_model ?? "—"} /><Row k="Last sync" v={h.index.last_sync ? fmtDateTime(h.index.last_sync) : "never"} />
        </dl></section>
        <section className="card"><h2>Backups</h2><dl className="kv">
          <Row k="Last snapshot" v={h.last_snapshot ? <>{fmtDateTime(h.last_snapshot.created_at)} <Badge tone={h.last_snapshot.verified ? "ok" : "warn"}>{h.last_snapshot.verified ? "verified" : "unverified"}</Badge></> : <Badge tone="warn">none yet</Badge>} />
          <Row k="Time Machine" v={h.time_machine.configured ? `latest: ${h.time_machine.latest}` : <Badge tone="warn">not configured</Badge>} />
        </dl></section>
        <section className="card"><h2>Disk</h2><dl className="kv"><Row k="Free" v={`${h.disk.free_gb} GB of ${h.disk.total_gb} GB`} /></dl></section>
      </div>
      <p className="small muted">Checked {fmtDateTime(h.time)}</p>
    </div>
  );
}

"use client";
import { use, useEffect, useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, ErrorBox, SourceLink } from "@/components/ui";
import type { SourceRef } from "@/lib/types";

type Proj = {
  id: string; title: string; status: string; start_date: string; goal?: string; architecture?: string; summary?: string;
  key_decisions: { id: string; title: string; status?: string; decided_on?: string }[]; open_decisions: string[]; next_actions: string[];
  related: { id: string; title: string }[]; current_facts: string[]; sources: (SourceRef & { facts?: string[] })[];
};

export default function ProjectPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [p, setP] = useState<Proj | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<Proj>(`v1/projects/${id}`).then(setP).catch((e) => setErr(e.message)); }, [id]);
  if (err) return <ErrorBox error={err} />;
  if (!p) return <p className="muted">Loading…</p>;
  return (
    <div className="stack">
      <div className="row"><h1 className="grow">{p.title}</h1><Badge tone={p.status === "active" ? "ok" : undefined}>{p.status}</Badge></div>
      {p.goal ? <p>{p.goal}</p> : null}
      <div className="grid">
        <section className="card"><h2>Next actions</h2>{p.next_actions.length ? <ul>{p.next_actions.map((a, i) => <li key={i}>{a}</li>)}</ul> : <p className="muted small">None recorded.</p>}</section>
        <section className="card"><h2>Open decisions</h2>{p.open_decisions.length ? <ul>{p.open_decisions.map((a, i) => <li key={i}>{a}</li>)}</ul> : <p className="muted small">None recorded.</p>}</section>
        <section className="card"><h2>Key decisions</h2>{p.key_decisions.length ? <div className="stack">{p.key_decisions.map((d) => <div key={d.id}><strong>{d.title}</strong> {d.status ? <Badge>{d.status}</Badge> : null}<div className="small muted">{d.decided_on ? fmtDate(d.decided_on) : ""}</div></div>)}</div> : <p className="muted small">None recorded.</p>}</section>
        <section className="card"><h2>Related</h2>{p.related.length ? <ul>{p.related.map((r) => <li key={r.id}>{r.title}</li>)}</ul> : <p className="muted small">None.</p>}</section>
      </div>
      {p.architecture ? <section className="card"><h2>Architecture</h2><p style={{ whiteSpace: "pre-wrap" }}>{p.architecture}</p></section> : null}
      {p.current_facts.length ? <section className="card"><h2>What the Brain knows</h2><ul>{p.current_facts.map((f, i) => <li key={i}>{f}</li>)}</ul></section> : null}
      {p.sources.length ? <section className="card"><h2>Sources</h2><div className="stack">{p.sources.map((s) => <SourceLink key={s.source_id} s={s} />)}</div></section> : null}
    </div>
  );
}

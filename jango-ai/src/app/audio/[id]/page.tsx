"use client";
import Link from "next/link";
import { use, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Badge, ErrorBox } from "@/components/ui";
import { statusTone, type Gear } from "../page";

type Detail = Gear & { aliases: string[]; links: string[]; images: string[]; facts: { statement: string; confidence: string; origin: string }[];
  relationships: { type: string; target: string; title: string; note?: string | null; confidence: string }[]; incoming: { type: string; source: string; title: string }[];
  acquired_on?: string | null; serial_number?: string | null; location?: string | null; warranty?: string | null; description?: string | null;
  collection: { id: string; title: string; image?: string | null }[]; collection_total: number };
const nice = (s: string) => s.replace(/_/g, " ");

export default function AudioDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<Detail>(`v1/audio/${id}`).then(setD).catch((e) => setErr(e.message)); }, [id]);
  if (err) return <div className="stack"><Link href="/audio">← Audio</Link><ErrorBox error={err} /></div>;
  if (!d) return <p className="muted">Loading…</p>;
  const link = (s: string) => { const m = s.match(/^(.*) — (https?:\/\/\S+)$/); return m ? { label: m[1], url: m[2] } : { label: s, url: s }; };
  return (
    <div className="stack">
      <Link href="/audio">← Audio</Link>
      <div className="row" style={{ alignItems: "flex-start", flexWrap: "nowrap", gap: "1.5rem" }}>
        <div style={{ flex: "none", width: "min(320px, 40%)" }}>
          {d.images.length ? <img src={`/api/brain/${d.images[0].replace(/^\//, "")}`} alt={`Photo: ${d.title}`} style={{ width: "100%", borderRadius: 16, background: "var(--deep)" }} />
            : <div className="nocover card" style={{ aspectRatio: "1", display: "grid", placeItems: "center" }}>No photo yet</div>}
          {d.needs_photo ? <p className="small muted">Flagged for a photo. Add one from the Audio inventory card.</p> : null}
        </div>
        <div className="stack grow">
          <div className="row"><Badge tone={statusTone(d.status)}>{d.status}</Badge>{d.kind ? <span className="small muted">{nice(d.kind)}</span> : null}</div>
          <h1 style={{ margin: 0 }}>{d.title}</h1>
          <dl className="kv">
            {d.manufacturer ? <><dt>Manufacturer</dt><dd>{d.manufacturer}</dd></> : null}
            {d.model ? <><dt>Model</dt><dd>{d.model}</dd></> : null}
            <dt>Ownership</dt><dd>{d.status === "owned" ? "You own this." : `${d.status} — you do not own this yet.`}</dd>
            {d.formats.length ? <><dt>Plays</dt><dd>{d.formats.join(", ")}</dd></> : null}
            {d.acquired_on ? <><dt>Acquired</dt><dd>{d.acquired_on}</dd></> : null}
            {d.price != null ? <><dt>Price</dt><dd>${d.price.toLocaleString()}</dd></> : null}
            {d.serial_number ? <><dt>Serial</dt><dd>{d.serial_number}</dd></> : null}
            {d.location ? <><dt>Location</dt><dd>{d.location}</dd></> : null}
            {d.warranty ? <><dt>Warranty</dt><dd>{d.warranty}</dd></> : null}
            {d.role ? <><dt>Planned role</dt><dd>{d.role}</dd></> : null}
          </dl>
          {d.links.length ? <div className="stack" style={{ gap: ".25rem" }}><span className="eyebrow">Links and manuals</span>{d.links.map((l, i) => { const x = link(l); return <a key={i} href={x.url} target="_blank" rel="noreferrer noopener" className="small">{x.label}</a>; })}</div> : null}
        </div>
      </div>

      {d.relationships.length || d.incoming.length ? (
        <section className="card stack"><h2>Related equipment</h2>
          {d.relationships.filter((r) => r.target.startsWith("audio-") || r.target.startsWith("system-")).map((r, i) => (
            <div key={i} className="small"><span className="muted">{nice(r.type)}</span> <Link href={r.target.startsWith("audio-") ? `/audio/${r.target}` : "/audio"}>{r.title}</Link>{r.note ? <span className="muted"> — {r.note}</span> : null}</div>))}
          {d.incoming.map((r, i) => <div key={`i${i}`} className="small"><Link href={`/audio/${r.source}`}>{r.title}</Link> <span className="muted">{nice(r.type)} this (proposed, not confirmed)</span></div>)}
        </section>) : null}

      {d.collection_total ? (
        <section className="card stack"><h2>Music played on this device ({d.collection_total})</h2>
          <div className="strip">{d.collection.slice(0, 24).map((a) => (
            <figure key={a.id} className="mini">{a.image ? <img src={`/api/brain/${a.image.replace(/^\//, "")}`} alt={`Cover: ${a.title}`} loading="lazy" width={110} height={110} /> : null}<figcaption className="small">{a.title}</figcaption></figure>))}</div>
          <Link href={`/collection?device=${d.id}`} className="btn small">Browse all {d.collection_total}</Link>
        </section>) : null}

      <details><summary>What the Brain knows ({d.facts.length} facts)</summary>
        <div className="stack" style={{ marginTop: ".5rem" }}>{d.facts.map((f, i) => <div key={i} className="small">{f.statement} <Badge>{f.origin.replace("Origin.", "")}</Badge></div>)}</div>
      </details>
    </div>
  );
}

"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Badge, Empty, ErrorBox } from "@/components/ui";

export type Gear = { id: string; title: string; manufacturer?: string | null; model?: string | null; kind?: string | null; status: string; image?: string | null; needs_photo: boolean;
  formats: string[]; role?: string | null; collection_count: number; price?: number | null; manual_url?: string | null; manufacturer_url?: string | null };
type SystemView = { system: { id: string; title: string; status: string; facts: string[] } | null; components: Gear[]; budget: { known_total: number | null; priced: number; unpriced: number } };

const TABS = [{ id: "inventory", label: "Inventory" }, { id: "system", label: "Planned system" }, { id: "playback", label: "Playback" }];
const STATUSES = ["", "owned", "planned", "considering", "ordered", "installed", "sold", "retired"];
export const statusTone = (s: string) => (s === "owned" || s === "installed" ? "ok" : s === "planned" || s === "considering" || s === "ordered" ? "info" : "warn");
const nice = (s?: string | null) => (s ? s.replace(/_/g, " ") : "");

export function GearCard({ g }: { g: Gear }) {
  return (
    <Link href={`/audio/${g.id}`} className="cover gearcard" aria-label={`${g.title}, ${g.status}`}>
      {g.image ? <img src={`/api/brain/${g.image.replace(/^\//, "")}`} alt={`Photo: ${g.title}`} loading="lazy" width={200} height={200} /> : <div className="nocover" aria-hidden="true">No photo yet</div>}
      <figcaption>
        <span className="row"><Badge tone={statusTone(g.status)}>{g.status}</Badge>{g.kind ? <span className="small muted">{nice(g.kind)}</span> : null}</span>
        <strong>{g.title}</strong>
        <span className="small muted">{[g.manufacturer, g.model].filter(Boolean).join(" · ")}</span>
        {g.collection_count ? <span className="small muted">Plays {g.collection_count} of your {g.formats.includes("vinyl") ? "records" : "discs"}</span> : null}
      </figcaption>
    </Link>
  );
}

export default function Audio() {
  const [tab, setTab] = useState("inventory");
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Gear[] | null>(null);
  const [sys, setSys] = useState<SystemView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    const t = setTimeout(() => { api<Gear[]>(`v1/audio?status=${status}&q=${encodeURIComponent(q)}`).then((r) => { setRows(r); setErr(null); }).catch((e) => setErr(e.message)); }, 200);
    return () => clearTimeout(t);
  }, [status, q]);
  useEffect(() => { if (tab === "system" && !sys) api<SystemView>("v1/audio/system").then(setSys).catch((e) => setErr(e.message)); }, [tab, sys]);
  const owned = (rows ?? []).filter((r) => r.status === "owned").length;
  const planned = (rows ?? []).filter((r) => r.status === "planned").length;
  const players = (rows ?? []).filter((r) => r.status === "owned" && r.formats.some((f) => ["vinyl", "cd", "cassette", "blu-ray"].includes(f)));
  return (
    <div className="stack">
      <div className="row" style={{ alignItems: "baseline", gap: "1rem" }}><h1>Audio</h1>{rows && !status && !q ? <span className="small muted">{owned} owned · {planned} planned</span> : null}</div>
      <div className="chips" role="tablist" aria-label="Audio views">{TABS.map((t) => <button key={t.id} role="tab" aria-selected={tab === t.id} className="chip" aria-pressed={tab === t.id} onClick={() => setTab(t.id)}>{t.label}</button>)}</div>
      <ErrorBox error={err} />

      {tab === "inventory" ? (<>
        <div className="row">
          <div className="chips" role="group" aria-label="Status">{STATUSES.map((s) => <button key={s} className="chip" aria-pressed={status === s} onClick={() => setStatus(s)}>{s || "All"}</button>)}</div>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search manufacturer, model, type…" aria-label="Search audio equipment" style={{ maxWidth: 340 }} />
        </div>
        {rows && rows.length === 0 ? <Empty>Nothing matches.</Empty> : null}
        <div className="covers">{(rows ?? []).map((g) => <GearCard key={g.id} g={g} />)}</div>
      </>) : null}

      {tab === "system" ? (sys?.system ? (<>
        <section className="card stack">
          <div className="row"><h2 style={{ margin: 0 }}>{sys.system.title}</h2><Badge tone="info">{sys.system.status}</Badge></div>
          {sys.system.facts.map((f, i) => <p key={i} className="small" style={{ margin: 0 }}>{f}</p>)}
          <p className="small muted" style={{ margin: 0 }}>Budget: {sys.budget.known_total != null ? `$${sys.budget.known_total.toLocaleString()} across ${sys.budget.priced} priced items; ${sys.budget.unpriced} have no recorded price.` : "no prices are recorded yet, so no total can be shown."}</p>
        </section>
        <div className="covers">
          {sys.components.map((g) => (
            <div key={g.id} className="stack" style={{ gap: ".4rem" }}>
              <span className="eyebrow">{g.role ?? "Component"}</span>
              <GearCard g={g} />
            </div>
          ))}
        </div>
      </>) : <Empty>{sys ? "No planned system is recorded." : "Loading…"}</Empty>) : null}

      {tab === "playback" ? (
        <div className="stack">
          <p className="muted small">Each format in your collection is linked to its primary playback device. This is a logical link: it doesn’t mean a particular record or disc is loaded.</p>
          {players.length === 0 ? <Empty>No playback links yet.</Empty> : players.map((g) => (
            <section key={g.id} className="card row" style={{ flexWrap: "nowrap" }}>
              {g.image ? <img className="thumb" style={{ width: 96, height: 96 }} src={`/api/brain/${g.image.replace(/^\//, "")}`} alt="" /> : null}
              <div className="grow">
                <strong><Link href={`/audio/${g.id}`}>{g.title}</Link></strong>
                <div className="small muted">{g.collection_count ? `Primary playback device for ${g.formats.join(", ")}` : g.formats.includes("cassette") ? "Primary cassette deck. You have no cassettes recorded in the collection yet." : `Also plays ${g.formats.join(", ")}; not the primary device`}</div>
                {g.collection_count ? <>
                  <div className="stat" style={{ fontSize: "1.8rem", marginTop: ".3rem" }}>{g.collection_count}</div>
                  <Link href={`/collection?device=${g.id}`} className="btn small">Browse these {g.formats.includes("vinyl") ? "records" : "discs"}</Link></> : null}
              </div>
            </section>
          ))}
        </div>
      ) : null}
    </div>
  );
}

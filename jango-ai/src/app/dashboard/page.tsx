"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, fmtDate, fmtDateTime } from "@/lib/api";
import { Badge, Empty, ErrorBox } from "@/components/ui";

type Dash = {
  upcoming: { title: string; date: string; end?: string | null; kind: string; occurrence: string; object_id?: string | null }[];
  projects: { id: string; title: string; goal?: string | null; next_actions: string[] }[];
  recent_knowledge: { id: string; title: string; type: string; updated: string }[];
  recent_captures: { source_id: string; title: string; source_type: string; captured_at: string; processing_state: string }[];
  confirm_trips: { id: string; title: string; start_date: string; end_date: string; status: string }[];
  renewals: { id: string; title: string; provider: string; plan: string; end_date: string; days_left: number }[];
  needs_review: { open: number; by_kind: Record<string, number>; conflicts: number };
  health: { status: string; issues: { level: string; message: string }[] };
  today: { available?: boolean; events: { title: string; start: string; location?: string | null; calendar: string }[]; notes?: string[] };
};

export default function Dashboard() {
  const [d, setD] = useState<Dash | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => api<Dash>("v1/dashboard").then(setD).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const outcome = async (id: string, value: "completed" | "cancelled") => {
    try { await api(`v1/trips/${id}/outcome`, { method: "POST", json: { outcome: value } }); await load(); } catch (e) { setErr((e as Error).message); }
  };
  const warranty = async (id: string, value: "renewed" | "declined" | "snooze") => {
    try { await api(`v1/warranties/${id}/outcome`, { method: "POST", json: { outcome: value } }); await load(); } catch (e) { setErr((e as Error).message); }
  };
  if (err) return <ErrorBox error={err} />;
  if (!d) return <p className="muted">Loading…</p>;
  return (
    <div className="stack">
      <h1>Today</h1>
      {d.health.status !== "ok" ? <Link href="/health" className={`banner ${d.health.status}`}>Brain Health: {d.health.status}{d.health.issues[0] ? ` — ${d.health.issues[0].message}` : ""}</Link> : null}
      {d.confirm_trips?.length ? (
        <section className="card stack" aria-label="Trips to confirm">
          <h2>Did you take {d.confirm_trips.length > 1 ? "these trips" : "this trip"}?</h2>
          <p className="small muted">These were only booked or planned, and the dates have passed. I won’t assume they happened.</p>
          {d.confirm_trips.map((t) => (
            <div key={t.id} className="row">
              <div className="grow"><strong>{t.title}</strong><div className="small muted">{fmtDate(t.start_date)}{t.end_date ? ` – ${fmtDate(t.end_date)}` : ""} · {t.status}</div></div>
              <button className="primary" onClick={() => outcome(t.id, "completed")}>Yes, I went</button>
              <button onClick={() => outcome(t.id, "cancelled")}>No, it didn’t happen</button>
            </div>
          ))}
        </section>
      ) : null}
      {d.renewals?.length ? (
        <section className="card stack" aria-label="Warranty renewals">
          <h2>Warranty renewals</h2>
          {d.renewals.map((w) => (
            <div key={w.id} className="row">
              <div className="grow"><strong>{w.title}</strong><div className="small muted">{w.provider}{w.plan ? ` · ${w.plan}` : ""} · {w.days_left < 0 ? `ended ${fmtDate(w.end_date)}` : `ends ${fmtDate(w.end_date)} (${w.days_left} days)`}</div></div>
              <button className="primary" onClick={() => warranty(w.id, "renewed")}>I renewed it</button>
              <button onClick={() => warranty(w.id, "declined")}>Not renewing</button>
              <button onClick={() => warranty(w.id, "snooze")}>Remind me in 2 weeks</button>
            </div>
          ))}
        </section>
      ) : null}
      <div className="grid">
        <section className="card"><h2>Today’s schedule</h2>
          {d.today.events.length ? <div className="stack">{d.today.events.map((e, i) => <div key={i}><strong>{e.title}</strong> <span className="muted small">{fmtDateTime(e.start)}{e.location ? ` · ${e.location}` : ""}</span></div>)}</div>
            : <p className="muted small">{d.today.available === false ? "No calendar is connected (read-only calendar setup is in OPERATIONS.md)." : "Nothing scheduled today."}</p>}
        </section>
        <section className="card"><h2>Upcoming</h2>
          {d.upcoming.length ? <div className="stack">{d.upcoming.map((u, i) => <div key={i} className="row"><Badge tone={u.occurrence === "confirmed" ? "ok" : "info"}>{u.occurrence}</Badge><span className="grow"><strong>{u.title}</strong></span><span className="muted small">{fmtDate(u.date)}</span></div>)}</div>
            : <p className="muted small">No trips or events planned in the next 30 days.</p>}
        </section>
        <section className="card"><h2>Needs review {d.needs_review.open ? <Badge tone="warn">{d.needs_review.open}</Badge> : null}</h2>
          {d.needs_review.open ? <><p className="small muted">{Object.entries(d.needs_review.by_kind).map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(" · ")}</p><Link href="/review" className="btn">Review now</Link></> : <p className="muted small">Nothing is waiting for you.</p>}
        </section>
        <section className="card"><h2>Active projects</h2>
          {d.projects.length ? <div className="stack">{d.projects.map((p) => <div key={p.id}><Link href={`/projects/${p.id}`}><strong>{p.title}</strong></Link>{p.next_actions[0] ? <div className="small muted">Next: {p.next_actions[0]}</div> : null}</div>)}</div> : <p className="muted small">No active projects.</p>}
        </section>
        <section className="card"><h2>Recent knowledge</h2>
          {d.recent_knowledge.length ? <div className="stack">{d.recent_knowledge.slice(0, 8).map((k) => <div key={k.id} className="row"><Link className="grow" href={`/?q=${encodeURIComponent(k.title)}`}>{k.title}</Link><Badge>{k.type.replace(/_/g, " ")}</Badge></div>)}</div> : <p className="muted small">The Brain has not learned anything yet. Capture something!</p>}
        </section>
        <section className="card"><h2>Recent captures</h2>
          {d.recent_captures.length ? <div className="stack">{d.recent_captures.slice(0, 8).map((c) => <div key={c.source_id} className="row"><span className="grow">{c.title}</span><Badge tone={c.processing_state === "processed" ? "ok" : c.processing_state === "failed" ? "bad" : "info"}>{c.processing_state}</Badge></div>)}</div> : <p className="muted small">No captures yet.</p>}
          <div style={{ marginTop: ".6rem" }}><Link href="/capture" className="btn">Capture something</Link></div>
        </section>
      </div>
    </div>
  );
}

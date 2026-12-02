"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, fmtDate } from "@/lib/api";
import { Badge, Empty, ErrorBox } from "@/components/ui";

type P = { id: string; title: string; status: string; goal?: string | null; next_actions: string[]; updated: string };

export default function Projects() {
  const [ps, setPs] = useState<P[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api<P[]>("v1/projects").then(setPs).catch((e) => setErr(e.message)); }, []);
  return (
    <div className="stack"><h1>Projects</h1><ErrorBox error={err} />
      {ps && ps.length === 0 ? <Empty>No projects yet. Projects appear when you create or approve project notes in your Second Brain.</Empty> : null}
      <div className="grid">{(ps ?? []).map((p) => (
        <Link key={p.id} href={`/projects/${p.id}`} className="card stack" style={{ color: "inherit" }}>
          <div className="row"><h2 className="grow" style={{ margin: 0 }}>{p.title}</h2><Badge tone={p.status === "active" ? "ok" : undefined}>{p.status}</Badge></div>
          {p.goal ? <div className="small muted">{p.goal}</div> : null}
          {p.next_actions[0] ? <div className="small">Next: {p.next_actions[0]}</div> : null}
          <div className="small muted">Updated {fmtDate(p.updated)}</div>
        </Link>))}
      </div>
    </div>
  );
}

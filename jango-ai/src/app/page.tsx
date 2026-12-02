"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, streamAsk } from "@/lib/api";
import { SCOPES, type Conversation, type Evidence, type Msg } from "@/lib/types";
import { Badge, ConfirmDialog, EvidenceList, SourceLink, confTone } from "@/components/ui";

type AgentInfo = { id: string; name: string };

function Answer({ m, onCite }: { m: Msg; onCite: (id: string) => void }) {
  const parts = m.content.split(/(\[E\d+(?:\s*[,;]\s*E\d+)*\])/g);
  return (
    <>
      {parts.map((p, i) => {
        const mm = /^\[(E\d+(?:\s*[,;]\s*E\d+)*)\]$/.exec(p);
        if (!mm) return <span key={i}>{p}</span>;
        return <span key={i}>{(mm[1].match(/E\d+/g) ?? []).map((id) => <button key={id} className="cite" onClick={() => onCite(id)} aria-label={`Show evidence ${id}`}>{id}</button>)}</span>;
      })}
    </>
  );
}

function Details({ m, hi }: { m: Msg; hi: string | null }) {
  const ev = m.evidence ?? [];
  const cited = new Set(m.citations ?? []);
  const sources = new Map<string, Evidence["sources"][number]>();
  ev.filter((e) => cited.size === 0 || cited.has(e.id)).forEach((e) => e.sources.forEach((s) => sources.set(s.source_id, s)));
  // covers / photos of the things the answer is about: cited evidence first, one per note
  const pics = new Map<string, Evidence>();
  [...ev.filter((e) => cited.has(e.id)), ...ev].forEach((e) => { if (e.image && e.object_id && !pics.has(e.object_id)) pics.set(e.object_id, e); });
  const gallery = m.found === false ? [] : [...pics.values()].slice(0, 12);
  const chips = [...sources.values()].slice(0, 6);
  return (
    <div style={{ marginTop: ".6rem" }}>
      {chips.length > 0 && m.found !== false ? (
        <div className="srcrow" aria-label="Sources used">
          {chips.map((s) => s.view_original
            ? <a key={s.source_id} className="srcchip" href={`/api/brain/${s.view_original.replace(/^\//, "")}`} target="_blank" rel="noreferrer" title={s.locator ? `${s.title ?? s.source_id} · ${s.locator}` : undefined}>{s.title || s.source_id}{s.locator ? <span className="muted"> · {s.locator}</span> : null}</a>
            : <span key={s.source_id} className="srcchip">{s.title || s.source_id}</span>)}
          {sources.size > chips.length ? <span className="small muted">+{sources.size - chips.length} more</span> : null}
        </div>
      ) : null}
      {gallery.length > 0 ? (
        <div className="strip" role="list" aria-label="Covers and photos">
          {gallery.map((e) => (
            <figure key={e.object_id} className="mini" role="listitem">
              <img src={`/api/brain/${e.image!.replace(/^\//, "")}`} alt={`Cover or photo: ${e.title}`} loading="lazy" width={110} height={110} />
              <figcaption className="small">{e.title}</figcaption>
            </figure>
          ))}
        </div>
      ) : null}
      {m.confidence && m.found ? (
        <details>
          <summary>Confidence: <Badge tone={m.confidence.level === "high" ? "ok" : m.confidence.level === "low" ? "bad" : "warn"}>{m.confidence.level}</Badge></summary>
          <div className="small muted" style={{ marginTop: ".4rem" }}>
            Weakest supporting evidence: {m.confidence.weakest ?? "n/a"} · basis: {m.confidence.basis.map((b) => <Badge key={b} tone={confTone(b)}>{b}</Badge>)}
            {m.confidence.includes_superseded?.length ? <div>Includes superseded (no longer current) information: {m.confidence.includes_superseded.join(", ")}.</div> : null}
            <div>EXPLICIT = you said it; OBSERVED = stated in a source; INFERRED = derived by AI (treat with care).</div>
          </div>
        </details>
      ) : null}
      {sources.size > 0 ? (
        <details>
          <summary>Sources ({sources.size})</summary>
          <div className="stack" style={{ marginTop: ".4rem" }}>{[...sources.values()].map((s) => <SourceLink key={s.source_id} s={s} />)}</div>
        </details>
      ) : null}
      {ev.length > 0 ? (
        <details open={hi !== null}>
          <summary>Evidence ({ev.length}) — why I know this</summary>
          <EvidenceList items={ev} highlight={hi} />
        </details>
      ) : null}
      {m.notes?.length ? <div className="small muted" style={{ marginTop: ".4rem" }}>{m.notes.join(" ")}</div> : null}
    </div>
  );
}

export default function AskPage() {
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [cid, setCid] = useState<string | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [q, setQ] = useState("");
  const [scope, setScope] = useState("brain");
  const [temp, setTemp] = useState(false);
  const [agent, setAgent] = useState("");
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [hi, setHi] = useState<{ msg: number; id: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ title: string; body: React.ReactNode; action: string; onYes: () => void } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const loadConvs = useCallback(() => api<Conversation[]>("v1/conversations").then(setConvs).catch(() => setConvs([])), []);
  useEffect(() => { loadConvs(); api<AgentInfo[]>("v1/agents").then(setAgents).catch(() => setAgents([])); }, [loadConvs]);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [msgs]);

  async function open(id: string | null) {
    setErr(null); setHi(null);
    if (!id) { setCid(null); setMsgs([]); return; }
    const c = await api<{ messages: { role: "user" | "assistant"; content: string; evidence: Evidence[]; meta: { citations?: string[]; confidence?: Msg["confidence"]; found?: boolean } }[] }>(`v1/conversations/${id}`);
    setCid(id);
    setTemp(false);
    setMsgs(c.messages.map((m) => ({ role: m.role, content: m.content, evidence: m.evidence, citations: m.meta.citations, confidence: m.meta.confidence, found: m.meta.found })));
  }

  function removeConv(c: Conversation) {
    setConfirm({ title: "Delete this conversation?", body: <>“{c.title.slice(0, 80)}”. Knowledge already saved from it stays in your Second Brain.</>, action: "Delete", onYes: () => doRemoveConv(c) });
  }
  async function doRemoveConv(c: Conversation) {
    try {
      await api(`v1/conversations/${c.id}`, { method: "DELETE" });
      if (c.id === cid) { setCid(null); setMsgs([]); }
      loadConvs();
    } catch (e) { setErr((e as Error).message); }
  }

  function removeAll() {
    setConfirm({ title: `Delete all ${convs.length} saved conversations?`, body: "This cannot be undone. Knowledge already saved from them stays in your Second Brain.", action: "Delete all", onYes: doRemoveAll });
  }
  async function doRemoveAll() {
    try {
      for (const c of convs) await api(`v1/conversations/${c.id}`, { method: "DELETE" });
      setCid(null); setMsgs([]); loadConvs();
    } catch (e) { setErr((e as Error).message); }
  }

  async function send() {
    const question = q.trim();
    if (!question || busy) return;
    setQ(""); setErr(null); setBusy(true);
    const idx = msgs.length + 1;
    setMsgs((m) => [...m, { role: "user", content: question }, { role: "assistant", content: "", streaming: true }]);
    const ctl = new AbortController();
    abort.current = ctl;
    const patch = (f: (m: Msg) => Msg) => setMsgs((all) => all.map((m, i) => (i === idx ? f(m) : m)));
    try {
      for await (const ev of streamAsk({ question, scopes: [scope], conversation_id: temp ? null : cid, temporary: temp, agent: agent || null }, ctl.signal)) {
        if (ev.type === "conversation") setCid(ev.id);
        else if (ev.type === "agent") patch((m) => ({ ...m, agent: ev.name }));
        else if (ev.type === "evidence") patch((m) => ({ ...m, evidence: ev.evidence, notes: ev.notes }));
        else if (ev.type === "token") patch((m) => ({ ...m, content: m.content + ev.text }));
        else if (ev.type === "done") patch((m) => ({ ...m, content: ev.answer, citations: ev.citations, confidence: ev.confidence, found: ev.found, streaming: false }));
        else if (ev.type === "error") patch((m) => ({ ...m, error: ev.message, streaming: false }));
      }
      if (!temp) loadConvs();
    } catch (e) {
      if ((e as Error).name !== "AbortError") setErr((e as Error).message);
      patch((m) => ({ ...m, streaming: false }));
    } finally { setBusy(false); abort.current = null; }
  }

  return (
    <div className="chat">
      <div>
        <div className="row" style={{ marginBottom: ".5rem" }}>
          <button className="primary" onClick={() => open(null)}>New chat</button>
          {convs.length > 1 ? <button onClick={removeAll} className="danger small" title="Delete all saved conversations">Clear all</button> : null}
        </div>
        <div className="convs" role="list" aria-label="Conversations">
          {convs.map((c) => (
            <div key={c.id} className="convrow" role="listitem">
              <button className="conv" aria-current={c.id === cid} onClick={() => open(c.id)} title={c.title}>
                {c.title.slice(0, 34)}{c.promoted_at ? " ✓" : ""}
              </button>
              <button className="convdel" aria-label={`Delete conversation: ${c.title.slice(0, 40)}`} title="Delete this conversation" onClick={() => removeConv(c)}>✕</button>
            </div>
          ))}
          {convs.length === 0 ? <span className="small muted">No saved conversations yet.</span> : null}
        </div>
      </div>
      <section aria-label="Conversation">
        <div className="row" style={{ justifyContent: "space-between", marginBottom: ".5rem" }}>
          <h1>Ask The Oracle what you need?</h1>
          {cid && !temp ? <button onClick={async () => { await api(`v1/conversations/${cid}/promote`, { method: "POST" }); setErr(null); }} title="Extract durable decisions and facts from what you said">Save knowledge from this chat</button> : null}
        </div>
        <div className="chips seg" role="group" aria-label="Where to look">
          {SCOPES.map((s) => <button key={s.id} className="chip" aria-pressed={scope === s.id} onClick={() => setScope(s.id)}>{s.label}</button>)}
        </div>
        <div className="row small" style={{ margin: ".6rem 0" }}>
          <label className="pill-toggle"><input type="checkbox" checked={temp} onChange={(e) => { setTemp(e.target.checked); if (e.target.checked) { setCid(null); setMsgs([]); } }} /> Temporary chat <span className="muted">(not saved, nothing learned)</span></label>
          <label className="row small" style={{ marginLeft: "auto" }}>Specialist
            <select value={agent} onChange={(e) => setAgent(e.target.value)} style={{ width: "auto" }} aria-label="Specialist agent">
              <option value="">The Oracle (general)</option><option value="auto">Auto-route</option>
              {agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
          </label>
        </div>
        {temp ? <div className="banner warn small" style={{ marginBottom: ".75rem" }}>Temporary chat is on: this conversation is not stored and will not update your Second Brain.</div> : null}
        <div className="msgs" aria-live="polite" aria-busy={busy}>
          {msgs.length === 0 ? <div className="card muted">Ask about your projects, decisions, preferences, trips, saved articles or documents. I only answer from what is in your Second Brain and the sources you pick — if I can’t find it, I’ll say so.</div> : null}
          {msgs.map((m, i) => (
            <div key={i} className="stack" style={{ alignItems: "stretch" }}>
              <span className="who">{m.role === "user" ? "You" : m.agent ? `The Oracle · ${m.agent}` : "The Oracle"}</span>
              <div className={`bubble ${m.role} ${m.role === "assistant" && m.found === false ? "notfound" : ""}`}>
                {m.role === "assistant" ? (m.content ? <Answer m={m} onCite={(id) => setHi({ msg: i, id })} /> : m.streaming ? <span className="muted">Searching your Second Brain…</span> : null) : m.content}
                {m.error ? <div className="small" style={{ color: "var(--bad)", marginTop: ".4rem" }}>{m.error}</div> : null}
              </div>
              {m.role === "assistant" && !m.streaming ? <Details m={m} hi={hi?.msg === i ? hi.id : null} /> : null}
            </div>
          ))}
          <div ref={bottom} />
        </div>
        {err ? <div className="banner error" role="alert">{err}</div> : null}
        {confirm ? <ConfirmDialog {...confirm} onClose={() => setConfirm(null)} /> : null}
        <div className="composer">
          <form className="box" onSubmit={(e) => { e.preventDefault(); send(); }}>
            <textarea value={q} onChange={(e) => setQ(e.target.value)} rows={1} placeholder="Ask The Oracle…" aria-label="Your question"
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
            {busy ? <button type="button" onClick={() => abort.current?.abort()}>Stop</button> : <button className="primary" type="submit" disabled={!q.trim()}>Ask</button>}
          </form>
        </div>
      </section>
    </div>
  );
}

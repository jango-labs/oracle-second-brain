"use client";
import { useRef, useState } from "react";
import { api } from "@/lib/api";
import { ErrorBox } from "@/components/ui";

type Result = { source_id?: string; duplicate?: boolean; queued?: boolean; job_id?: number };
const TABS = ["Link", "Text", "File / photo", "Voice note"] as const;

export default function Capture() {
  const [tab, setTab] = useState<(typeof TABS)[number]>("Link");
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const [why, setWhy] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [rec, setRec] = useState<MediaRecorder | null>(null);
  const [audio, setAudio] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const chunks = useRef<Blob[]>([]);

  const report = (r: Result) => setMsg(r.duplicate ? "You already saved this — I kept your new note but did not create it twice." : r.queued ? "Saved. I’m fetching and reading it now." : "Saved. I’m reading it now; check Review for anything that needs you.");

  async function submit() {
    setBusy(true); setErr(null); setMsg(null);
    try {
      let r: Result;
      if (tab === "Link") r = await api<Result>("v1/capture/url", { method: "POST", json: { url: url.trim(), user_context: why || null, channel: "web-ui" } });
      else if (tab === "Text") r = await api<Result>("v1/capture/text", { method: "POST", json: { text, title: title || null, user_context: why || null, channel: "text" } });
      else {
        const f = tab === "Voice note" ? audio : file;
        if (!f) throw new Error("Choose or record something first");
        const fd = new FormData();
        fd.append("file", f);
        if (title) fd.append("title", title);
        if (why) fd.append("user_context", why);
        fd.append("channel", tab === "Voice note" ? "voice" : "web-ui");
        r = await api<Result>("v1/capture/file", { method: "POST", body: fd });
      }
      report(r); setUrl(""); setText(""); setTitle(""); setWhy(""); setFile(null); setAudio(null);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }

  async function record() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      chunks.current = [];
      mr.ondataavailable = (e) => chunks.current.push(e.data);
      mr.onstop = () => { stream.getTracks().forEach((t) => t.stop()); setAudio(new File(chunks.current, `voice-note-${Date.now()}.webm`, { type: mr.mimeType || "audio/webm" })); };
      mr.start(); setRec(mr);
    } catch { setErr("Microphone access was not granted."); }
  }

  const ready = tab === "Link" ? /^https?:\/\//i.test(url.trim()) : tab === "Text" ? text.trim().length > 0 : tab === "File / photo" ? !!file : !!audio;
  return (
    <div className="stack" style={{ maxWidth: 680 }}>
      <h1>Capture</h1>
      <p className="muted small">Save something to your Second Brain. The original is preserved untouched; I extract knowledge from it afterwards.</p>
      <div className="chips seg" role="tablist" aria-label="What to capture" onKeyDown={(e) => {
        const i = TABS.indexOf(tab); const n = e.key === "ArrowRight" ? (i + 1) % TABS.length : e.key === "ArrowLeft" ? (i + TABS.length - 1) % TABS.length : e.key === "Home" ? 0 : e.key === "End" ? TABS.length - 1 : -1;
        if (n < 0) return; e.preventDefault(); setTab(TABS[n]); setErr(null); setMsg(null); document.getElementById(`tab-${n}`)?.focus();
      }}>{TABS.map((t, i) => <button key={t} id={`tab-${i}`} role="tab" className="chip" aria-selected={tab === t} aria-controls="capture-panel" tabIndex={tab === t ? 0 : -1} onClick={() => { setTab(t); setErr(null); setMsg(null); }}>{t}</button>)}</div>
      <div className="card stack" role="tabpanel" id="capture-panel" aria-labelledby={`tab-${TABS.indexOf(tab)}`}>
        {tab === "Link" ? <label className="stack" style={{ gap: ".3rem" }}>Web page or video link<input type="url" inputMode="url" placeholder="https://…" value={url} onChange={(e) => setUrl(e.target.value)} /></label> : null}
        {tab === "Text" ? <><label className="stack" style={{ gap: ".3rem" }}>Title (optional)<input value={title} onChange={(e) => setTitle(e.target.value)} /></label>
          <label className="stack" style={{ gap: ".3rem" }}>Text<textarea rows={6} value={text} onChange={(e) => setText(e.target.value)} placeholder="Selected text, a note, something you want me to remember…" /></label></> : null}
        {tab === "File / photo" ? <label className="stack" style={{ gap: ".3rem" }}>PDF, document, screenshot or photo<input type="file" accept=".pdf,.docx,.pptx,.xlsx,.txt,.md,.html,.eml,image/*" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label> : null}
        {tab === "Voice note" ? <div className="stack"><div className="row">{rec ? <button className="danger" onClick={() => { rec.stop(); setRec(null); }}>■ Stop recording</button> : <button onClick={record}>● Record</button>}{audio ? <span className="small">Recorded {(audio.size / 1024).toFixed(0)} KB</span> : null}</div>
          <p className="small muted">Voice notes are stored with your item. Automatic transcription is not installed yet, so the audio is kept but not read.</p></div> : null}
        {tab !== "Text" ? <label className="stack" style={{ gap: ".3rem" }}>Title (optional)<input value={title} onChange={(e) => setTitle(e.target.value)} /></label> : null}
        <label className="stack" style={{ gap: ".3rem" }}>Why am I saving this? <span className="muted small">(optional — stored separately as your own context)</span>
          <textarea rows={2} value={why} onChange={(e) => setWhy(e.target.value)} placeholder="e.g. good pan speed advice for my 600mm" /></label>
        <div className="row"><button className="primary" disabled={!ready || busy} onClick={submit}>{busy ? "Saving…" : "Save to Jango Brain"}</button></div>
      </div>
      {msg ? <div className="banner ok" role="status">{msg}</div> : null}<ErrorBox error={err} />
      <p className="small muted">On iPhone/iPad you can also use Share → “Save to Jango Brain” (see docs/MOBILE_CAPTURE.md).</p>
    </div>
  );
}

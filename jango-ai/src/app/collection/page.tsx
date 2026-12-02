"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Empty, ErrorBox } from "@/components/ui";

type Item = { vendor?: string | null; date?: string | null; amount?: number | null; brand?: string | null; status?: string | null; id: string; title: string; artists: string[]; year?: number | null; label?: string | null; genres: string[]; format?: string | null; image?: string | null; url?: string | null };
const KINDS = [{ id: "album", label: "Records" }, { id: "purchase", label: "Purchases" }, { id: "equipment", label: "Gear" }, { id: "product", label: "Products" }];

export default function Collection() {
  const [kind, setKind] = useState("album");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Item[] | null>(null);
  const [device, setDevice] = useState<string | null>(null);
  useEffect(() => { const d = new URLSearchParams(window.location.search).get("device"); if (d) { setDevice(d); setKind("album"); } }, []);

  const [shop, setShop] = useState("");
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setRows(null); setShop(""); }, [kind]);          // never show the previous tab's items under the new tab
  useEffect(() => {
    const t = setTimeout(() => {
      api<Item[]>(`v1/collection?type=${kind}&q=${encodeURIComponent(q)}${device ? `&device=${encodeURIComponent(device)}` : ""}`).then((r) => { setRows(r); setErr(null); }).catch((e) => setErr(e.message));
    }, 200);
    return () => clearTimeout(t);
  }, [kind, q, device]);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  // Phones hand over HEIC / 12-megapixel photos: let the browser decode and shrink to a JPEG first (falls back to the original file).
  const prepare = async (file: File): Promise<File> => {
    try {
      const bmp = await createImageBitmap(file);
      const k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
      const c = document.createElement("canvas");
      c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
      c.getContext("2d")!.drawImage(bmp, 0, 0, c.width, c.height);
      const blob = await new Promise<Blob | null>((r) => c.toBlob(r, "image/jpeg", 0.9));
      return blob ? new File([blob], file.name.replace(/\.[^.]+$/, "") + ".jpg", { type: "image/jpeg" }) : file;
    } catch { return file; }
  };
  const upload = async (id: string, picked: File) => {
    setBusy(id); setErr(null); setNote(null);
    try {
      const file = await prepare(picked);
      const body = new FormData();
      body.append("file", file);
      const res = await fetch(`/api/brain/v1/media/${id}`, { method: "POST", body });
      if (!res.ok) { let m = res.statusText; try { m = (await res.json()).detail ?? m; } catch { /* keep */ } throw new Error(typeof m === "string" ? m : "Upload failed"); }
      setRows((r) => (r ?? []).map((x) => (x.id === id ? { ...x, image: `v1/media/${id}?v=${Date.now()}` } : x)));       // new URL: bypass the browser's cached copy
      setNote("Picture added.");
    } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  };
  const shops = [...new Set((rows ?? []).map((r) => r.vendor).filter(Boolean) as string[])].sort();
  const withPics = (rows ?? []).filter((r) => r.image).length;
  // records and purchases show everything (a missing picture is a placeholder); gear/products only list what has a picture
  const base = kind === "album" || kind === "purchase" ? rows : (rows ?? []).filter((r) => r.image);
  const shown = kind === "purchase" && shop ? (base ?? []).filter((r) => r.vendor === shop) : base;
  return (
    <div className="stack">
      <div className="row" style={{ alignItems: "baseline", gap: "1rem" }}><h1>Collection</h1>{rows ? <span className="stat" aria-label={`${shown?.length ?? 0} shown`}>{shown?.length ?? 0}</span> : null}</div>
      <div className="row">
        <div className="chips" role="group" aria-label="Kind">{KINDS.map((k) => <button key={k.id} className="chip" aria-pressed={kind === k.id} onClick={() => setKind(k.id)}>{k.label}</button>)}</div>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search title, artist, label, genre…" aria-label="Search the collection" style={{ maxWidth: 360 }} />
      </div>
      {kind === "purchase" ? (
        <div className="row small">
          <div className="chips" role="group" aria-label="Retailer">
            <button className="chip" aria-pressed={shop === ""} onClick={() => setShop("")}>All retailers</button>
            {shops.map((v) => <button key={v} className="chip" aria-pressed={shop === v} onClick={() => setShop(v)}>{v}</button>)}
          </div>
          <span className="muted">{withPics} of {rows?.length ?? 0} have a picture</span>
        </div>
      ) : null}
      {device ? <div className="banner"><span>Showing only records played on <Link href={`/audio/${device}`}>{device.replace(/^audio-/, "").replace(/-/g, " ")}</Link>. </span><button className="btn small" onClick={() => { setDevice(null); history.replaceState(null, "", "/collection"); }}>Show all</button></div> : null}
      <ErrorBox error={err} />
      {note ? <div className="banner ok" role="status">{note}</div> : null}
      {shown && shown.length === 0 ? <Empty>{kind === "album" || kind === "purchase" ? "Nothing matches." : "No pictures yet. Run the image fetch tool for gear and products."}</Empty> : null}
      <div className="covers">
        {(shown ?? []).map((a) => (
          <figure key={a.id} className="cover">
            {a.image ? <img src={`/api/brain/${a.image.replace(/^\//, "")}`} alt={`Cover or photo: ${a.title}`} loading="lazy" width={200} height={200} /> : <div className="nocover" aria-hidden="true">{kind === "purchase" ? "No picture yet" : "No cover"}</div>}
            <figcaption>
              <label className={`btn small addpic ${busy === a.id ? "busy" : ""}`}>
                <input type="file" accept="image/*" className="visually-hidden" aria-label={`${a.image ? "Replace" : "Add"} picture for ${a.title}`} disabled={busy === a.id}
                  onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload(a.id, f); }} />
                {busy === a.id ? "Uploading…" : a.image ? "Replace picture" : "Add picture"}
              </label>
              <strong>{a.title}</strong>
              <span className="small muted">{(kind === "purchase" ? [a.vendor, a.date, a.amount ? `$${a.amount.toLocaleString()}` : null] : [a.year, a.label]).filter(Boolean).join(" · ")}</span>
              {a.genres.length ? <span className="small muted">{a.genres.join(", ")}</span> : null}
            </figcaption>
          </figure>
        ))}
      </div>
    </div>
  );
}

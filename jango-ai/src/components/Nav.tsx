"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { ReviewItem } from "@/lib/types";

const P = (d: string) => <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>;
const ICON: Record<string, React.ReactNode> = {
  "/": P("M4 5h16v11H9l-5 4z"), "/dashboard": P("M4 12a8 8 0 1 0 16 0 8 8 0 0 0-16 0M12 7v5l3 2"), "/review": P("M5 12.5l4.5 4.5L19 7"),
  "/capture": P("M12 5v14M5 12h14"), "/projects": P("M4 7h6l2 2h8v10H4z"), "/timeline": P("M12 3v18M7 7h5M12 12h5M7 17h5"), "/collection": P("M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"), "/audio": P("M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"),
  "/sources": P("M6 4h9l3 3v13H6zM9 11h6M9 15h6"), "/health": P("M3 12h4l2-5 4 10 2-5h6"),
};
const LINKS = [
  { href: "/", label: "Ask" }, { href: "/dashboard", label: "Today" }, { href: "/review", label: "Review", badge: true },
  { href: "/capture", label: "Capture" }, { href: "/projects", label: "Projects" }, { href: "/timeline", label: "Timeline" }, { href: "/collection", label: "Collection" }, { href: "/audio", label: "Audio" },
  { href: "/sources", label: "Sources" }, { href: "/health", label: "Health" },
];
const MOBILE = ["/", "/dashboard", "/review", "/capture", "/health"];

export default function Nav() {
  const path = usePathname();
  const [open, setOpen] = useState(0);
  useEffect(() => {
    let alive = true;
    const load = () => api<ReviewItem[]>("v1/review", { quiet: true }).then((r) => alive && setOpen(r.length)).catch(() => alive && setOpen(0));
    load();
    const t = setInterval(load, 60_000);
    return () => { alive = false; clearInterval(t); };
  }, []);
  const active = (h: string) => (h === "/" ? path === "/" : path.startsWith(h));
  return (
    <>
      <aside className="side" aria-label="Main navigation">
        {LINKS.map((l) => (
          <Link key={l.href} href={l.href} className={`navlink ${active(l.href) ? "active" : ""}`} aria-current={active(l.href) ? "page" : undefined}>
            <span className="ico" aria-hidden>{ICON[l.href]}</span>{l.label}{l.badge && open > 0 ? <span className="count">{open}<span className="visually-hidden"> waiting</span></span> : null}
          </Link>
        ))}
      </aside>
      <nav className="tabbar" aria-label="Main navigation">
        {LINKS.filter((l) => MOBILE.includes(l.href)).map((l) => (
          <Link key={l.href} href={l.href} className={active(l.href) ? "active" : ""}>
            <span className="ico" aria-hidden>{ICON[l.href]}</span>{l.label}{l.badge && open > 0 ? <span className="count">{open}<span className="visually-hidden"> waiting</span></span> : null}
          </Link>
        ))}
        <Link href="/sources" className={["/projects", "/timeline", "/sources", "/collection", "/audio"].some(active) ? "active" : ""}><span className="ico" aria-hidden>{P("M5 12h.01M12 12h.01M19 12h.01")}</span>More</Link>
      </nav>
    </>
  );
}

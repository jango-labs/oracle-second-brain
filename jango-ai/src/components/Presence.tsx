"use client";
import { AiuLogo } from "./AiuLogo";
import { usePathname } from "next/navigation";
import { usePresence } from "@/lib/presence";

const TITLES: [string, string][] = [["/dashboard", "Today"], ["/review", "Needs review"], ["/capture", "Capture"], ["/projects", "Projects"], ["/timeline", "Timeline"], ["/collection", "Collection"], ["/audio", "Audio"], ["/sources", "Sources"], ["/health", "Health"]];

export default function PresenceBar() {
  const { state, message } = usePresence();
  const path = usePathname();
  const where = TITLES.find(([p]) => path.startsWith(p))?.[1] ?? "Ask";
  const label = state === "processing" ? "Working…" : state === "complete" ? "Done" : state === "error" ? "Something went wrong" : "Ready";
  return (
    <header className="topbar" data-state={state}>
      <span className="mark uni-brand" aria-hidden="true"><AiuLogo size={30} /></span>
      <div className="grow">
        <div className="eyebrow">The Oracle</div>
        <div className="where">{where}</div>
      </div>
      <div className={`status ${state}`} role={state === "error" ? "alert" : "status"} aria-live="polite">
        <span className="dot" aria-hidden="true">{state === "error" ? "!" : ""}</span>
        <span>{label}</span>
        {state === "error" && message ? <span className="visually-hidden">: {message}</span> : null}
      </div>
    </header>
  );
}

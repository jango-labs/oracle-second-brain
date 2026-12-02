"use client";
import { useEffect } from "react";

export default function RegisterSW() {
  useEffect(() => {
    // Service workers need a secure context (https via Tailscale Serve, or localhost).
    if (window.isSecureContext && "serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => { /* installability is optional */ });
    }
  }, []);
  return null;
}

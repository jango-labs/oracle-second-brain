import type { Metadata, Viewport } from "next";
import "@fontsource-variable/inter";
import "@fontsource-variable/inter-tight";
import "@fontsource/ibm-plex-mono/400.css";
import "./aiu-tokens.css";
import "./universe.css";          // shared AI Universe identity (vendored from universe-identity)
import "./universe-adapter.css";
import "./globals.css";
import Nav from "@/components/Nav";
import PresenceBar from "@/components/Presence";
import RegisterSW from "@/components/RegisterSW";

export const metadata: Metadata = {
  title: "The Oracle",
  description: "Your private Second Brain",
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, title: "The Oracle", statusBarStyle: "black-translucent" },
  icons: { icon: "/icons/icon-192.png", apple: "/icons/apple-touch-icon.png" },
};
export const viewport: Viewport = {
  themeColor: "#060709", colorScheme: "dark",
  width: "device-width", initialScale: 1, viewportFit: "cover",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a className="skip" href="#main">Skip to content</a>
        <div className="shell">
          <Nav />
          <main id="main" tabIndex={-1}><PresenceBar />{children}</main>
        </div>
        <RegisterSW />
      </body>
    </html>
  );
}

import type { Metadata } from "next";
import localFont from "next/font/local";
import Link from "next/link";
import { MetaProvider } from "@/components/meta";
import "./globals.css";

// Both fonts are under the SIL Open Font License and are served from this app.
const sans = localFont({
  src: "../../node_modules/@fontsource-variable/bricolage-grotesque/files/bricolage-grotesque-latin-opsz-normal.woff2",
  weight: "200 800",
  variable: "--font-grotesque",
});

const mono = localFont({
  src: [
    { path: "../../node_modules/@fontsource/ibm-plex-mono/files/ibm-plex-mono-latin-400-normal.woff2", weight: "400" },
    { path: "../../node_modules/@fontsource/ibm-plex-mono/files/ibm-plex-mono-latin-600-normal.woff2", weight: "600" },
  ],
  variable: "--font-plex",
  preload: false,
});

export const metadata: Metadata = {
  title: "Docs Medic",
  description: "Follow a setup guide in a sandbox, find the step that breaks, and fix the docs.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`}>
      <body>
        <MetaProvider>
          <nav className="flex items-baseline gap-6 border-b border-rule px-4 py-3 sm:px-8">
            <Link href="/" className="mr-auto text-lg font-extrabold tracking-tight">
              Docs Medic
            </Link>
            <Link href="/" className="text-sm hover:underline">
              Runs
            </Link>
            <Link href="/benchmarks" className="text-sm hover:underline">
              Benchmarks
            </Link>
          </nav>
          <main className="mx-auto max-w-6xl px-4 py-8 sm:px-8">{children}</main>
        </MetaProvider>
      </body>
    </html>
  );
}

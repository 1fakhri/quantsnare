import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Quantsnare: which endpoints are really serving the model?",
  description:
    "A Bittensor subnet that audits AI inference endpoints with planted, committed tests. Every verdict is checkable.",
};

export const viewport: Viewport = { themeColor: "#0d0e10", colorScheme: "dark" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${GeistSans.variable} ${GeistMono.variable}`}>
      <body className="bg-bg text-body text-fg-1">{children}</body>
    </html>
  );
}

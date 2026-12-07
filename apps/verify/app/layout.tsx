import type { Metadata, Viewport } from "next";
import { Golos_Text } from "next/font/google";
import "./globals.css";

// Self-hosted at build time by next/font: nothing is fetched from Google at runtime (strict CSP).
const golos = Golos_Text({ subsets: ["latin", "cyrillic"], weight: ["400", "500", "600", "700"], variable: "--font-golos", display: "swap" });

export const metadata: Metadata = {
  title: "VERIQ — shaxsni tasdiqlash",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#1b2228" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="uz" className={golos.variable}>
      <body className="min-h-dvh">{children}</body>
    </html>
  );
}

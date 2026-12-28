import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Voice Agents Console — MMA Digital Labs",
  description: "Dual-mode Voice Agents Console: V1 reference console and V2 MMA Voice Intelligence Engine.",
};

export const viewport: Viewport = {
  themeColor: "#090e1a",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}

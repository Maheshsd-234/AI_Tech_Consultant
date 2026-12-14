import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AI Tech Consultant — Knowledge Brain, Inbox Agent & Scope Builder",
  description: "Business Labs Capstone: Connected Knowledge Brain, Inbox Agent, and Meeting-to-Scope workspace.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}

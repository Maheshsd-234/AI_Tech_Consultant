"use client";

import React, { useEffect, useState } from "react";
import { BookOpen, Briefcase, Mail } from "lucide-react";
import InboxReviewTab from "./components/InboxReviewTab";
import KnowledgeChatTab from "./components/KnowledgeChatTab";
import ScopeBuilderTab from "./components/ScopeBuilderTab";

export default function HomePage() {
  const [tab, setTab] = useState<"knowledge" | "inbox" | "scope">("knowledge");
  const [urls, setUrls] = useState({
    kbApiUrl: "http://127.0.0.1:8001",
    scopeApiUrl: "http://127.0.0.1:8002",
    llmProvider: "loading...",
    fastModel: "",
  });

  useEffect(() => {
    fetch("/api/config")
      .then((r) => r.json())
      .then((d) => setUrls(d))
      .catch(() => {});
  }, []);

  return (
    <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column" }}>
      <header
        style={{
          background: "#0f172a",
          color: "#fff",
          padding: "14px 24px",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div>
          <div style={{ fontWeight: 700, fontSize: 17 }}>AI Tech Consultant</div>
          <div style={{ fontSize: 12, color: "#94a3b8" }}>
            Shared Knowledge Brain (Task 1) → Inbox Agent (Task 2) &amp; Meeting-to-Scope (Task 3) · Active provider: {urls.llmProvider} ({urls.fastModel})
          </div>
        </div>
        <nav style={{ display: "flex", gap: 8 }}>
          {(
            [
              ["knowledge", "1. Knowledge Chat", BookOpen],
              ["inbox", "2. Inbox Review", Mail],
              ["scope", "3. Scope Builder", Briefcase],
            ] as const
          ).map(([key, label, Icon]) => {
            const active = tab === key;
            return (
              <button
                key={key}
                onClick={() => setTab(key)}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "8px 14px",
                  borderRadius: 8,
                  border: "none",
                  fontWeight: 600,
                  fontSize: 13,
                  background: active ? "#2563eb" : "#1e293b",
                  color: active ? "#fff" : "#cbd5e1",
                }}
              >
                <Icon size={15} /> {label}
              </button>
            );
          })}
        </nav>
      </header>

      <main style={{ maxWidth: 1400, width: "100%", margin: "20px auto", padding: "0 20px", flex: 1 }}>
        {tab === "knowledge" && <KnowledgeChatTab kbApiUrl={urls.kbApiUrl} />}
        {tab === "inbox" && <InboxReviewTab />}
        {tab === "scope" && <ScopeBuilderTab scopeApiUrl={urls.scopeApiUrl} />}
      </main>
    </div>
  );
}

"use client";

import React, { useEffect, useState } from "react";
import { BookOpen, Briefcase, LogOut, Mail } from "lucide-react";
import InboxReviewTab from "./components/InboxReviewTab";
import KnowledgeChatTab from "./components/KnowledgeChatTab";
import ScopeBuilderTab from "./components/ScopeBuilderTab";

export default function HomePage() {
  const [tab, setTab] = useState<"knowledge" | "inbox" | "scope">("knowledge");
  const [authRequired, setAuthRequired] = useState(false);
  const [info, setInfo] = useState({
    llmProvider: "loading...",
    fastModel: "",
  });

  useEffect(() => {
    fetch("/api/config")
      .then((r) => r.json())
      .then((d) => setInfo(d))
      .catch(() => {});
    fetch("/api/auth")
      .then((r) => r.json())
      .then((d) => setAuthRequired(Boolean(d.authRequired)))
      .catch(() => {});
  }, []);

  async function logout() {
    await fetch("/api/auth", { method: "DELETE" });
    window.location.href = "/login";
  }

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
            Shared Knowledge Brain (Task 1) → Inbox Agent (Task 2) &amp; Meeting-to-Scope (Task 3) · Active provider: {info.llmProvider} ({info.fastModel})
          </div>
        </div>
        <nav style={{ display: "flex", gap: 8, alignItems: "center" }}>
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
          {authRequired && (
            <button
              onClick={logout}
              title="Sign out"
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 6,
                padding: "8px 12px",
                borderRadius: 8,
                border: "1px solid #334155",
                fontWeight: 500,
                fontSize: 12.5,
                background: "transparent",
                color: "#cbd5e1",
              }}
            >
              <LogOut size={14} /> Sign Out
            </button>
          )}
        </nav>
      </header>

      <main style={{ maxWidth: 1400, width: "100%", margin: "20px auto", padding: "0 20px", flex: 1 }}>
        {tab === "knowledge" && <KnowledgeChatTab kbApiUrl="/api/kb" />}
        {tab === "inbox" && <InboxReviewTab />}
        {tab === "scope" && <ScopeBuilderTab scopeApiUrl="/api/scope" />}
      </main>
    </div>
  );
}

"use client";

import React, { useEffect, useState } from "react";
import { AlertCircle, Check, Edit3, Lock, ShieldCheck, Sparkles, XCircle } from "lucide-react";
import type { CategoryAutonomyState, CustomerEmail, DraftInteractionRecord } from "@/types";

interface EnrichedEmail extends CustomerEmail {
  latestInteraction: DraftInteractionRecord | null;
}

interface PromptVersionInfo {
  version: string;
  label: string;
  notes: string;
}

export default function InboxReviewTab() {
  const [emails, setEmails] = useState<EnrichedEmail[]>([]);
  const [selectedId, setSelectedId] = useState<string>("EM-001");
  const [autonomy, setAutonomy] = useState<CategoryAutonomyState[]>([]);
  const [activePrompt, setActivePrompt] = useState<string>("v1.1");
  const [promptVersions, setPromptVersions] = useState<PromptVersionInfo[]>([]);
  const [draftText, setDraftText] = useState<string>("");
  const [correctionReason, setCorrectionReason] = useState<string>("");
  const [processing, setProcessing] = useState<boolean>(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [categoryFilter, setCategoryFilter] = useState<string>("all");

  async function loadInbox() {
    const [eRes, pRes] = await Promise.all([fetch("/api/inbox/emails"), fetch("/api/inbox/prompts")]);
    if (eRes.ok) {
      const data = await eRes.json();
      setEmails(data.emails);
      setAutonomy(data.autonomy);
      setActivePrompt(data.activePromptVersion);
    }
    if (pRes.ok) {
      const pData = await pRes.json();
      setPromptVersions(pData.versions);
      setActivePrompt(pData.activeVersion);
    }
  }

  useEffect(() => {
    loadInbox();
  }, []);

  const selected = emails.find((e) => e.id === selectedId) ?? emails[0] ?? null;

  useEffect(() => {
    if (selected?.latestInteraction) {
      setDraftText(
        selected.latestInteraction.finalSentReply ||
          selected.latestInteraction.humanEditedReply ||
          selected.latestInteraction.generatedDraft
      );
    } else {
      setDraftText("");
    }
    setCorrectionReason("");
  }, [selectedId, emails.length]);

  async function processSelected() {
    if (!selected) return;
    setProcessing(true);
    setStatusMsg(null);
    try {
      const resp = await fetch("/api/inbox/process", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ emailId: selected.id, promptVersion: activePrompt }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Processing failed");
      setDraftText(data.interaction.generatedDraft);
      setStatusMsg(
        data.autoSent
          ? `Auto-sent under enabled autonomy for ${data.interaction.predictedCategory}!`
          : `Draft generated via Task 1 API (${data.interaction.knowledgeStatus}) using ${data.interaction.model}.`
      );
      await loadInbox();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "Failed to process email");
    } finally {
      setProcessing(false);
    }
  }

  async function submitReview(action: "approve" | "edit" | "reject" | "escalate") {
    if (!selected?.latestInteraction) return;
    setStatusMsg(null);
    const resp = await fetch("/api/inbox/review", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        interactionId: selected.latestInteraction.interactionId,
        action,
        finalReply: draftText,
        correctionReason: correctionReason || undefined,
        questionForExpert: selected.subject,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      setStatusMsg(data.error || "Review failed");
      return;
    }
    setStatusMsg(
      `Recorded '${data.interaction.approvalOutcome}'. Streak for ${data.autonomy.category}: ${data.autonomy.consecutiveUnedited}/20.`
    );
    await loadInbox();
  }

  async function switchPrompt(version: string) {
    const resp = await fetch("/api/inbox/prompts", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ version }),
    });
    if (resp.ok) {
      setActivePrompt(version);
      setStatusMsg(`Switched active drafting prompt to ${version}.`);
    }
  }

  async function toggleAutonomy(cat: string, enabled: boolean) {
    const resp = await fetch("/api/inbox/autonomy", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ category: cat, enabled }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      setStatusMsg(data.error);
      return;
    }
    setAutonomy(data.autonomy);
  }

  const visibleEmails = emails.filter(
    (e) => categoryFilter === "all" || e.expectedCategory === categoryFilter
  );

  return (
    <div style={{ display: "grid", gridTemplateColumns: "320px 1fr 310px", gap: 16, alignItems: "start" }}>
      {/* Left: Email Queue */}
      <div style={cardStyle}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
          <strong style={{ fontSize: 14 }}>Customer Inbox ({visibleEmails.length}/{emails.length})</strong>
        </div>
        <select
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
          style={{ width: "100%", padding: 7, borderRadius: 6, border: "1px solid var(--border)", marginBottom: 10, fontSize: 13 }}
        >
          <option value="all">All categories</option>
          <option value="how_to">How-to</option>
          <option value="troubleshooting">Troubleshooting</option>
          <option value="project_request">Project Request</option>
          <option value="refund_cancellation">Refund / Cancellation</option>
          <option value="complaint">Complaint</option>
          <option value="quote_request">Quote Request</option>
          <option value="follow_up">Follow-up</option>
        </select>

        <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 620, overflowY: "auto" }}>
          {visibleEmails.map((em) => {
            const active = em.id === selected?.id;
            const outcome = em.latestInteraction?.approvalOutcome;
            return (
              <button
                key={em.id}
                onClick={() => setSelectedId(em.id)}
                style={{
                  textAlign: "left",
                  padding: 10,
                  borderRadius: 8,
                  border: active ? "2px solid var(--primary)" : "1px solid var(--border)",
                  background: active ? "#eff6ff" : "#fff",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, marginBottom: 4 }}>
                  <span style={{ fontWeight: 700, color: "var(--muted)" }}>
                    {em.id} · {em.split.toUpperCase()}
                  </span>
                  <span style={{ textTransform: "uppercase", fontWeight: 600, color: "#1e40af" }}>
                    {em.expectedCategory.replace("_", " ")}
                  </span>
                </div>
                <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 2 }}>{em.subject}</div>
                <div style={{ fontSize: 12, color: "var(--muted)", display: "flex", justifyContent: "space-between" }}>
                  <span>{em.fromName}</span>
                  {outcome && <span style={{ color: "#059669", fontWeight: 600 }}>{outcome}</span>}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Center: Email Details, Evidence & Review Controls */}
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        {selected && (
          <>
            <div style={cardStyle}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
                <div>
                  <div style={{ fontSize: 12, color: "var(--muted)" }}>
                    From: {selected.fromName} &lt;{selected.fromEmail}&gt; · {selected.receivedAt}
                  </div>
                  <h3 style={{ margin: "4px 0 8px 0", fontSize: 17 }}>{selected.subject}</h3>
                </div>
                <button onClick={processSelected} disabled={processing} style={primaryBtnStyle}>
                  <Sparkles size={14} /> {processing ? "Drafting via Task 1..." : "Classify & Draft Reply"}
                </button>
              </div>
              <div style={{ padding: 12, background: "var(--surface-muted)", borderRadius: 8, fontSize: 14, whiteSpace: "pre-wrap" }}>
                {selected.body}
              </div>
              {selected.previousContext && (
                <div style={{ marginTop: 8, fontSize: 12.5, color: "#1e40af" }}>
                  <strong>Follow-up Thread Context:</strong> {selected.previousContext}
                </div>
              )}
              {statusMsg && (
                <div style={{ marginTop: 10, padding: 9, background: "#eff6ff", borderRadius: 6, fontSize: 13, color: "#1e3a8a" }}>
                  {statusMsg}
                </div>
              )}
            </div>

            {selected.latestInteraction && (
              <div style={cardStyle}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, flexWrap: "wrap", gap: 8 }}>
                  <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                    <span style={badgeStyle("#dbeafe", "#1e40af")}>
                      Category: {selected.latestInteraction.predictedCategory}
                    </span>
                    <span style={badgeStyle("#fef3c7", "#92400e")}>
                      Risk: {selected.latestInteraction.riskLevel}
                    </span>
                    <span style={badgeStyle("#f1f5f9", "#334155")}>
                      KB: {selected.latestInteraction.knowledgeStatus}
                    </span>
                  </div>
                  <span style={{ fontSize: 12, color: "var(--muted)" }}>
                    Prompt {selected.latestInteraction.promptVersion} · {selected.latestInteraction.model} · {selected.latestInteraction.latencyMs}ms
                  </span>
                </div>

                {selected.latestInteraction.policyWarnings.length > 0 && (
                  <div style={{ padding: 10, background: "#fef2f2", border: "1px solid #fecaca", borderRadius: 8, marginBottom: 10, fontSize: 13, color: "#991b1b" }}>
                    <AlertCircle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
                    <strong>Policy / Safety Guardrail:</strong> {selected.latestInteraction.policyWarnings.join("; ")}
                  </div>
                )}

                {selected.latestInteraction.retrievedSources.length > 0 && (
                  <div style={{ marginBottom: 12, fontSize: 12.5 }}>
                    <strong>Retrieved Task 1 Evidence:</strong>
                    <ul style={{ margin: "4px 0 0 18px", padding: 0 }}>
                      {selected.latestInteraction.retrievedSources.map((s, i) => (
                        <li key={i}>
                          <a href={s.url} target="_blank" rel="noreferrer" style={{ color: "var(--primary)" }}>
                            {s.title}
                          </a>{" "}
                          (relevance {s.relevance.toFixed(2)})
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                <label style={{ display: "block", fontWeight: 600, fontSize: 13, marginBottom: 6 }}>
                  Draft Reply (editable before sending — normalized diff checks whether you edited it)
                </label>
                <textarea
                  rows={8}
                  value={draftText}
                  onChange={(e) => setDraftText(e.target.value)}
                  style={{ width: "100%", padding: 10, borderRadius: 8, border: "1px solid var(--border)", fontSize: 13.5 }}
                />

                <input
                  type="text"
                  placeholder="Optional reason for edit/rejection (stored in feedback history)..."
                  value={correctionReason}
                  onChange={(e) => setCorrectionReason(e.target.value)}
                  style={{ width: "100%", padding: 8, marginTop: 8, borderRadius: 6, border: "1px solid var(--border)", fontSize: 13 }}
                />

                <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
                  <button onClick={() => submitReview("approve")} style={{ ...primaryBtnStyle, background: "#059669" }}>
                    <Check size={14} /> Approve & Send
                  </button>
                  <button onClick={() => submitReview("edit")} style={secondaryBtnStyle}>
                    <Edit3 size={14} /> Save Edit & Send
                  </button>
                  <button onClick={() => submitReview("reject")} style={{ ...secondaryBtnStyle, color: "#dc2626" }}>
                    <XCircle size={14} /> Reject & Replace
                  </button>
                  <button onClick={() => submitReview("escalate")} style={secondaryBtnStyle}>
                    Escalate to KB Expert
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {/* Right: Prompt Versions & 20-Consecutive-Approval Autonomy Rules */}
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div style={cardStyle}>
          <strong style={{ fontSize: 14, display: "block", marginBottom: 8 }}>Prompt Versioning & Rollback</strong>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {promptVersions.map((pv) => (
              <div
                key={pv.version}
                style={{
                  padding: 8,
                  borderRadius: 8,
                  border: activePrompt === pv.version ? "2px solid var(--primary)" : "1px solid var(--border)",
                  fontSize: 12.5,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <strong>{pv.version}: {pv.label}</strong>
                  {activePrompt !== pv.version && (
                    <button onClick={() => switchPrompt(pv.version)} style={{ ...secondaryBtnStyle, padding: "3px 8px", fontSize: 11 }}>
                      Activate
                    </button>
                  )}
                </div>
                <div style={{ color: "var(--muted)", marginTop: 4 }}>{pv.notes}</div>
              </div>
            ))}
          </div>
        </div>

        <div style={cardStyle}>
          <strong style={{ fontSize: 14, display: "block", marginBottom: 4 }}>
            <ShieldCheck size={15} style={{ verticalAlign: "middle", marginRight: 6 }} />
            20-Consecutive-Approval Tracker
          </strong>
          <p style={{ margin: "0 0 10px 0", fontSize: 12, color: "var(--muted)" }}>
            Eligible after 20 unedited approvals in a row. Financial, complaint, and quote categories stay safety-locked.
          </p>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {autonomy.map((a) => {
              const pct = Math.min(100, (a.consecutiveUnedited / 20) * 100);
              return (
                <div key={a.category} style={{ fontSize: 12, borderBottom: "1px solid var(--surface-muted)", paddingBottom: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                    <span style={{ fontWeight: 600 }}>{a.category}</span>
                    <span>{a.consecutiveUnedited}/20</span>
                  </div>
                  <div style={{ height: 6, background: "#e2e8f0", borderRadius: 999, overflow: "hidden", marginBottom: 4 }}>
                    <div style={{ width: `${pct}%`, height: "100%", background: a.safetyLocked ? "#94a3b8" : "#059669" }} />
                  </div>
                  {a.safetyLocked ? (
                    <div style={{ color: "var(--muted)", fontSize: 11 }}>
                      <Lock size={11} style={{ verticalAlign: "middle", marginRight: 4 }} />
                      Safety locked (human review always required)
                    </div>
                  ) : (
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span style={{ color: a.eligibleForAutonomy ? "#059669" : "var(--muted)", fontSize: 11 }}>
                        {a.eligibleForAutonomy ? "Eligible for autonomy" : `Reviewed: ${a.totalReviewed}`}
                      </span>
                      {a.eligibleForAutonomy && (
                        <button
                          onClick={() => toggleAutonomy(a.category, !a.autonomyEnabled)}
                          style={{ ...secondaryBtnStyle, padding: "2px 8px", fontSize: 11 }}
                        >
                          {a.autonomyEnabled ? "Disable Auto-Send" : "Enable Auto-Send"}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}

function badgeStyle(bg: string, color: string): React.CSSProperties {
  return {
    padding: "2px 8px",
    borderRadius: 999,
    fontSize: 11.5,
    fontWeight: 600,
    background: bg,
    color,
  };
}

const cardStyle: React.CSSProperties = {
  background: "var(--surface)",
  border: "1px solid var(--border)",
  borderRadius: 12,
  padding: 16,
};

const primaryBtnStyle: React.CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  background: "var(--primary)",
  color: "#fff",
  border: "none",
  borderRadius: 8,
  padding: "8px 14px",
  fontWeight: 600,
  fontSize: 13,
};

const secondaryBtnStyle: React.CSSProperties = {
  display: "inline-flex",
  alignItems: "center",
  gap: 6,
  background: "var(--surface-muted)",
  color: "var(--text)",
  border: "1px solid var(--border)",
  borderRadius: 8,
  padding: "7px 12px",
  fontWeight: 500,
  fontSize: 13,
};

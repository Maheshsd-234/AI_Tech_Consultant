"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, BookOpen, CheckCircle2, HelpCircle, RefreshCw, Send, ShieldAlert } from "lucide-react";

interface SourceItem {
  title: string;
  url: string;
  heading: string;
  relevance: number;
  snippet: string;
  source_kind?: string;
}

interface ImageItem {
  image_id: string;
  url: string;
  local_url?: string | null;
  description: string;
  uncertain: boolean;
  article_id: string;
}

interface QueryResponse {
  answer: string;
  status: "answered" | "insufficient_evidence";
  sources: SourceItem[];
  images: ImageItem[];
  confidence: number;
  needs_human: boolean;
  escalation_id?: string | null;
  escalation_reason?: string | null;
  model: string;
  provider: string;
  latency_ms: number;
  cost_usd: number;
}

interface EscalationItem {
  escalation_id: string;
  question: string;
  reason: string;
  requester: string;
  status: string;
  expert_answer?: string | null;
  approved_by?: string | null;
  created_at: string;
}

interface HealthInfo {
  status: string;
  provider: string;
  embedding_model: string;
  articles_active: number;
  chunks_indexed: number;
  expert_records: number;
  open_escalations: number;
}

export default function KnowledgeChatTab({ kbApiUrl }: { kbApiUrl: string }) {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [question, setQuestion] = useState("How does a member cancel their account and what happens to recurring subscriptions?");
  const [mode, setMode] = useState<"hybrid" | "semantic" | "keyword">("hybrid");
  const [loading, setLoading] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [result, setResult] = useState<QueryResponse | null>(null);

  const [escalations, setEscalations] = useState<EscalationItem[]>([]);
  const [resolveDrafts, setResolveDrafts] = useState<Record<string, string>>({});
  const [ingesting, setIngesting] = useState(false);
  const [ingestMessage, setIngestMessage] = useState<string | null>(null);

  async function refreshStatus() {
    try {
      const [hRes, eRes] = await Promise.all([
        fetch(`${kbApiUrl}/health`, { signal: AbortSignal.timeout(4000) }),
        fetch(`${kbApiUrl}/escalations`, { signal: AbortSignal.timeout(4000) }),
      ]);
      if (!hRes.ok) throw new Error(`HTTP ${hRes.status}`);
      setHealth(await hRes.json());
      setHealthError(null);
      if (eRes.ok) setEscalations(await eRes.json());
    } catch (err) {
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : "Knowledge service unavailable");
    }
  }

  useEffect(() => {
    refreshStatus();
  }, [kbApiUrl]);

  async function askQuestion(e: React.FormEvent) {
    e.preventDefault();
    if (!question.trim()) return;
    setLoading(true);
    setQueryError(null);
    try {
      const resp = await fetch(`${kbApiUrl}/query`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question, mode, top_k: 5, auto_escalate: false, requester: "knowledge-chat" }),
      });
      if (!resp.ok) throw new Error(`Knowledge Brain returned HTTP ${resp.status}`);
      setResult(await resp.json());
    } catch (err) {
      setResult(null);
      setQueryError(
        `Knowledge service unavailable: ${err instanceof Error ? err.message : "Failed to reach Task 1 API"}`
      );
    } finally {
      setLoading(false);
    }
  }

  async function escalateCurrent() {
    if (!result) return;
    try {
      await fetch(`${kbApiUrl}/escalations`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          question,
          reason: result.escalation_reason || "Insufficient evidence in help center",
          evidence: result.sources,
          requester: "knowledge-chat",
        }),
      });
      await refreshStatus();
    } catch {
      setQueryError("Could not create escalation — Knowledge service unavailable.");
    }
  }

  async function resolveEscalation(id: string) {
    const answer = (resolveDrafts[id] || "").trim();
    if (!answer) return;
    const resp = await fetch(`${kbApiUrl}/escalations/${id}/resolve`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        expert_answer: answer,
        approved_by: "Senior Consultant",
        scope_note: "general",
      }),
    });
    if (resp.ok) {
      setResolveDrafts((prev) => ({ ...prev, [id]: "" }));
      await refreshStatus();
    }
  }

  async function triggerIngestion() {
    setIngesting(true);
    setIngestMessage(null);
    try {
      const resp = await fetch(`${kbApiUrl}/ingestion/run`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ limit: 15, describe_images: true }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      setIngestMessage(
        `Sync complete: +${data.report.added} added, ${data.report.updated} updated, ${data.report.removed} removed, ${data.report.chunks_indexed} chunks indexed.`
      );
      await refreshStatus();
    } catch (err) {
      setIngestMessage(`Sync failed: ${err instanceof Error ? err.message : "Error"}`);
    } finally {
      setIngesting(false);
    }
  }

  return (
    <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: 20, alignItems: "start" }}>
      <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        {/* Health Banner */}
        <div style={cardStyle}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              {health ? (
                <CheckCircle2 size={18} color="#059669" />
              ) : (
                <AlertTriangle size={18} color="#dc2626" />
              )}
              <div>
                <div style={{ fontWeight: 600, fontSize: 14 }}>
                  {health ? "Knowledge Brain Online" : "Knowledge Service Unavailable"}
                </div>
                <div style={{ fontSize: 12, color: "var(--muted)" }}>
                  {health
                    ? `${health.articles_active} active articles · ${health.chunks_indexed} chunks · ${health.expert_records} expert answers · ${health.provider} (${health.embedding_model})`
                    : healthError || `Cannot connect to ${kbApiUrl}`}
                </div>
              </div>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button onClick={refreshStatus} style={secondaryBtnStyle}>
                <RefreshCw size={14} /> Refresh
              </button>
              <button onClick={triggerIngestion} disabled={ingesting || !health} style={secondaryBtnStyle}>
                {ingesting ? "Syncing 15 pages..." : "Run Incremental Sync (15)"}
              </button>
            </div>
          </div>
          {ingestMessage && (
            <div style={{ marginTop: 10, padding: 8, background: "#f1f5f9", borderRadius: 6, fontSize: 13 }}>
              {ingestMessage}
            </div>
          )}
        </div>

        {/* Question Form */}
        <form onSubmit={askQuestion} style={cardStyle}>
          <label style={{ display: "block", fontWeight: 600, marginBottom: 8, fontSize: 14 }}>
            Ask the Product Knowledge Brain (Task 1 API)
          </label>
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            rows={3}
            placeholder="Ask about Brilliant Directories features, settings, billing, or troubleshooting..."
            style={{ width: "100%", padding: 10, borderRadius: 8, border: "1px solid var(--border)", fontSize: 14 }}
          />
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 10, gap: 12 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
              <span style={{ color: "var(--muted)" }}>Retrieval mode:</span>
              <select
                value={mode}
                onChange={(e) => setMode(e.target.value as "hybrid" | "semantic" | "keyword")}
                style={{ padding: "5px 8px", borderRadius: 6, border: "1px solid var(--border)" }}
              >
                <option value="hybrid">Hybrid (FTS5 + Vector + RRF)</option>
                <option value="semantic">Semantic Vector</option>
                <option value="keyword">Keyword BM25</option>
              </select>
            </div>
            <button type="submit" disabled={loading} style={primaryBtnStyle}>
              <Send size={14} /> {loading ? "Searching & Answering..." : "Ask Knowledge Brain"}
            </button>
          </div>
        </form>

        {/* Visible Failure Banner */}
        {queryError && (
          <div style={{ ...cardStyle, borderColor: "#fecaca", background: "#fef2f2", color: "#991b1b" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 600 }}>
              <ShieldAlert size={18} /> {queryError}
            </div>
          </div>
        )}

        {/* Answer & Citations */}
        {result && (
          <div style={cardStyle}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <span
                style={{
                  padding: "3px 10px",
                  borderRadius: 999,
                  fontSize: 12,
                  fontWeight: 600,
                  background: result.status === "answered" ? "#dcfce7" : "#fef3c7",
                  color: result.status === "answered" ? "#166534" : "#92400e",
                }}
              >
                {result.status === "answered" ? "Grounded Answer" : "Insufficient Evidence — Escalation Recommended"}
              </span>
              <span style={{ fontSize: 12, color: "var(--muted)" }}>
                Confidence: {(result.confidence * 100).toFixed(0)}% · {result.latency_ms} ms · ${result.cost_usd.toFixed(5)} · {result.model}
              </span>
            </div>

            <div style={{ whiteSpace: "pre-wrap", fontSize: 14.5, marginBottom: 14 }}>{result.answer}</div>

            {result.needs_human && (
              <div style={{ padding: 12, background: "#fffbeb", border: "1px solid #fde68a", borderRadius: 8, marginBottom: 14 }}>
                <div style={{ fontWeight: 600, fontSize: 13, color: "#92400e", marginBottom: 6 }}>
                  <HelpCircle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
                  {result.escalation_reason || "Evidence insufficient to answer safely."}
                </div>
                <button onClick={escalateCurrent} style={secondaryBtnStyle}>
                  Create Human Expert Escalation Task
                </button>
              </div>
            )}

            {result.sources.length > 0 && (
              <div style={{ borderTop: "1px solid var(--border)", paddingTop: 12 }}>
                <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 8 }}>
                  <BookOpen size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
                  Verified Source Citations ({result.sources.length})
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {result.sources.map((s, idx) => (
                    <div key={idx} style={{ padding: 10, background: "var(--surface-muted)", borderRadius: 8, fontSize: 13 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                        <a href={s.url} target="_blank" rel="noreferrer" style={{ color: "var(--primary)", fontWeight: 600 }}>
                          {s.title} — {s.heading}
                        </a>
                        <span style={{ color: "var(--muted)", fontSize: 12 }}>score {s.relevance.toFixed(2)}</span>
                      </div>
                      <div style={{ color: "var(--muted)", fontSize: 12, marginTop: 4 }}>{s.snippet}...</div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {result.images.length > 0 && (
              <div style={{ borderTop: "1px solid var(--border)", paddingTop: 12, marginTop: 12 }}>
                <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 8 }}>
                  Referenced Screenshots ({result.images.length})
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 10 }}>
                  {result.images.map((im) => (
                    <div key={im.image_id} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 8, fontSize: 12 }}>
                      {im.local_url && (
                        <img
                          src={`${kbApiUrl}${im.local_url}`}
                          alt={im.description}
                          style={{ width: "100%", maxHeight: 120, objectFit: "contain", borderRadius: 4, marginBottom: 6 }}
                        />
                      )}
                      <div>{im.description}</div>
                      {im.uncertain && (
                        <div style={{ color: "var(--warning)", marginTop: 4, fontWeight: 600 }}>
                          Marked uncertain by vision model
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Right Column: Human Expert Escalation Queue */}
      <div style={cardStyle}>
        <h3 style={{ margin: "0 0 10px 0", fontSize: 15 }}>Human Expert Escalations ({escalations.length})</h3>
        <p style={{ margin: "0 0 12px 0", fontSize: 12.5, color: "var(--muted)" }}>
          Unanswered questions flow here. Approved expert answers are indexed as versioned knowledge records.
        </p>
        {escalations.length === 0 ? (
          <div style={{ fontSize: 13, color: "var(--muted)", padding: 12, background: "var(--surface-muted)", borderRadius: 8 }}>
            No escalations yet. Try asking an unsupported question to test abstention & escalation.
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 12, maxHeight: 540, overflowY: "auto" }}>
            {escalations.map((esc) => (
              <div key={esc.escalation_id} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 10, fontSize: 13 }}>
                <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                  <strong>{esc.escalation_id}</strong>
                  <span
                    style={{
                      fontSize: 11,
                      padding: "2px 8px",
                      borderRadius: 999,
                      background: esc.status === "open" ? "#fef3c7" : "#dcfce7",
                      color: esc.status === "open" ? "#92400e" : "#166534",
                    }}
                  >
                    {esc.status}
                  </span>
                </div>
                <div style={{ fontWeight: 500, marginBottom: 4 }}>{esc.question}</div>
                <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 8 }}>{esc.reason}</div>
                {esc.status === "open" ? (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    <textarea
                      rows={2}
                      placeholder="Enter verified expert answer..."
                      value={resolveDrafts[esc.escalation_id] || ""}
                      onChange={(e) => setResolveDrafts((p) => ({ ...p, [esc.escalation_id]: e.target.value }))}
                      style={{ width: "100%", padding: 6, borderRadius: 6, border: "1px solid var(--border)", fontSize: 12.5 }}
                    />
                    <button onClick={() => resolveEscalation(esc.escalation_id)} style={primaryBtnStyle}>
                      Approve & Index Answer
                    </button>
                  </div>
                ) : (
                  <div style={{ background: "#f0fdf4", padding: 8, borderRadius: 6, fontSize: 12 }}>
                    <strong>Expert Answer ({esc.approved_by}):</strong> {esc.expert_answer}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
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

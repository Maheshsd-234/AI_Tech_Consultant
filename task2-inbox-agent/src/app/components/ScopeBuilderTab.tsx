"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, FileDiff, FileText, Play, ShieldCheck } from "lucide-react";

interface TranscriptMeta {
  transcript_id: string;
  title: string;
  meeting_date: string;
  project_id: string;
  is_followup: boolean;
  preview: string;
}

interface RequirementItem {
  req_id: string;
  description: string;
  source_quote: string;
  explicit_or_inferred: string;
  status: string;
  priority: string;
  feasibility: string;
  feasibility_notes: string;
  kb_sources: Array<{ title: string; url: string }>;
  acceptance_criteria: string;
}

interface TaskEstimateItem {
  task_name: string;
  req_id: string;
  low_hours: number;
  likely_hours: number;
  high_hours: number;
  reasoning: string;
  assumptions: string;
}

interface ScopeDiffItem {
  change_type: "added" | "modified" | "removed" | "out_of_scope";
  req_id: string;
  summary: string;
  details: string;
  hour_delta_likely: number;
}

interface ProjectVersion {
  version: number;
  status: "draft" | "approved" | "sent";
  approved_by?: string | null;
  approved_at?: string | null;
  requirements: RequirementItem[];
  scope_of_work: Record<string, unknown>;
  estimates: TaskEstimateItem[];
  total_low_hours: number;
  total_likely_hours: number;
  total_high_hours: number;
  proposal_markdown: string;
  diff_from_baseline: ScopeDiffItem[];
}

export default function ScopeBuilderTab({ scopeApiUrl }: { scopeApiUrl: string }) {
  const [healthy, setHealthy] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [transcripts, setTranscripts] = useState<TranscriptMeta[]>([]);
  const [selectedTid, setSelectedTid] = useState<string>("meeting_a");
  const [hourlyRate, setHourlyRate] = useState<number>(75);
  const [project, setProject] = useState<{ project_id: string; latest_version: ProjectVersion; versions: ProjectVersion[] } | null>(null);
  const [running, setRunning] = useState(false);
  const [reviewer, setReviewer] = useState("Lead Tech Consultant");
  const [activeSubTab, setActiveSubTab] = useState<"requirements" | "sow" | "estimates" | "proposal" | "diff">("requirements");

  async function loadInitial() {
    try {
      const [hRes, tRes] = await Promise.all([
        fetch(`${scopeApiUrl}/health`, { signal: AbortSignal.timeout(4000) }),
        fetch(`${scopeApiUrl}/transcripts`, { signal: AbortSignal.timeout(4000) }),
      ]);
      if (!hRes.ok) throw new Error(`HTTP ${hRes.status}`);
      setHealthy(true);
      setErrorMsg(null);
      if (tRes.ok) {
        const tData = await tRes.json();
        setTranscripts(tData.transcripts || []);
      }
    } catch (err) {
      setHealthy(false);
      setErrorMsg(
        `Meeting-to-Scope service unavailable (${err instanceof Error ? err.message : "Network error"}). Start Task 3 on ${scopeApiUrl}.`
      );
    }
  }

  useEffect(() => {
    loadInitial();
  }, [scopeApiUrl]);

  async function runTranscript(tid: string) {
    setRunning(true);
    setErrorMsg(null);
    try {
      const meta = transcripts.find((t) => t.transcript_id === tid);
      const resp = await fetch(`${scopeApiUrl}/projects/analyze`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          transcript_id: tid,
          project_id: meta?.project_id || "PRJ-WEB-01",
          hourly_rate: hourlyRate,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
      setProject(data);
      if (data.latest_version?.diff_from_baseline?.length) {
        setActiveSubTab("diff");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Analysis failed");
    } finally {
      setRunning(false);
    }
  }

  async function approveLatest() {
    if (!project) return;
    const resp = await fetch(`${scopeApiUrl}/projects/${project.project_id}/approve`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ approved_by: reviewer }),
    });
    const data = await resp.json();
    if (resp.ok) setProject(data);
    else setErrorMsg(data.detail || "Approval failed");
  }

  async function sendProposal() {
    if (!project) return;
    const resp = await fetch(`${scopeApiUrl}/projects/${project.project_id}/send`, { method: "POST" });
    const data = await resp.json();
    if (!resp.ok) {
      setErrorMsg(`Blocked: ${data.detail}`);
      return;
    }
    setProject(data);
  }

  const ver = project?.latest_version;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Service Status & Transcript Selector */}
      <div style={cardStyle}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            {healthy ? <CheckCircle2 size={18} color="#059669" /> : <AlertTriangle size={18} color="#dc2626" />}
            <div>
              <div style={{ fontWeight: 600, fontSize: 14 }}>
                {healthy ? "Meeting-to-Scope Multi-Agent Service Online (Task 3)" : "Scope Builder Service Offline"}
              </div>
              <div style={{ fontSize: 12, color: "var(--muted)" }}>
                Pipeline: Transcript Analyst → Product Feasibility (Task 1 API) → Scope Agent → Estimation Agent → Proposal Agent
              </div>
            </div>
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <label style={{ fontSize: 12.5 }}>
              Rate ($/hr):{" "}
              <input
                type="number"
                value={hourlyRate}
                onChange={(e) => setHourlyRate(Number(e.target.value) || 75)}
                style={{ width: 68, padding: 5, borderRadius: 6, border: "1px solid var(--border)" }}
              />
            </label>
            <select
              value={selectedTid}
              onChange={(e) => setSelectedTid(e.target.value)}
              style={{ padding: 7, borderRadius: 6, border: "1px solid var(--border)", fontSize: 13 }}
            >
              {transcripts.map((t) => (
                <option key={t.transcript_id} value={t.transcript_id}>
                  {t.title} ({t.meeting_date})
                </option>
              ))}
            </select>
            <button onClick={() => runTranscript(selectedTid)} disabled={running || !healthy} style={primaryBtnStyle}>
              <Play size={14} /> {running ? "Running 5 Agents..." : "Analyze Transcript"}
            </button>
          </div>
        </div>
        {errorMsg && (
          <div style={{ marginTop: 10, padding: 10, background: "#fef2f2", border: "1px solid #fecaca", borderRadius: 8, color: "#991b1b", fontSize: 13 }}>
            {errorMsg}
          </div>
        )}
      </div>

      {/* Results View */}
      {ver && project && (
        <div style={cardStyle}>
          {/* Approval Gate Header */}
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid var(--border)", paddingBottom: 12, marginBottom: 14, flexWrap: "wrap", gap: 10 }}>
            <div>
              <strong>Project {project.project_id} · Version {ver.version}</strong>{" "}
              <span
                style={{
                  marginLeft: 8,
                  padding: "2px 10px",
                  borderRadius: 999,
                  fontSize: 12,
                  fontWeight: 600,
                  background: ver.status === "approved" || ver.status === "sent" ? "#dcfce7" : "#fef3c7",
                  color: ver.status === "approved" || ver.status === "sent" ? "#166534" : "#92400e",
                }}
              >
                {ver.status.toUpperCase()}
              </span>
              {ver.approved_by && (
                <span style={{ fontSize: 12, color: "var(--muted)", marginLeft: 8 }}>
                  Approved by {ver.approved_by}
                </span>
              )}
            </div>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input
                value={reviewer}
                onChange={(e) => setReviewer(e.target.value)}
                placeholder="Reviewer name"
                style={{ padding: 6, borderRadius: 6, border: "1px solid var(--border)", fontSize: 12.5 }}
              />
              {ver.status === "draft" && (
                <button onClick={approveLatest} style={{ ...primaryBtnStyle, background: "#059669" }}>
                  <ShieldCheck size={14} /> Approve Baseline
                </button>
              )}
              <button onClick={sendProposal} style={secondaryBtnStyle}>
                Send Proposal to Client
              </button>
            </div>
          </div>

          {/* Sub-tabs */}
          <div style={{ display: "flex", gap: 8, marginBottom: 14, flexWrap: "wrap" }}>
            {(
              [
                ["requirements", `Requirements & Feasibility (${ver.requirements.length})`],
                ["sow", "Scope of Work"],
                ["estimates", `Hour Estimates (${ver.total_likely_hours}h likely)`],
                ["proposal", "Client Proposal"],
                ["diff", `Baseline Diff (${ver.diff_from_baseline.length})`],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                onClick={() => setActiveSubTab(key)}
                style={{
                  ...secondaryBtnStyle,
                  background: activeSubTab === key ? "var(--primary)" : "var(--surface-muted)",
                  color: activeSubTab === key ? "#fff" : "var(--text)",
                }}
              >
                {label}
              </button>
            ))}
          </div>

          {activeSubTab === "requirements" && (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {ver.requirements.map((r) => (
                <div key={r.req_id} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 12, fontSize: 13 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 6 }}>
                    <strong>{r.req_id}: {r.description}</strong>
                    <span style={{ padding: "2px 8px", borderRadius: 999, fontSize: 11.5, fontWeight: 600, background: "#eff6ff", color: "#1e40af" }}>
                      {r.feasibility.replace(/_/g, " ")}
                    </span>
                  </div>
                  <div style={{ color: "var(--muted)", fontSize: 12.5, marginBottom: 4 }}>
                    <strong>Source quote:</strong> “{r.source_quote}” ({r.explicit_or_inferred} · {r.priority} · {r.status})
                  </div>
                  <div style={{ fontSize: 12.5 }}>
                    <strong>Feasibility (via Task 1):</strong> {r.feasibility_notes}
                  </div>
                  <div style={{ fontSize: 12.5, marginTop: 4 }}>
                    <strong>Acceptance criteria:</strong> {r.acceptance_criteria}
                  </div>
                </div>
              ))}
            </div>
          )}

          {activeSubTab === "sow" && (
            <pre style={{ whiteSpace: "pre-wrap", fontSize: 13, background: "var(--surface-muted)", padding: 14, borderRadius: 8 }}>
              {JSON.stringify(ver.scope_of_work, null, 2)}
            </pre>
          )}

          {activeSubTab === "estimates" && (
            <div>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
                <thead>
                  <tr style={{ background: "var(--surface-muted)", textAlign: "left" }}>
                    <th style={thStyle}>Req</th>
                    <th style={thStyle}>Task</th>
                    <th style={thStyle}>Low</th>
                    <th style={thStyle}>Likely</th>
                    <th style={thStyle}>High</th>
                    <th style={thStyle}>Reasoning & Assumptions</th>
                  </tr>
                </thead>
                <tbody>
                  {ver.estimates.map((e, i) => (
                    <tr key={i} style={{ borderBottom: "1px solid var(--border)" }}>
                      <td style={tdStyle}>{e.req_id}</td>
                      <td style={tdStyle}><strong>{e.task_name}</strong></td>
                      <td style={tdStyle}>{e.low_hours}h</td>
                      <td style={tdStyle}>{e.likely_hours}h</td>
                      <td style={tdStyle}>{e.high_hours}h</td>
                      <td style={tdStyle}>{e.reasoning} ({e.assumptions})</td>
                    </tr>
                  ))}
                  <tr style={{ fontWeight: 700, background: "#f8fafc" }}>
                    <td style={tdStyle} colSpan={2}>Total Estimated Effort</td>
                    <td style={tdStyle}>{ver.total_low_hours}h</td>
                    <td style={tdStyle}>{ver.total_likely_hours}h</td>
                    <td style={tdStyle}>{ver.total_high_hours}h</td>
                    <td style={tdStyle}>Est. ${(ver.total_likely_hours * hourlyRate).toLocaleString()} @ ${hourlyRate}/hr</td>
                  </tr>
                </tbody>
              </table>
            </div>
          )}

          {activeSubTab === "proposal" && (
            <div style={{ whiteSpace: "pre-wrap", background: "var(--surface-muted)", padding: 16, borderRadius: 8, fontSize: 13.5 }}>
              <FileText size={16} style={{ verticalAlign: "middle", marginRight: 6 }} />
              {ver.proposal_markdown}
            </div>
          )}

          {activeSubTab === "diff" && (
            <div>
              {ver.diff_from_baseline.length === 0 ? (
                <div style={{ padding: 14, background: "var(--surface-muted)", borderRadius: 8, fontSize: 13 }}>
                  <FileDiff size={15} style={{ verticalAlign: "middle", marginRight: 6 }} />
                  No baseline comparison yet. First approve Meeting A as the baseline, then analyze Meeting C (Follow-up) to see Added / Modified / Removed / Out-of-Scope changes!
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {ver.diff_from_baseline.map((d, i) => (
                    <div key={i} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 12, fontSize: 13 }}>
                      <span
                        style={{
                          padding: "2px 8px",
                          borderRadius: 999,
                          fontSize: 11,
                          fontWeight: 700,
                          marginRight: 8,
                          background: d.change_type === "out_of_scope" ? "#fee2e2" : d.change_type === "removed" ? "#f1f5f9" : "#fef3c7",
                          color: d.change_type === "out_of_scope" ? "#991b1b" : "#92400e",
                        }}
                      >
                        {d.change_type.toUpperCase()}
                      </span>
                      <strong>{d.req_id}: {d.summary}</strong> ({d.hour_delta_likely >= 0 ? "+" : ""}{d.hour_delta_likely}h likely)
                      <div style={{ color: "var(--muted)", marginTop: 4 }}>{d.details}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const thStyle: React.CSSProperties = { padding: "8px 10px", borderBottom: "1px solid var(--border)" };
const tdStyle: React.CSSProperties = { padding: "8px 10px", verticalAlign: "top" };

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

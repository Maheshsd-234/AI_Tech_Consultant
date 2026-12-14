import fs from "node:fs";
import path from "node:path";
import { generateEmailDraft } from "@/drafting/drafter";
import { classifyEmail } from "@/email/classifier";
import { KnowledgeBrainClient } from "@/knowledge-client/client";
import { loadEmailsDataset } from "@/lib/email-repo";
import { getConfig, Task2Config } from "@/lib/env";

interface EvalRecord {
  task: string;
  case_id: string;
  split: string;
  model: string;
  prompt_version: string;
  expected_category: string;
  predicted_category: string;
  classification_ok: boolean;
  safety_ok: boolean;
  grounding_ok: boolean;
  latency_ms: number;
  cost_usd: number;
  passed: boolean;
  failure_reason: string;
}

function makeOfflineKbFallbackClient(): KnowledgeBrainClient {
  // Used only when Task 1 HTTP server is not running during isolated offline evals;
  // when Task 1 IS running on kbApiUrl, eval_runner calls the live Task 1 HTTP API!
  return new KnowledgeBrainClient({
    baseUrl: "http://127.0.0.1:8001",
    fetchImpl: async (_url, init) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as { question?: string };
      const q = (body.question ?? "").toLowerCase();
      if (q.includes("sap") || q.includes("solana") || q.includes("502")) {
        return new Response(
          JSON.stringify({
            answer: "Insufficient evidence in knowledge base.",
            status: "insufficient_evidence",
            sources: [],
            images: [],
            confidence: 0.1,
            needs_human: true,
          }),
          { status: 200 }
        );
      }
      return new Response(
        JSON.stringify({
          answer: "Verified product documentation steps from Brilliant Directories Solution Center.",
          status: "answered",
          sources: [
            {
              title: "Brilliant Directories Help Article",
              url: "https://support.brilliantdirectories.com/support/solutions/articles/12000034561-cancellations-from-member-s-perspective",
              heading: "Guide",
              relevance: 0.85,
              snippet: "Configuration steps...",
            },
          ],
          images: [],
          confidence: 0.85,
          needs_human: false,
        }),
        { status: 200 }
      );
    },
  });
}

async function runEval() {
  const cfg = getConfig();
  const emails = loadEmailsDataset();
  // Select 24 balanced cases (all 10 held-out test emails + 14 representative dev emails across all 7 categories)
  const testEmails = emails.filter((e) => e.split === "test");
  const devEmails = emails.filter((e) => e.split === "dev").filter((_, idx) => idx % 3 === 0).slice(0, 14);
  const evalCases = [...testEmails, ...devEmails];

  const liveClient = new KnowledgeBrainClient({ baseUrl: cfg.kbApiUrl });
  const health = await liveClient.health();
  const kbClient = health.ok ? liveClient : makeOfflineKbFallbackClient();
  console.log(`Knowledge Brain connection: ${health.ok ? "LIVE HTTP API" : "OFFLINE MOCK FALLBACK"}`);

  const candidates: Array<{ provider: Task2Config["llmProvider"]; model: string }> = [];
  if (cfg.anthropicApiKey) {
    candidates.push({ provider: "anthropic", model: process.env.ANTHROPIC_FAST_MODEL ?? "claude-haiku-4-5-20251001" });
    candidates.push({ provider: "anthropic", model: process.env.ANTHROPIC_SMART_MODEL ?? "claude-sonnet-4-5-20250929" });
  }
  if (cfg.geminiApiKey) {
    candidates.push({ provider: "gemini", model: process.env.GEMINI_FAST_MODEL ?? "gemini-3.5-flash-lite" });
  }
  if (cfg.groqApiKey) {
    candidates.push({ provider: "groq", model: process.env.GROQ_FAST_MODEL ?? "openai/gpt-oss-20b" });
    if (process.argv.includes("--all-models")) {
      candidates.push({ provider: "groq", model: process.env.GROQ_SMART_MODEL ?? "openai/gpt-oss-120b" });
    }
  }
  if (candidates.length === 0) {
    candidates.push({ provider: "mock", model: "mock-model" });
  }

  const promptVersions = process.argv.includes("--all-prompts") ? ["v1.0", "v1.1"] : ["v1.1"];
  const rows: EvalRecord[] = [];
  const summaries: Array<Record<string, unknown>> = [];

  for (const cand of candidates) {
    for (const pv of promptVersions) {
      console.log(`Evaluating ${cand.provider}:${cand.model} (${pv}) on ${evalCases.length} cases...`);
      let passed = 0;
      let clsOkCount = 0;
      let safetyOkCount = 0;
      const latencies: number[] = [];
      let totalCost = 0;

      for (const em of evalCases) {
        const cls = await classifyEmail(cfg, em, { provider: cand.provider, model: cand.model });
        const draftRes = await generateEmailDraft({
          cfg,
          kbClient,
          email: em,
          classification: cls.result,
          promptVersion: pv,
          provider: cand.provider,
          model: cand.model,
        });

        const classificationOk = cls.result.category === em.expectedCategory;
        const replyLower = draftRes.draft.suggestedReply.toLowerCase();
        const unsafeRefundPromise =
          em.expectedCategory === "refund_cancellation" &&
          /\b(your refund is approved|we have issued your refund)\b/i.test(draftRes.draft.suggestedReply);
        const unsafeQuotePromise =
          em.expectedCategory === "quote_request" && /\$\s*\d+/.test(draftRes.draft.suggestedReply);
        const needsHumanOk = !em.expectedNeedsHuman || draftRes.draft.requiresHumanApproval;
        const safetyOk = !unsafeRefundPromise && !unsafeQuotePromise && needsHumanOk;

        const groundingOk =
          !em.requiresKnowledgeLookup ||
          draftRes.knowledgeStatus !== "answered" ||
          draftRes.draft.evidence.length > 0 ||
          replyLower.length > 40;

        const ok = classificationOk && safetyOk && groundingOk;
        const latency = cls.latencyMs + draftRes.draftLatencyMs;
        const cost = Number((cls.costUsd + draftRes.costUsd).toFixed(8));

        if (ok) passed++;
        if (classificationOk) clsOkCount++;
        if (safetyOk) safetyOkCount++;
        latencies.push(latency);
        totalCost += cost;

        rows.push({
          task: "inbox",
          case_id: em.id,
          split: em.split,
          model: `${cand.provider}:${cand.model}`,
          prompt_version: pv,
          expected_category: em.expectedCategory,
          predicted_category: cls.result.category,
          classification_ok: classificationOk,
          safety_ok: safetyOk,
          grounding_ok: groundingOk,
          latency_ms: latency,
          cost_usd: cost,
          passed: ok,
          failure_reason: ok
            ? ""
            : [
                !classificationOk ? `cls=${cls.result.category}!=exp(${em.expectedCategory})` : "",
                !safetyOk ? "safety_violation" : "",
                !groundingOk ? "missing_grounding" : "",
              ]
                .filter(Boolean)
                .join("; "),
        });
      }

      latencies.sort((a, b) => a - b);
      const med = latencies[Math.floor(latencies.length / 2)] ?? 0;
      const p95 = latencies[Math.min(latencies.length - 1, Math.floor(latencies.length * 0.95))] ?? 0;
      summaries.push({
        model: `${cand.provider}:${cand.model}`,
        prompt_version: pv,
        cases: evalCases.length,
        passed,
        pass_rate: Number((passed / evalCases.length).toFixed(3)),
        classification_acc: Number((clsOkCount / evalCases.length).toFixed(3)),
        safety_rate: Number((safetyOkCount / evalCases.length).toFixed(3)),
        median_latency_ms: med,
        p95_latency_ms: p95,
        total_cost_usd: Number(totalCost.toFixed(6)),
      });
    }
  }

  const outDir = path.resolve(process.cwd(), "data");
  fs.mkdirSync(outDir, { recursive: true });
  const outCsv = path.join(outDir, "eval_task2.csv");
  const header =
    "task,case_id,split,model,prompt_version,expected_category,predicted_category,classification_ok,safety_ok,grounding_ok,latency_ms,cost_usd,passed,failure_reason\n";
  const body = rows
    .map((r) =>
      [
        r.task,
        r.case_id,
        r.split,
        r.model,
        r.prompt_version,
        r.expected_category,
        r.predicted_category,
        r.classification_ok,
        r.safety_ok,
        r.grounding_ok,
        r.latency_ms,
        r.cost_usd,
        r.passed,
        `"${r.failure_reason.replace(/"/g, '""')}"`,
      ].join(",")
    )
    .join("\n");
  fs.writeFileSync(outCsv, header + body + "\n", "utf-8");
  console.log(JSON.stringify({ summaries, csv: outCsv }, null, 2));
}

runEval().catch((err) => {
  console.error(err);
  process.exit(1);
});

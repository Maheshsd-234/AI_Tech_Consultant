import { Task2Config } from "./env";

export interface LLMCallResult {
  text: string;
  provider: string;
  model: string;
  inputTokens: number;
  outputTokens: number;
  latencyMs: number;
  costUsd: number;
}

const PRICING_USD_PER_1M: Record<string, [number, number]> = {
  "claude-haiku-4-5-20251001": [1.0, 5.0],
  "claude-sonnet-4-5-20250929": [3.0, 15.0],
  "gemini-3.5-flash-lite": [0.1, 0.4],
  "gemini-3.5-flash": [0.3, 1.2],
  "gemini-2.5-flash": [0.15, 0.6],
  "gemini-2.5-pro": [1.25, 10.0],
  "openai/gpt-oss-20b": [0.075, 0.3],
  "openai/gpt-oss-120b": [0.15, 0.6],
  "llama-3.1-8b-instant": [0.05, 0.08],
  "llama-3.3-70b-versatile": [0.59, 0.79],
  "mock-model": [0.0, 0.0],
};

export function estimateCostUsd(model: string, inputTokens: number, outputTokens: number): number {
  const [inPrice, outPrice] = PRICING_USD_PER_1M[model] ?? [0.5, 1.5];
  return Number(((inputTokens * inPrice + outputTokens * outPrice) / 1_000_000).toFixed(8));
}

export function extractJsonObject(raw: string): Record<string, unknown> {
  let cleaned = raw.trim();
  const fence = cleaned.match(/```(?:json)?\s*([\s\S]*?)```/);
  if (fence) cleaned = fence[1].trim();
  try {
    const parsed = JSON.parse(cleaned);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    // Fall through to brace scan
  }
  const start = cleaned.indexOf("{");
  const end = cleaned.lastIndexOf("}");
  if (start !== -1 && end > start) {
    const parsed = JSON.parse(cleaned.slice(start, end + 1));
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  }
  throw new Error(`Invalid JSON object from LLM: ${raw.slice(0, 180)}`);
}

async function fetchWithRetries(url: string, init: RequestInit, retries = 2): Promise<Response> {
  let lastErr: unknown;
  for (let attempt = 0; attempt <= retries; attempt++) {
    try {
      const resp = await fetch(url, { ...init, signal: AbortSignal.timeout(40_000) });
      if (resp.ok || ![408, 425, 429, 500, 502, 503, 504].includes(resp.status)) {
        return resp;
      }
      lastErr = new Error(`HTTP ${resp.status}`);
    } catch (err) {
      lastErr = err;
    }
    if (attempt < retries) {
      await new Promise((r) => setTimeout(r, 800 * 2 ** attempt));
    }
  }
  throw lastErr instanceof Error ? lastErr : new Error(String(lastErr));
}

export async function callLLM(
  cfg: Task2Config,
  opts: {
    system: string;
    user: string;
    provider?: Task2Config["llmProvider"];
    model?: string;
    tier?: "fast" | "smart";
    maxTokens?: number;
    temperature?: number;
    jsonMode?: boolean;
  }
): Promise<LLMCallResult> {
  const provider = opts.provider ?? cfg.llmProvider;
  const model =
    opts.model ??
    (provider === cfg.llmProvider
      ? opts.tier === "smart"
        ? cfg.smartModel
        : cfg.fastModel
      : provider === "anthropic"
      ? "claude-haiku-4-5-20251001"
      : provider === "gemini"
      ? "gemini-2.5-flash"
      : provider === "groq"
      ? "llama-3.1-8b-instant"
      : "mock-model");

  const t0 = performance.now();
  if (provider === "mock") {
    throw new Error("MOCK_PROVIDER_CALLED_DIRECTLY");
  }

  let text = "";
  let inputTokens = 0;
  let outputTokens = 0;

  if (provider === "anthropic") {
    if (!cfg.anthropicApiKey) throw new Error("ANTHROPIC_API_KEY is missing");
    const resp = await fetchWithRetries("https://api.anthropic.com/v1/messages", {
      method: "POST",
      headers: {
        "x-api-key": cfg.anthropicApiKey,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
      },
      body: JSON.stringify({
        model,
        system: opts.system,
        max_tokens: opts.maxTokens ?? 1024,
        temperature: opts.temperature ?? 0.1,
        messages: [{ role: "user", content: opts.user }],
      }),
    });
    if (!resp.ok) throw new Error(`Anthropic HTTP ${resp.status}: ${await resp.text()}`);
    const data = (await resp.json()) as {
      content?: Array<{ type: string; text?: string }>;
      usage?: { input_tokens?: number; output_tokens?: number };
    };
    text = (data.content ?? [])
      .filter((b) => b.type === "text")
      .map((b) => b.text ?? "")
      .join("\n")
      .trim();
    inputTokens = data.usage?.input_tokens ?? 0;
    outputTokens = data.usage?.output_tokens ?? 0;
  } else if (provider === "gemini") {
    if (!cfg.geminiApiKey) throw new Error("GEMINI_API_KEY is missing");
    const url = `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${cfg.geminiApiKey}`;
    const generationConfig: Record<string, unknown> = {
      maxOutputTokens: opts.maxTokens ?? 1024,
      temperature: opts.temperature ?? 0.1,
    };
    if (opts.jsonMode) generationConfig.responseMimeType = "application/json";
    const resp = await fetchWithRetries(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        system_instruction: { parts: [{ text: opts.system }] },
        contents: [{ role: "user", parts: [{ text: opts.user }] }],
        generationConfig,
      }),
    });
    if (!resp.ok) throw new Error(`Gemini HTTP ${resp.status}: ${await resp.text()}`);
    const data = (await resp.json()) as {
      candidates?: Array<{ content?: { parts?: Array<{ text?: string }> } }>;
      usageMetadata?: { promptTokenCount?: number; candidatesTokenCount?: number };
    };
    const parts = data.candidates?.[0]?.content?.parts ?? [];
    text = parts.map((p) => p.text ?? "").join("\n").trim();
    inputTokens = data.usageMetadata?.promptTokenCount ?? 0;
    outputTokens = data.usageMetadata?.candidatesTokenCount ?? 0;
  } else if (provider === "groq") {
    if (!cfg.groqApiKey) throw new Error("GROQ_API_KEY is missing");
    const body: Record<string, unknown> = {
      model,
      max_tokens: opts.maxTokens ?? 1024,
      temperature: opts.temperature ?? 0.1,
      messages: [
        { role: "system", content: opts.system },
        { role: "user", content: opts.user },
      ],
    };
    if (opts.jsonMode) body.response_format = { type: "json_object" };
    const resp = await fetchWithRetries("https://api.groq.com/openai/v1/chat/completions", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${cfg.groqApiKey}`,
        "content-type": "application/json",
      },
      body: JSON.stringify(body),
    });
    if (!resp.ok) throw new Error(`Groq HTTP ${resp.status}: ${await resp.text()}`);
    const data = (await resp.json()) as {
      choices?: Array<{ message?: { content?: string } }>;
      usage?: { prompt_tokens?: number; completion_tokens?: number };
    };
    text = (data.choices?.[0]?.message?.content ?? "").trim();
    inputTokens = data.usage?.prompt_tokens ?? 0;
    outputTokens = data.usage?.completion_tokens ?? 0;
  }

  const latencyMs = Math.round(performance.now() - t0);
  return {
    text,
    provider,
    model,
    inputTokens,
    outputTokens,
    latencyMs,
    costUsd: estimateCostUsd(model, inputTokens, outputTokens),
  };
}

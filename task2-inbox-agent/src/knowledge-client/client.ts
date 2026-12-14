import {
  KnowledgeQueryResponse,
  KnowledgeQueryResponseSchema,
} from "@/types";

export type KnowledgeLookupOutcome =
  | { ok: true; data: KnowledgeQueryResponse }
  | { ok: false; reason: string; statusCode?: number };

export interface KnowledgeClientOptions {
  baseUrl: string;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
}

/**
 * Typed HTTP client for Task 1 (Knowledge Brain API).
 * Task 2 MUST call Task 1 over HTTP — never duplicate retrieval or RAG code locally.
 */
export class KnowledgeBrainClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;
  private readonly apiKey: string;

  constructor(opts: KnowledgeClientOptions & { apiKey?: string }) {
    this.baseUrl = opts.baseUrl.replace(/\/$/, "");
    this.timeoutMs = opts.timeoutMs ?? 15_000;
    this.fetchImpl = opts.fetchImpl ?? fetch;
    this.apiKey = (opts.apiKey ?? process.env.INTERNAL_API_KEY ?? "").trim();
  }

  private authHeaders(): Record<string, string> {
    return this.apiKey ? { "X-API-Key": this.apiKey } : {};
  }

  async health(): Promise<{ ok: boolean; status: string; detail?: string }> {
    try {
      const resp = await this.fetchImpl(`${this.baseUrl}/health`, {
        signal: AbortSignal.timeout(3_000),
      });
      if (!resp.ok) {
        return { ok: false, status: "degraded", detail: `HTTP ${resp.status}` };
      }
      const data = (await resp.json()) as { status?: string };
      return { ok: true, status: data.status ?? "ok" };
    } catch (err) {
      return {
        ok: false,
        status: "unavailable",
        detail: err instanceof Error ? err.message : "Network error",
      };
    }
  }

  async query(
    question: string,
    opts?: {
      topK?: number;
      mode?: "hybrid" | "semantic" | "keyword";
      autoEscalate?: boolean;
      requestId?: string;
    }
  ): Promise<KnowledgeLookupOutcome> {
    try {
      const resp = await this.fetchImpl(`${this.baseUrl}/query`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...this.authHeaders(),
          ...(opts?.requestId ? { "X-Request-ID": opts.requestId } : {}),
        },
        body: JSON.stringify({
          question,
          top_k: opts?.topK ?? 5,
          mode: opts?.mode ?? "hybrid",
          auto_escalate: opts?.autoEscalate ?? false,
          requester: "task2-inbox-agent",
        }),
        signal: AbortSignal.timeout(this.timeoutMs),
      });
      if (!resp.ok) {
        return {
          ok: false,
          statusCode: resp.status,
          reason: `Knowledge service returned HTTP ${resp.status}`,
        };
      }
      const raw = await resp.json();
      const parsed = KnowledgeQueryResponseSchema.safeParse(raw);
      if (!parsed.success) {
        return {
          ok: false,
          reason: `Malformed response from Knowledge Brain: ${parsed.error.message}`,
        };
      }
      return { ok: true, data: parsed.data };
    } catch (err) {
      return {
        ok: false,
        reason: err instanceof Error ? err.message : "Knowledge Brain unreachable",
      };
    }
  }

  async createEscalation(params: {
    question: string;
    reason: string;
    evidence?: Array<Record<string, unknown>>;
  }): Promise<{ ok: boolean; escalationId?: string; error?: string }> {
    try {
      const resp = await this.fetchImpl(`${this.baseUrl}/escalations`, {
        method: "POST",
        headers: { "content-type": "application/json", ...this.authHeaders() },
        body: JSON.stringify({
          question: params.question,
          reason: params.reason,
          evidence: params.evidence ?? [],
          requester: "task2-inbox-agent",
        }),
        signal: AbortSignal.timeout(this.timeoutMs),
      });
      if (!resp.ok) {
        return { ok: false, error: `HTTP ${resp.status}` };
      }
      const data = (await resp.json()) as { escalation_id?: string };
      return { ok: true, escalationId: data.escalation_id };
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : "Network error" };
    }
  }
}

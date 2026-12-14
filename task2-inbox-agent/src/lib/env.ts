import fs from "node:fs";
import path from "node:path";

let loaded = false;

export function loadDotenv(startDir: string = process.cwd()): void {
  if (loaded) return;
  loaded = true;
  let cur = path.resolve(startDir);
  for (let i = 0; i < 5; i++) {
    const candidate = path.join(cur, ".env");
    if (fs.existsSync(candidate)) {
      const lines = fs.readFileSync(candidate, "utf-8").split(/\r?\n/);
      for (const raw of lines) {
        const line = raw.trim();
        if (!line || line.startsWith("#") || !line.includes("=")) continue;
        const eq = line.indexOf("=");
        const key = line.slice(0, eq).trim();
        let val = line.slice(eq + 1).trim();
        if (
          val.length >= 2 &&
          ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'")))
        ) {
          val = val.slice(1, -1);
        }
        if (key && process.env[key] === undefined) {
          process.env[key] = val;
        }
      }
      return;
    }
    const parent = path.dirname(cur);
    if (parent === cur) break;
    cur = parent;
  }
}

export interface Task2Config {
  kbApiUrl: string;
  scopeApiUrl: string;
  dbPath: string;
  llmProvider: "anthropic" | "gemini" | "groq" | "mock";
  anthropicApiKey: string;
  geminiApiKey: string;
  groqApiKey: string;
  fastModel: string;
  smartModel: string;
}

export function getConfig(): Task2Config {
  loadDotenv();
  const anthropicApiKey = (process.env.ANTHROPIC_API_KEY ?? "").trim();
  const geminiApiKey = (process.env.GEMINI_API_KEY ?? "").trim();
  const groqApiKey = (process.env.GROQ_API_KEY ?? "").trim();
  const rawProvider = (process.env.LLM_PROVIDER ?? "auto").trim().toLowerCase();

  let llmProvider: Task2Config["llmProvider"] = "mock";
  if (rawProvider === "anthropic" || rawProvider === "gemini" || rawProvider === "groq" || rawProvider === "mock") {
    llmProvider = rawProvider;
  } else if (anthropicApiKey) {
    llmProvider = "anthropic";
  } else if (geminiApiKey) {
    llmProvider = "gemini";
  } else if (groqApiKey) {
    llmProvider = "groq";
  }

  const defaultModels: Record<Task2Config["llmProvider"], [string, string]> = {
    anthropic: [
      process.env.ANTHROPIC_FAST_MODEL ?? "claude-haiku-4-5-20251001",
      process.env.ANTHROPIC_SMART_MODEL ?? "claude-sonnet-4-5-20250929",
    ],
    gemini: [
      process.env.GEMINI_FAST_MODEL ?? "gemini-3.5-flash-lite",
      process.env.GEMINI_SMART_MODEL ?? "gemini-3.5-flash",
    ],
    groq: [
      process.env.GROQ_FAST_MODEL ?? "openai/gpt-oss-20b",
      process.env.GROQ_SMART_MODEL ?? "openai/gpt-oss-120b",
    ],
    mock: ["mock-model", "mock-model"],
  };

  const [fastModel, smartModel] = defaultModels[llmProvider];
  return {
    kbApiUrl: (process.env.KB_API_URL ?? process.env.NEXT_PUBLIC_KB_API_URL ?? "http://127.0.0.1:8001").replace(/\/$/, ""),
    scopeApiUrl: (process.env.SCOPE_API_URL ?? process.env.NEXT_PUBLIC_SCOPE_API_URL ?? "http://127.0.0.1:8002").replace(/\/$/, ""),
    dbPath: process.env.INBOX_DB_PATH ?? "data/inbox_agent.sqlite3",
    llmProvider,
    anthropicApiKey,
    geminiApiKey,
    groqApiKey,
    fastModel,
    smartModel,
  };
}

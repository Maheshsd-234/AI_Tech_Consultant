"""Runtime configuration for Task 3 — Meeting to Scope."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(start_dir: str | Path | None = None) -> Path | None:
    cur = Path(start_dir or Path.cwd()).resolve()
    for directory in (cur, *cur.parents):
        candidate = directory / ".env"
        if candidate.is_file():
            for raw_line in candidate.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key, value = key.strip(), value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key:
                    os.environ.setdefault(key, value)
            return candidate
    return None


@dataclass(frozen=True)
class ScopeSettings:
    kb_api_url: str = "http://127.0.0.1:8001"
    db_path: str = "data/meeting_scope.sqlite3"
    api_port: int = 8002
    hourly_rate: float = 75.0
    currency: str = "USD"
    tax_rate: float = 0.0
    llm_provider: str = "auto"
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    anthropic_fast_model: str = "claude-haiku-4-5-20251001"
    anthropic_smart_model: str = "claude-sonnet-4-5-20250929"
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    gemini_smart_model: str = "gemini-3.5-flash"
    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_smart_model: str = "openai/gpt-oss-120b"

    def resolve_provider(self) -> str:
        if self.llm_provider != "auto":
            return self.llm_provider
        if self.anthropic_api_key:
            return "anthropic"
        if self.gemini_api_key:
            return "gemini"
        if self.groq_api_key:
            return "groq"
        return "mock"

    def default_model(self, provider: str, tier: str = "smart") -> str:
        if provider == "anthropic":
            return self.anthropic_smart_model if tier == "smart" else self.anthropic_fast_model
        if provider == "gemini":
            return self.gemini_smart_model if tier == "smart" else self.gemini_fast_model
        if provider == "groq":
            return self.groq_smart_model if tier == "smart" else self.groq_fast_model
        return "mock-model"

    @classmethod
    def from_env(cls) -> "ScopeSettings":
        load_dotenv()
        return cls(
            kb_api_url=os.getenv("KB_API_URL", cls.kb_api_url).rstrip("/"),
            db_path=os.getenv("SCOPE_DB_PATH", cls.db_path),
            api_port=int(os.getenv("SCOPE_API_PORT", "8002")),
            hourly_rate=float(os.getenv("SCOPE_HOURLY_RATE", "75.0")),
            currency=os.getenv("SCOPE_CURRENCY", "USD"),
            tax_rate=float(os.getenv("SCOPE_TAX_RATE", "0.0")),
            llm_provider=os.getenv("LLM_PROVIDER", "auto").strip().lower(),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            anthropic_fast_model=os.getenv("ANTHROPIC_FAST_MODEL", cls.anthropic_fast_model),
            anthropic_smart_model=os.getenv("ANTHROPIC_SMART_MODEL", cls.anthropic_smart_model),
            gemini_fast_model=os.getenv("GEMINI_FAST_MODEL", cls.gemini_fast_model),
            gemini_smart_model=os.getenv("GEMINI_SMART_MODEL", cls.gemini_smart_model),
            groq_fast_model=os.getenv("GROQ_FAST_MODEL", cls.groq_fast_model),
            groq_smart_model=os.getenv("GROQ_SMART_MODEL", cls.groq_smart_model),
        )

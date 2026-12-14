"""Runtime settings, read from environment variables so no secret or machine path is hard-coded."""
from __future__ import annotations

import os
from dataclasses import dataclass

from .env import load_dotenv


@dataclass(frozen=True)
class CrawlConfig:
    """Politeness and reliability knobs for the crawler (all configurable)."""

    user_agent: str = "BusinessLabsCapstoneBot/0.1 (student project; polite crawler)"
    max_concurrency: int = 2          # at most this many requests in flight
    min_delay_s: float = 1.0          # minimum gap between request *starts* (shared by all workers)
    max_retries: int = 4              # retries per page for transient failures
    backoff_base_s: float = 1.0       # delay = base * 2**attempt (+ jitter), capped below
    backoff_max_s: float = 60.0
    retry_after_cap_s: float = 120.0  # never sleep longer than this for a Retry-After header
    timeout_s: float = 20.0
    respect_robots: bool = True
    max_page_attempts: int = 3        # across separate crawl runs, before a page is parked as failed


@dataclass(frozen=True)
class ModelConfig:
    """LLM, Vision, and Embedding provider configuration."""

    llm_provider: str = "auto"          # auto | anthropic | gemini | groq | mock
    vision_provider: str = "auto"       # auto | anthropic | gemini | mock
    embedding_provider: str = "local_tfidf"    # auto | gemini | local_tfidf
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    anthropic_fast_model: str = "claude-haiku-4-5-20251001"
    anthropic_smart_model: str = "claude-sonnet-4-5-20250929"
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    gemini_smart_model: str = "gemini-3.5-flash"
    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_smart_model: str = "openai/gpt-oss-120b"
    gemini_embedding_model: str = "text-embedding-004"

    def resolve_llm_provider(self) -> str:
        if self.llm_provider != "auto":
            return self.llm_provider
        if self.anthropic_api_key:
            return "anthropic"
        if self.gemini_api_key:
            return "gemini"
        if self.groq_api_key:
            return "groq"
        return "mock"

    def resolve_vision_provider(self) -> str:
        if self.vision_provider != "auto":
            return self.vision_provider
        if self.anthropic_api_key:
            return "anthropic"
        if self.gemini_api_key:
            return "gemini"
        return "mock"

    def resolve_embedding_provider(self) -> str:
        if self.embedding_provider != "auto":
            return self.embedding_provider
        if self.gemini_api_key:
            return "gemini"
        return "local_tfidf"

    def default_model_for(self, provider: str, tier: str = "fast") -> str:
        if provider == "anthropic":
            return self.anthropic_smart_model if tier == "smart" else self.anthropic_fast_model
        if provider == "gemini":
            return self.gemini_smart_model if tier == "smart" else self.gemini_fast_model
        if provider == "groq":
            return self.groq_smart_model if tier == "smart" else self.groq_fast_model
        return "mock-model"


@dataclass(frozen=True)
class Settings:
    sitemap_url: str = "https://support.brilliantdirectories.com/support/sitemap.xml"
    db_path: str = "data/knowledge_brain.sqlite3"
    images_dir: str = "data/images"
    allowed_hosts: tuple[str, ...] = ("support.brilliantdirectories.com",)
    api_port: int = 8001
    daily_schedule_enabled: bool = False
    daily_interval_hours: float = 24.0
    crawl: CrawlConfig = CrawlConfig()
    models: ModelConfig = ModelConfig()

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        contact = os.getenv("KB_CONTACT", "").strip()
        ua = CrawlConfig.user_agent if not contact else f"{CrawlConfig.user_agent[:-1]}; contact: {contact})"
        crawl = CrawlConfig(
            user_agent=ua,
            max_concurrency=int(os.getenv("KB_MAX_CONCURRENCY", "2")),
            min_delay_s=float(os.getenv("KB_MIN_DELAY_S", "1.0")),
        )
        models = ModelConfig(
            llm_provider=os.getenv("LLM_PROVIDER", "auto").strip().lower(),
            vision_provider=os.getenv("VISION_PROVIDER", "auto").strip().lower(),
            embedding_provider=os.getenv("EMBEDDING_PROVIDER", "auto").strip().lower(),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            anthropic_fast_model=os.getenv("ANTHROPIC_FAST_MODEL", ModelConfig.anthropic_fast_model),
            anthropic_smart_model=os.getenv("ANTHROPIC_SMART_MODEL", ModelConfig.anthropic_smart_model),
            gemini_fast_model=os.getenv("GEMINI_FAST_MODEL", ModelConfig.gemini_fast_model),
            gemini_smart_model=os.getenv("GEMINI_SMART_MODEL", ModelConfig.gemini_smart_model),
            groq_fast_model=os.getenv("GROQ_FAST_MODEL", ModelConfig.groq_fast_model),
            groq_smart_model=os.getenv("GROQ_SMART_MODEL", ModelConfig.groq_smart_model),
            gemini_embedding_model=os.getenv("GEMINI_EMBEDDING_MODEL", ModelConfig.gemini_embedding_model),
        )
        return cls(
            sitemap_url=os.getenv("KB_SITEMAP_URL", cls.sitemap_url),
            db_path=os.getenv("KB_DB_PATH", cls.db_path),
            images_dir=os.getenv("KB_IMAGES_DIR", cls.images_dir),
            api_port=int(os.getenv("KB_API_PORT", "8001")),
            daily_schedule_enabled=os.getenv("KB_DAILY_SCHEDULE_ENABLED", "false").lower() in ("1", "true", "yes"),
            daily_interval_hours=float(os.getenv("KB_DAILY_INTERVAL_HOURS", "24")),
            crawl=crawl,
            models=models,
        )

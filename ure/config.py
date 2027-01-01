"""Settings, read once from the environment."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name, default=""):
    return os.environ.get(name, default).strip()


def _int(name, default):
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


BASE_MODES = {
    "quick": {
        "label": "Quick search",
        "note": "One pass for a concise answer with references.",
        "directions": 1, "rounds": 1, "per_query": 6, "fetch": 6, "budget": 45, "wiki_full": 0, "per_direction": 4,
    },
    "standard": {
        "label": "Standard research",
        "note": "A detailed explanation with concrete examples and citations.",
        "directions": 4, "rounds": 1, "per_query": 10, "fetch": 16, "budget": 120, "wiki_full": 1, "per_direction": 4,
    },
    "deep": {
        "label": "Deep research",
        "note": "Up to two rounds of research for a detailed analysis with citations.",
        "directions": 6, "rounds": 2, "per_query": 12, "fetch": 28, "budget": 300, "wiki_full": 2, "per_direction": 5,
    },
    "extensive": {
        "label": "Extensive investigation",
        "note": "An extended report with multiple lines of evidence, detailed examples and limitations.",
        "directions": 9, "rounds": 3, "per_query": 14, "fetch": 44, "budget": 600, "wiki_full": 3, "per_direction": 6,
    },
}


class Settings:
    def __init__(self, **overrides):
        self.data_dir = Path(_env("URE_DATA_DIR", str(ROOT / "data")))
        self.contact_email = _env("URE_CONTACT_EMAIL")
        self.operator = _env("URE_OPERATOR_NAME")
        self.governing_law = _env("URE_GOVERNING_LAW")
        self.base_url = _env("URE_BASE_URL").rstrip("/")
        self.secure_cookies = self.base_url.startswith("https://") or _env("URE_SECURE_COOKIES") == "1"
        self.trust_proxy = _env("URE_TRUST_PROXY") == "1"
        self.max_concurrent_runs = _int("URE_MAX_CONCURRENT_RUNS", 2)
        self.rate_runs = max(0, _int("URE_RATE_RUNS", 12))
        self.rate_window = max(1, _int("URE_RATE_WINDOW_SECONDS", 300))
        self.retention_days = _int("URE_RETENTION_DAYS", 90)
        self.log_retention_days = _int("URE_LOG_RETENTION_DAYS", 30)
        self.http_timeout = _int("URE_HTTP_TIMEOUT", 12)
        self.workers = _int("URE_WORKERS", 6)
        self.max_query_chars = 500
        self.pace_seconds = 0.4
        self.backoff = 1.0
        self.reddit_token = _env("URE_REDDIT_ACCESS_TOKEN")
        self.x_token = _env("URE_X_BEARER_TOKEN")
        self.tavily_key = _env("URE_TAVILY_API_KEY")
        self.brave_key = _env("URE_BRAVE_API_KEY")
        self.searxng_url = _env("URE_SEARXNG_URL").rstrip("/")
        self.openalex_key = _env("URE_OPENALEX_API_KEY")
        self.llm_base_url = _env("URE_LLM_BASE_URL").rstrip("/")
        self.llm_model = _env("URE_LLM_MODEL")
        self.llm_key = _env("URE_LLM_KEY")
        self.llm_fallback_model = _env("URE_LLM_FALLBACK_MODEL", "auto")
        self.run_timeout = None
        self.llm_timeout = max(1, _int("URE_LLM_TIMEOUT", 180))
        self.llm_label = _env("URE_LLM_LABEL") or self.llm_model
        self.legal_date = "21 December 2026"
        self.disabled_providers = {p.strip() for p in _env("URE_DISABLE_PROVIDERS").split(",") if p.strip()}
        self.modes = {k: dict(v) for k, v in BASE_MODES.items()}
        for key, cfg in self.modes.items():
            cfg["fetch"] = _int(f"URE_FETCH_{key.upper()}", cfg["fetch"])
            cfg["budget"] = _int(f"URE_BUDGET_{key.upper()}", cfg["budget"])
        for k, v in overrides.items():
            setattr(self, k, v)
        self.data_dir = Path(self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._secret = _env("URE_SECRET")

    @property
    def secret(self):
        if self._secret:
            return self._secret
        path = self.data_dir / "secret.key"
        if not path.exists():
            path.write_text(secrets.token_hex(32))
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        self._secret = path.read_text().strip()
        return self._secret

    @property
    def db_path(self):
        return self.data_dir / "ure.db"

    @property
    def user_agent(self):
        contact = self.contact_email or "no-contact-configured"
        site = self.base_url or "http://localhost"
        return f"U-R-E/0.1 ({site}; mailto:{contact})"

    @property
    def llm_enabled(self):
        return bool(self.llm_base_url and self.llm_model)

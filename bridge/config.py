"""Load local-only configuration. Secrets must never be logged or exposed via MCP tools."""
import os
from dataclasses import dataclass
from dotenv import load_dotenv
from .runtime_paths import ROOT

# Saved GUI config overrides stale inherited process values.
load_dotenv(ROOT / ".env", override=True)


def _ids(name: str) -> frozenset[str]:
    return frozenset(x.strip() for x in os.getenv(name, "").split(",") if x.strip())


@dataclass(frozen=True)
class Config:
    app_id: str
    app_secret: str
    enabled: bool
    allowed_document_ids: frozenset[str]
    allowed_space_ids: frozenset[str]
    host: str
    port: int
    auth_mode: str = "oauth_v3"


def load_config() -> Config:
    # Re-read local config before creating the Feishu service.
    load_dotenv(ROOT / ".env", override=True)
    return Config(
        app_id=os.getenv("FEISHU_APP_ID", "").strip(),
        app_secret=os.getenv("FEISHU_APP_SECRET", "").strip(),
        enabled=os.getenv("FEISHU_ENABLED", "false").lower() == "true",
        allowed_document_ids=_ids("FEISHU_ALLOWED_DOCUMENT_IDS"),
        allowed_space_ids=_ids("FEISHU_ALLOWED_SPACE_IDS"),
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=int(os.getenv("MCP_PORT", "8000")),
        auth_mode=os.getenv("FEISHU_AUTH_MODE", "oauth_v3").strip().lower(),
    )

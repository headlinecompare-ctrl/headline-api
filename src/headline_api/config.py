"""Settings, read once from environment variables (set by Terraform in AWS)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


@dataclass(frozen=True)
class Settings:
    # Database. In AWS: DB_HOST/DB_PORT/DB_NAME/DB_USER with an IAM auth token (no password).
    # Locally: DATABASE_URL (any libpq connection string) takes precedence.
    database_url: str | None = None
    db_host: str | None = None
    db_port: int = 5432
    db_name: str = "headlines"
    db_user: str = "api_reader"
    region: str = "us-east-2"
    statement_timeout_ms: int = 10_000

    # Auth: SHA-256 hex digests of the accepted API keys (comma-separated, so a key can be
    # rotated without downtime). AUTH_DISABLED=1 is for local development only.
    api_key_sha256s: frozenset[str] = field(default_factory=frozenset)
    auth_disabled: bool = False

    # Query guardrails.
    max_page_size: int = 500
    max_offset: int = 10_000
    max_list_range_days: int = 93  # headlines, texts, stories
    max_stats_range_days: int = 400  # stats (aggregates)
    max_buckets: int = 5_000
    max_query_depth: int = 10
    max_query_tokens: int = 3_000
    max_aliases: int = 20

    @classmethod
    def from_env(cls) -> Settings:
        hashes = os.environ.get("API_KEY_SHA256S", "")
        return cls(
            database_url=os.environ.get("DATABASE_URL") or None,
            db_host=os.environ.get("DB_HOST") or None,
            db_port=_int("DB_PORT", 5432),
            db_name=os.environ.get("DB_NAME", "headlines"),
            db_user=os.environ.get("DB_USER", "api_reader"),
            region=os.environ.get("AWS_REGION", "us-east-2"),
            statement_timeout_ms=_int("STATEMENT_TIMEOUT_MS", 10_000),
            api_key_sha256s=frozenset(h.strip().lower() for h in hashes.split(",") if h.strip()),
            auth_disabled=os.environ.get("AUTH_DISABLED") == "1",
            max_page_size=_int("MAX_PAGE_SIZE", 500),
            max_list_range_days=_int("MAX_LIST_RANGE_DAYS", 93),
            max_stats_range_days=_int("MAX_STATS_RANGE_DAYS", 400),
        )

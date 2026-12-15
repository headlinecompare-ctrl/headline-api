"""PostgreSQL access: one read-only connection per Lambda container, plus migrations.

The API shares the collector's database. It READS public.* (the collector's captures) and
analysis.* (the analyzer's results) as the api_reader role, and owns only the "api"
schema, which holds its migration history.

Queries are synchronous. A Lambda container serves one request at a time, so an async
driver would add an event-loop dependency (Mangum creates loops) without any gain.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from importlib import resources
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from headline_api.config import Settings

log = logging.getLogger(__name__)

RDS_CA_BUNDLE = Path(__file__).parent / "certs" / "rds-global-bundle.pem"
MIGRATION_LOCK = 0x6170_695F_0001  # arbitrary constant for pg_advisory_lock

Query = str | sql.Composable


def _ssl_args() -> dict[str, str]:
    if RDS_CA_BUNDLE.exists():  # bundled into the Lambda zip by scripts/build_lambda.sh
        return {"sslmode": "verify-full", "sslrootcert": str(RDS_CA_BUNDLE)}
    return {"sslmode": "require"}


def connect_reader(settings: Settings) -> psycopg.Connection:
    """A read-only, autocommit connection with a statement timeout."""
    options = f"-c statement_timeout={settings.statement_timeout_ms}"
    if settings.database_url:
        conn = psycopg.connect(
            settings.database_url, options=options, row_factory=dict_row, connect_timeout=10
        )
    else:
        import boto3  # provided by the Lambda runtime

        token = boto3.client("rds", region_name=settings.region).generate_db_auth_token(
            DBHostname=settings.db_host,
            Port=settings.db_port,
            DBUsername=settings.db_user,
            Region=settings.region,
        )
        conn = psycopg.connect(
            host=settings.db_host,
            port=settings.db_port,
            dbname=settings.db_name,
            user=settings.db_user,
            password=token,
            options=options,
            row_factory=dict_row,
            connect_timeout=10,
            application_name="headline-api",
            **_ssl_args(),
        )
    conn.autocommit = True
    conn.read_only = True
    return conn


class Database:
    """Lazily (re)connects; retries a read once if the connection turned out to be dead.

    Lambda keeps a container warm between requests, and PostgreSQL may have dropped the
    idle connection in the meantime. Every query here is a read, so retrying is safe.
    """

    def __init__(self, settings: Settings, connect=connect_reader) -> None:
        self._settings = settings
        self._connect = connect
        self._conn: psycopg.Connection | None = None

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed or self._conn.broken:
            self._conn = self._connect(self._settings)
        return self._conn

    def fetch_all(self, query: Query, params: Sequence[Any] | dict | None = None) -> list[dict]:
        for attempt in (1, 2):
            try:
                return self._connection().execute(query, params).fetchall()
            except psycopg.OperationalError:
                broken = self._conn is None or self._conn.closed or self._conn.broken
                if attempt == 2 or not broken:
                    raise  # a timeout or a real error, not a dropped connection
                log.warning("database connection was dropped; reconnecting")
        raise AssertionError("unreachable")

    def fetch_one(self, query: Query, params: Sequence[Any] | dict | None = None) -> dict | None:
        rows = self.fetch_all(query, params)
        return rows[0] if rows else None


# ---- Migrations (run by the migrate Lambda with the master credentials) -------------------


def migrate(conn: psycopg.Connection) -> list[str]:
    """Apply pending migrations in order, each in its own transaction. Returns those applied.

    Tracked in api.schema_migrations, separate from the collector's and analyzer's tables,
    so the three repositories never collide on version names. Expects autocommit.
    """
    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK,))
    try:
        conn.execute("CREATE SCHEMA IF NOT EXISTS api")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS api.schema_migrations ("
            " version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = {r[0] for r in conn.execute("SELECT version FROM api.schema_migrations")}
        newly_applied = []
        files = sorted(
            (
                f
                for f in resources.files("headline_api.migrations").iterdir()
                if f.name.endswith(".sql")
            ),
            key=lambda f: f.name,
        )
        for f in files:
            version = f.name.removesuffix(".sql")
            if version in applied:
                continue
            log.info("applying migration %s", version)
            with conn.transaction():
                conn.execute(f.read_text())
                conn.execute("INSERT INTO api.schema_migrations (version) VALUES (%s)", (version,))
            newly_applied.append(version)
        return newly_applied
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK,))


def connect_admin(host: str, port: int, dbname: str, user: str, password: str):
    """Connection for migrations, with the master credentials."""
    return psycopg.connect(
        host=host,
        port=port,
        dbname=dbname,
        user=user,
        password=password,
        connect_timeout=10,
        application_name="headline-api-migrate",
        **_ssl_args(),
    )

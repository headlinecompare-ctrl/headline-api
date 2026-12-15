from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
TEST_KEY = "test-api-key"
READER_PASSWORD = "api-reader-test"  # local test databases only


@pytest.fixture(scope="session")
def admin_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set")
    return url


@pytest.fixture(scope="session")
def seeded_db(admin_url: str) -> str:
    """A database with the collector's and analyzer's real schema, this repo's migrations,
    and the seed data in seed.sql. Returns a connection string for the api_reader role."""
    import psycopg
    from psycopg.conninfo import make_conninfo

    from headline_api import db

    with psycopg.connect(admin_url, autocommit=True) as conn:
        for schema in ("api", "analysis", "public"):
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute((FIXTURES / "upstream_schema.sql").read_text())
        assert db.migrate(conn) == ["001_api_reader"]
        assert db.migrate(conn) == []  # idempotent
        conn.execute((FIXTURES / "seed.sql").read_text())
        # Locally the reader logs in with a password; in AWS it uses IAM tokens (rds_iam).
        conn.execute(f"ALTER ROLE api_reader PASSWORD '{READER_PASSWORD}'")
    return make_conninfo(admin_url, user="api_reader", password=READER_PASSWORD)


@pytest.fixture(scope="session")
def client(seeded_db: str):
    """The real app, connected as api_reader, requiring the test API key."""
    from fastapi.testclient import TestClient

    from headline_api.app import create_app
    from headline_api.config import Settings

    settings = Settings(
        database_url=seeded_db,
        api_key_sha256s=frozenset({hashlib.sha256(TEST_KEY.encode()).hexdigest()}),
    )
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def gql(client):
    """Run a GraphQL query; return `data`, failing the test on any error."""

    def run(query: str, variables: dict | None = None, *, expect_errors: bool = False):
        resp = client.post(
            "/graphql",
            json={"query": query, "variables": variables or {}},
            headers={"x-api-key": TEST_KEY},
        )
        body = resp.json()
        if expect_errors:
            assert body.get("errors"), body
            return body
        assert resp.status_code == 200, body
        assert not body.get("errors"), body["errors"]
        return body["data"]

    return run

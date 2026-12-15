"""Pure-Python pieces: no database needed."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import UTC, date, datetime, timedelta

import pytest

from headline_api import queries
from headline_api.app import key_is_valid
from headline_api.queries import Filter, QueryError, resolve_window
from headline_api.schema.types import decode_cursor, encode_cursor

NOW = datetime(2026, 12, 15, 17, 0, tzinfo=UTC)


def window(**kw):
    return resolve_window(Filter(**kw), default_days=7, max_days=93, now=NOW)


def test_default_window_is_last_n_days():
    f = window()
    assert f.since == NOW - timedelta(days=7) and f.until == NOW


def test_single_date_bound_is_completed():
    assert window(from_date=date(2026, 12, 1)).to_date == date(2026, 12, 15)
    assert window(to_date=date(2026, 12, 10)).from_date == date(2026, 12, 4)


def test_window_too_long_or_backwards():
    with pytest.raises(QueryError, match="93 days"):
        window(from_date=date(2026, 1, 1), to_date=date(2026, 12, 1))
    with pytest.raises(QueryError):
        window(since=NOW, until=NOW - timedelta(hours=1))


def test_cursor_round_trip_and_rejects_garbage():
    assert decode_cursor(encode_cursor(40)) == 40
    assert decode_cursor(None) == 0
    for bad in ("nonsense", encode_cursor(-1), "b2Zmc2V0Onh5eg=="):
        with pytest.raises(QueryError):
            decode_cursor(bad)


def test_key_check():
    digest = hashlib.sha256(b"k1").hexdigest()
    assert key_is_valid("k1", frozenset({digest}))
    assert not key_is_valid("k2", frozenset({digest}))
    assert not key_is_valid(None, frozenset({digest}))
    assert not key_is_valid("k1", frozenset())  # no keys configured: fail closed


def test_stats_query_is_parameterised():
    req = queries.StatsRequest(
        filter=window(sources=("bbc'; DROP TABLE headlines; --",)),
        group_by=[queries.Dimension.SOURCE],
        metrics=[queries.Metric.SENTIMENT],
    )
    query, params = queries.stats_query(req)
    assert "DROP TABLE" not in query.as_string(None)
    assert any("DROP TABLE" in str(v) for v in params.values())


def test_migrate_handler_passes_credentials_to_runner(monkeypatch):
    from headline_api.handlers import migrate_handler

    calls = {}

    class Secrets:
        def get_secret_value(self, SecretId):
            calls["secret"] = SecretId
            return {"SecretString": json.dumps({"username": "admin", "password": "pw"})}

    class Lam:
        def invoke(self, **kw):
            calls["invoke"] = kw
            return {"Payload": io.BytesIO(b'{"applied": ["001_api_reader"]}')}

    clients = {"secretsmanager": Secrets(), "lambda": Lam()}
    monkeypatch.setattr(migrate_handler.boto3, "client", lambda name, **_: clients[name])
    monkeypatch.setenv("MASTER_SECRET_ARN", "arn:secret")
    monkeypatch.setenv("RUNNER_FUNCTION", "headline-api-migrate-runner")

    assert migrate_handler.handler({}, None) == {"applied": ["001_api_reader"]}
    assert calls["invoke"]["FunctionName"] == "headline-api-migrate-runner"
    assert json.loads(calls["invoke"]["Payload"]) == {"username": "admin", "password": "pw"}


def test_migrate_handler_raises_on_runner_error(monkeypatch):
    from headline_api.handlers import migrate_handler

    class Secrets:
        def get_secret_value(self, SecretId):
            return {"SecretString": json.dumps({"username": "admin", "password": "pw"})}

    class Lam:
        def invoke(self, **kw):
            return {"FunctionError": "Unhandled", "Payload": io.BytesIO(b'{"errorMessage": "x"}')}

    clients = {"secretsmanager": Secrets(), "lambda": Lam()}
    monkeypatch.setattr(migrate_handler.boto3, "client", lambda name, **_: clients[name])
    monkeypatch.setenv("MASTER_SECRET_ARN", "arn:secret")
    monkeypatch.setenv("RUNNER_FUNCTION", "r")
    with pytest.raises(migrate_handler.MigrationError):
        migrate_handler.handler({}, None)

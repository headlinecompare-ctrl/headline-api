"""The FastAPI application: /graphql (the API), /health (no auth, no database).

Run locally:  DATABASE_URL=postgresql://... AUTH_DISABLED=1 uv run uvicorn headline_api.app:app
In AWS it runs in Lambda behind API Gateway (see lambda_handler.py).
"""

from __future__ import annotations

import hashlib
import hmac
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from strawberry.fastapi import GraphQLRouter

from headline_api.config import Settings
from headline_api.db import Database
from headline_api.schema import build_schema
from headline_api.schema.loaders import Loaders

log = logging.getLogger(__name__)

API_KEY_HEADER = "x-api-key"


def key_is_valid(presented: str | None, accepted_sha256s: frozenset[str]) -> bool:
    """Compare the presented key's SHA-256 with each accepted digest in constant time.

    Only digests are configured (Lambda environment variables), never the key itself.
    """
    if not presented or not accepted_sha256s:
        return False  # fail closed: no keys configured means nobody gets in
    digest = hashlib.sha256(presented.encode()).hexdigest()
    return any(hmac.compare_digest(digest, accepted) for accepted in accepted_sha256s)


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = database or Database(settings)  # created once per container, connects lazily

    async def context_getter() -> dict:
        return {"settings": settings, "db": db, "loaders": Loaders(db)}

    graphql = GraphQLRouter(
        build_schema(settings),
        context_getter=context_getter,
        graphql_ide="graphiql",  # the in-browser explorer at GET /graphql
    )

    app = FastAPI(
        title="headline-api",
        description="GraphQL API over collected newspaper headlines and their analysis.",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def require_api_key(request: Request, call_next):
        # Open: the health check, and the GraphiQL page itself (static HTML; the queries it
        # sends still need the key, entered in its "Headers" panel).
        is_ide_page = (
            request.method == "GET"
            and request.url.path == "/graphql"
            and "query" not in request.query_params
        )
        if request.url.path == "/health" or is_ide_page or settings.auth_disabled:
            return await call_next(request)
        if not key_is_valid(request.headers.get(API_KEY_HEADER), settings.api_key_sha256s):
            return JSONResponse(
                {"errors": [{"message": f"Missing or invalid {API_KEY_HEADER} header."}]},
                status_code=401,
            )
        return await call_next(request)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    app.include_router(graphql, prefix="/graphql")
    return app


app = create_app()

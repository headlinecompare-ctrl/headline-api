"""The GraphQL schema, with its guardrails against expensive queries."""

from __future__ import annotations

import strawberry
from graphql import GraphQLError
from strawberry.extensions import (
    MaskErrors,
    MaxAliasesLimiter,
    MaxTokensLimiter,
    QueryDepthLimiter,
)

from headline_api.config import Settings
from headline_api.queries import QueryError
from headline_api.schema.query import Query


def _should_mask(error: GraphQLError) -> bool:
    """Show the client its own mistakes; hide anything else (e.g. database details)."""
    original = error.original_error
    if original is None:
        return False  # GraphQL syntax/validation errors: about the request itself
    return not isinstance(original, QueryError)


def build_schema(settings: Settings) -> strawberry.Schema:
    return strawberry.Schema(
        query=Query,
        extensions=[
            lambda: QueryDepthLimiter(max_depth=settings.max_query_depth),
            lambda: MaxTokensLimiter(max_token_count=settings.max_query_tokens),
            lambda: MaxAliasesLimiter(max_alias_count=settings.max_aliases),
            lambda: MaskErrors(should_mask_error=_should_mask),
        ],
    )

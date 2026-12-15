"""Per-request batch loaders: one query per kind of nested data, not one per object.

Asking for `analysis { topics }` on 500 headlines runs ONE topics query for all their
texts (the "N+1 problem" avoided). Loaders live for a single request, so nothing is cached
between requests or users.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Sequence
from typing import Any

from strawberry.dataloader import DataLoader

from headline_api import queries
from headline_api.db import Database


def _grouped(db: Database, query, key: str) -> Callable:
    """A load function returning, for each requested id, the list of rows with that id."""

    async def load(ids: Sequence[Hashable]) -> list[list[dict[str, Any]]]:
        by_key: dict[Hashable, list[dict]] = defaultdict(list)
        for row in db.fetch_all(query, {"ids": list(ids)}):
            by_key[row[key]].append(row)
        return [by_key.get(i, []) for i in ids]

    return load


def _single(db: Database, query, key: str) -> Callable:
    async def load(ids: Sequence[Hashable]) -> list[dict[str, Any] | None]:
        rows = {row[key]: row for row in db.fetch_all(query, {"ids": list(ids)})}
        return [rows.get(i) for i in ids]

    return load


class Loaders:
    def __init__(self, db: Database) -> None:
        self.analysis = DataLoader(_single(db, queries.TEXT_ANALYSES, "text_id"))
        self.topics = DataLoader(_grouped(db, queries.TOPICS, "text_id"))
        self.entities = DataLoader(_grouped(db, queries.ENTITIES, "text_id"))
        self.keyphrases = DataLoader(_grouped(db, queries.KEYPHRASES, "text_id"))
        self.images = DataLoader(_grouped(db, queries.HEADLINE_IMAGES, "headline_id"))
        self.story_members = DataLoader(_grouped(db, queries.STORY_MEMBERS, "story_id"))

        async def load_scrape_headlines(ids: Sequence[int]) -> list[list[dict]]:
            by_scrape: dict[int, list[dict]] = defaultdict(list)
            for row in db.fetch_all(queries.SCRAPE_HEADLINES, {"scrape_ids": list(ids)}):
                by_scrape[row["scrape_id"]].append(row)
            return [by_scrape.get(i, []) for i in ids]

        self.scrape_headlines = DataLoader(load_scrape_headlines)

        self._db = db
        self._sources: dict[str, dict] | None = None

    def sources(self) -> dict[str, dict]:
        """All sources (a handful of rows), read once per request."""
        if self._sources is None:
            self._sources = {r["id"]: r for r in self._db.fetch_all(queries.SOURCES)}
        return self._sources

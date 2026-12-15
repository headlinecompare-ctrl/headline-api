"""The root Query type: every entry point of the API."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

import strawberry

from headline_api import queries
from headline_api.config import Settings
from headline_api.schema import types as t


@strawberry.input(
    description="Which headline appearances to include. Every condition given must hold. "
    "Times without a zone are New York time. With no time bounds at all, the window defaults "
    "to the last 7 days (30 days for `stats`)."
)
class HeadlineFilter:
    sources: list[str] | None = strawberry.field(default=None, description='e.g. ["bbc", "wsj"]')
    since: dt.datetime | None = strawberry.field(
        default=None, description="Run slot at or after this time."
    )
    until: dt.datetime | None = strawberry.field(
        default=None, description="Run slot before this time (exclusive)."
    )
    from_date: dt.date | None = strawberry.field(
        default=None, description="First New York calendar day (inclusive)."
    )
    to_date: dt.date | None = strawberry.field(
        default=None, description="Last New York calendar day (inclusive)."
    )
    min_position: int | None = None
    max_position: int | None = strawberry.field(
        default=None, description="e.g. 25 = only each capture's top 25 headlines."
    )
    text_contains: str | None = strawberry.field(
        default=None, description="Case-insensitive substring of the headline."
    )
    topics: list[str] | None = strawberry.field(
        default=None, description="Headlines tagged with any of these topics."
    )
    entities: list[str] | None = strawberry.field(
        default=None, description="Headlines naming any of these entities (case-insensitive)."
    )
    entity_labels: list[str] | None = strawberry.field(
        default=None,
        description="Restrict `entities` and ENTITY grouping to these spaCy labels "
        "(PERSON, ORG, GPE, ...).",
    )
    sentiment_labels: list[str] | None = None
    emotion_labels: list[str] | None = None
    include_manual_runs: bool = strawberry.field(
        default=False,
        description="Include captures from manually started runs (they duplicate hourly ones).",
    )

    def to_filter(self) -> queries.Filter:
        return queries.Filter(
            sources=tuple(self.sources or ()),
            since=self.since,
            until=self.until,
            from_date=self.from_date,
            to_date=self.to_date,
            min_position=self.min_position,
            max_position=self.max_position,
            text_contains=self.text_contains,
            topics=tuple(self.topics or ()),
            entities=tuple(self.entities or ()),
            entity_labels=tuple(self.entity_labels or ()),
            sentiment_labels=tuple(self.sentiment_labels or ()),
            emotion_labels=tuple(self.emotion_labels or ()),
            include_manual_runs=self.include_manual_runs,
        )


def _settings(info: strawberry.Info) -> Settings:
    return info.context["settings"]


def _db(info: strawberry.Info):
    return info.context["db"]


def _window(info: strawberry.Info, f: HeadlineFilter | None, *, stats: bool) -> queries.Filter:
    s = _settings(info)
    return queries.resolve_window(
        (f or HeadlineFilter()).to_filter(),
        default_days=30 if stats else 7,
        max_days=s.max_stats_range_days if stats else s.max_list_range_days,
        now=queries.utcnow(),
    )


def _page(info: strawberry.Info, first: int, after: str | None) -> tuple[int, int]:
    s = _settings(info)
    if not 1 <= first <= s.max_page_size:
        raise queries.QueryError(f"`first` must be between 1 and {s.max_page_size}.")
    offset = t.decode_cursor(after)
    if offset > s.max_offset:
        raise queries.QueryError(
            f"Paging is limited to the first {s.max_offset} results: narrow the filter."
        )
    return first, offset


def _page_info(rows: list, first: int, offset: int) -> tuple[list, t.PageInfo]:
    has_next = len(rows) > first
    rows = rows[:first]
    end = t.encode_cursor(offset + len(rows)) if rows else None
    return rows, t.PageInfo(has_next_page=has_next, end_cursor=end)


def _front_pages(
    info: strawberry.Info, at: dt.datetime | None, sources: list[str] | None, max_age_hours: int
) -> list[t.FrontPage]:
    query, params = queries.front_pages_query(
        at or queries.utcnow(), tuple(sources or ()), max_age_hours
    )
    return [t.FrontPage.from_row(r) for r in _db(info).fetch_all(query, params)]


@strawberry.type
class Query:
    @strawberry.field(description="Every newspaper the collector captures.")
    def sources(self, info: strawberry.Info) -> list[t.Source]:
        return [t.Source.from_row(r) for r in info.context["loaders"].sources().values()]

    @strawberry.field(description="The most recent collection run.")
    def latest_run(self, info: strawberry.Info) -> t.LatestRun | None:
        row = _db(info).fetch_one(queries.LATEST_RUN)
        if row is None:
            return None
        return t.LatestRun(run=t.Run.from_row(row), sources_captured=row["sources_captured"])

    @strawberry.field(
        description="Headline appearances, newest run first: one per headline per capture. "
        "Use `texts` for each distinct headline once."
    )
    def headlines(
        self,
        info: strawberry.Info,
        filter: HeadlineFilter | None = None,
        first: int = 100,
        after: str | None = None,
        order: t.HeadlineOrder = queries.HeadlineOrder.NEWEST,
    ) -> t.HeadlineConnection:
        f = _window(info, filter, stats=False)
        first, offset = _page(info, first, after)
        query, params = queries.headlines_query(f, order, first + 1, offset)
        rows, page_info = _page_info(_db(info).fetch_all(query, params), first, offset)
        return t.HeadlineConnection(
            nodes=[t.Headline.from_row(r) for r in rows], page_info=page_info, filter=f
        )

    @strawberry.field(
        description="Distinct headline texts in the window, each with how often, when and "
        "where it appeared."
    )
    def texts(
        self,
        info: strawberry.Info,
        filter: HeadlineFilter | None = None,
        first: int = 100,
        after: str | None = None,
        order: t.TextOrder = queries.TextOrder.LAST_SEEN,
    ) -> t.HeadlineTextConnection:
        f = _window(info, filter, stats=False)
        first, offset = _page(info, first, after)
        query, params = queries.texts_query(f, order, first + 1, offset)
        rows, page_info = _page_info(_db(info).fetch_all(query, params), first, offset)
        return t.HeadlineTextConnection(
            nodes=[t.HeadlineText.from_row(r) for r in rows], page_info=page_info
        )

    @strawberry.field(
        description="Each source's front page as of a moment: the latest capture at or before "
        "`at`, if one exists within `maxAgeHours`."
    )
    def front_pages(
        self,
        info: strawberry.Info,
        at: dt.datetime | None = None,
        sources: list[str] | None = None,
        max_age_hours: int = 3,
    ) -> list[t.FrontPage]:
        return _front_pages(info, at, sources, max_age_hours)

    @strawberry.field(description="One source's front page as of a moment (see frontPages).")
    def front_page(
        self,
        info: strawberry.Info,
        source: str,
        at: dt.datetime | None = None,
        max_age_hours: int = 3,
    ) -> t.FrontPage | None:
        pages = _front_pages(info, at, [source], max_age_hours)
        return pages[0] if pages else None

    @strawberry.field(
        description="Aggregates (averages, spreads, label shares) over the filtered headlines, "
        "grouped by any combination of dimensions."
    )
    def stats(
        self,
        info: strawberry.Info,
        filter: HeadlineFilter | None = None,
        group_by: list[t.Dimension] | None = None,
        metrics: list[t.Metric] | None = None,
        weighting: t.Weighting = queries.Weighting.APPEARANCE,
        order: t.StatsOrder = queries.StatsOrder.KEYS,
        min_count: Annotated[
            int,
            strawberry.argument(
                description="Drop buckets smaller than this (appearances, or texts when DISTINCT)."
            ),
        ] = 1,
        limit: int = 1000,
    ) -> list[t.StatsBucket]:
        s = _settings(info)
        if not 1 <= limit <= s.max_buckets:
            raise queries.QueryError(f"`limit` must be between 1 and {s.max_buckets}.")
        if min_count < 1:
            raise queries.QueryError("`minCount` must be at least 1.")
        group = list(group_by or [])
        wanted = list(metrics or [queries.Metric.SENTIMENT])
        req = queries.StatsRequest(
            filter=_window(info, filter, stats=True),
            group_by=tuple(group),
            metrics=tuple(wanted),
            weighting=weighting,
            order=order,
            min_count=min_count,
            limit=limit,
        )
        query, params = queries.stats_query(req)
        rows = _db(info).fetch_all(query, params)
        return [t.StatsBucket.from_row(r, group, wanted) for r in rows]

    @strawberry.field(
        description="Cross-outlet stories (the same event in several papers), per day, "
        "newest first."
    )
    def stories(
        self,
        info: strawberry.Info,
        from_date: dt.date | None = None,
        to_date: dt.date | None = None,
        min_sources: int = 2,
        limit: int = 50,
    ) -> list[t.Story]:
        s = _settings(info)
        f = queries.resolve_window(
            queries.Filter(from_date=from_date, to_date=to_date or from_date),
            default_days=7,
            max_days=s.max_list_range_days,
            now=queries.utcnow(),
        )
        if f.from_date is None:  # no dates given: the default window, as calendar days
            today = queries.utcnow().astimezone(queries.NEW_YORK).date()
            f = queries.Filter(from_date=today - dt.timedelta(days=6), to_date=today)
        if not 1 <= limit <= s.max_page_size:
            raise queries.QueryError(f"`limit` must be between 1 and {s.max_page_size}.")
        rows = _db(info).fetch_all(
            queries.STORIES,
            {
                "from_date": f.from_date,
                "to_date": f.to_date,
                "min_sources": min_sources,
                "limit": limit,
            },
        )
        return [t.Story.from_row(r) for r in rows]

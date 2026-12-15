"""SQL for every API query, built from plain dataclasses (no GraphQL types in here).

Every query starts from the same "appearance" rows: one row per headline per capture,
i.e. a headline that stayed on a front page for ten hours is ten rows.

    public.headlines h  -> public.scrapes s -> public.collection_runs r
    LEFT JOIN analysis.headline_texts ht (the headline's distinct text, once analysed)
    LEFT JOIN analysis.model_scores m / lexicon_scores l / style_features sf

Safety: user VALUES always travel as query parameters. Only identifiers and expressions
from the fixed tables below (DIMENSIONS, METRICS) are composed into the SQL text, and
those are chosen by GraphQL enums, never by free text.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import Enum
from zoneinfo import ZoneInfo

from psycopg import sql

NEW_YORK = ZoneInfo("America/New_York")  # collection_runs.run_date/run_hour use this zone

SENTIMENT_LABELS = ("negative", "neutral", "positive")
EMOTION_LABELS = ("anger", "disgust", "fear", "joy", "neutral", "sadness", "surprise")


class QueryError(ValueError):
    """A problem with the request itself; its message is shown to the API client."""


# ---- Filters ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Filter:
    sources: tuple[str, ...] = ()
    since: datetime | None = None  # run slot time, inclusive
    until: datetime | None = None  # run slot time, exclusive
    from_date: date | None = None  # New York calendar date, inclusive
    to_date: date | None = None  # New York calendar date, inclusive
    min_position: int | None = None
    max_position: int | None = None
    text_contains: str | None = None
    topics: tuple[str, ...] = ()
    entities: tuple[str, ...] = ()  # case-insensitive exact entity names
    entity_labels: tuple[str, ...] = ()  # spaCy labels: PERSON, ORG, GPE, ...
    sentiment_labels: tuple[str, ...] = ()
    emotion_labels: tuple[str, ...] = ()
    include_manual_runs: bool = False


def _aware(dt: datetime) -> datetime:
    """Timestamps without a zone are read as New York time, like the run dates."""
    return dt if dt.tzinfo else dt.replace(tzinfo=NEW_YORK)


def resolve_window(f: Filter, *, default_days: int, max_days: int, now: datetime) -> Filter:
    """Fill in a missing time window and reject one that is too long.

    With no time bounds at all, the window is the last `default_days` days. A single bound
    is completed with the default length. Date bounds and timestamp bounds may be combined
    (both apply); each kind is limited to `max_days`.
    """
    since = _aware(f.since) if f.since else None
    until = _aware(f.until) if f.until else None
    from_date, to_date = f.from_date, f.to_date

    if not any((since, until, from_date, to_date)):
        since = now - timedelta(days=default_days)

    if since or until:
        if since and not until:
            until = now if since < now else since + timedelta(days=default_days)
        elif until and not since:
            since = until - timedelta(days=default_days)
        if until <= since:
            raise QueryError("`until` must be later than `since`.")
        if until - since > timedelta(days=max_days):
            raise QueryError(f"The time window is limited to {max_days} days.")

    if from_date or to_date:
        today = now.astimezone(NEW_YORK).date()
        if from_date and not to_date:
            to_date = max(from_date, today)
        elif to_date and not from_date:
            from_date = to_date - timedelta(days=default_days - 1)
        if to_date < from_date:
            raise QueryError("`toDate` must not be earlier than `fromDate`.")
        if (to_date - from_date).days + 1 > max_days:
            raise QueryError(f"The date range is limited to {max_days} days.")

    for name, value in (("minPosition", f.min_position), ("maxPosition", f.max_position)):
        if value is not None and value < 1:
            raise QueryError(f"`{name}` must be at least 1.")
    return replace(f, since=since, until=until, from_date=from_date, to_date=to_date)


BASE_FROM = sql.SQL("""
FROM public.headlines h
JOIN public.scrapes s         ON s.id = h.scrape_id
JOIN public.collection_runs r ON r.id = s.run_id
LEFT JOIN analysis.headline_texts ht ON ht.headline_id = h.id
LEFT JOIN analysis.model_scores m    ON m.text_id = ht.text_id
LEFT JOIN analysis.lexicon_scores l  ON l.text_id = ht.text_id
LEFT JOIN analysis.style_features sf ON sf.text_id = ht.text_id
""")
# PostgreSQL drops LEFT JOINs to unique keys that a query never references, so the joins a
# particular query does not use cost nothing.

TEXT_KEY = sql.SQL("coalesce(ht.text_id, -h.id)")  # headlines not yet linked count alone


def _like_pattern(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def where(f: Filter) -> tuple[sql.Composed, dict]:
    """The WHERE clause for a resolved filter, and its parameters."""
    clauses: list[sql.Composable] = []
    params: dict = {}

    def add(clause: str, **values) -> None:
        clauses.append(sql.SQL(clause))
        params.update(values)

    if not f.include_manual_runs:
        add("r.trigger = 'scheduled'")
    if f.sources:
        add("s.source_id = ANY(%(f_sources)s)", f_sources=list(f.sources))
    if f.since:
        add("r.scheduled_at >= %(f_since)s", f_since=f.since)
    if f.until:
        add("r.scheduled_at < %(f_until)s", f_until=f.until)
    if f.from_date:
        add("r.run_date >= %(f_from_date)s", f_from_date=f.from_date)
    if f.to_date:
        add("r.run_date <= %(f_to_date)s", f_to_date=f.to_date)
    if f.min_position is not None:
        add("h.position >= %(f_min_pos)s", f_min_pos=f.min_position)
    if f.max_position is not None:
        add("h.position <= %(f_max_pos)s", f_max_pos=f.max_position)
    if f.text_contains:
        add("h.text ILIKE %(f_text)s", f_text=_like_pattern(f.text_contains))
    if f.topics:
        add(
            "EXISTS (SELECT 1 FROM analysis.topics t"
            " WHERE t.text_id = ht.text_id AND t.topic = ANY(%(f_topics)s))",
            f_topics=list(f.topics),
        )
    if f.entities:
        add(
            "EXISTS (SELECT 1 FROM analysis.entities e WHERE e.text_id = ht.text_id"
            " AND lower(e.entity) = ANY(%(f_entities)s)"
            " AND (%(f_entity_labels)s::text[] IS NULL OR e.label = ANY(%(f_entity_labels)s)))",
            f_entities=[e.lower() for e in f.entities],
            f_entity_labels=list(f.entity_labels) or None,
        )
    if f.sentiment_labels:
        add("m.sentiment_label = ANY(%(f_sentiment)s)", f_sentiment=list(f.sentiment_labels))
    if f.emotion_labels:
        add("m.emotion_label = ANY(%(f_emotion)s)", f_emotion=list(f.emotion_labels))

    if not clauses:
        return sql.SQL(""), params
    return sql.SQL("WHERE ") + sql.SQL(" AND ").join(clauses), params


# ---- Headline appearances -----------------------------------------------------------------


class HeadlineOrder(Enum):
    NEWEST = "newest"
    OLDEST = "oldest"


HEADLINE_COLUMNS = sql.SQL("""
SELECT h.id, h.position, h.text, h.article_url, h.scrape_id,
       s.source_id, s.fetched_at, s.capture_method,
       r.id AS run_id, r.scheduled_at, r.run_date, r.run_hour, r.trigger,
       ht.text_id
""")


def headlines_query(
    f: Filter, order: HeadlineOrder, limit: int, offset: int
) -> tuple[sql.Composed, dict]:
    clause, params = where(f)
    direction = sql.SQL("DESC" if order is HeadlineOrder.NEWEST else "ASC")
    query = sql.Composed(
        [
            HEADLINE_COLUMNS,
            BASE_FROM,
            clause,
            sql.SQL("\nORDER BY r.scheduled_at {}, s.source_id, h.position").format(direction),
            sql.SQL("\nLIMIT %(limit)s OFFSET %(offset)s"),
        ]
    )
    return query, {**params, "limit": limit, "offset": offset}


def count_query(f: Filter) -> tuple[sql.Composed, dict]:
    clause, params = where(f)
    return sql.Composed([sql.SQL("SELECT count(*) AS n"), BASE_FROM, clause]), params


# ---- Distinct headline texts --------------------------------------------------------------


class TextOrder(Enum):
    LAST_SEEN = "last_seen DESC"
    FIRST_SEEN = "first_seen DESC"
    APPEARANCES = "appearances DESC"
    BEST_POSITION = "best_position ASC"


def texts_query(f: Filter, order: TextOrder, limit: int, offset: int) -> tuple[sql.Composed, dict]:
    clause, params = where(f)
    query = sql.Composed(
        [
            sql.SQL("""
SELECT max(ht.text_id) AS text_id, min(h.text) AS text, count(*) AS appearances,
       min(r.scheduled_at) AS first_seen, max(r.scheduled_at) AS last_seen,
       min(h.position) AS best_position,
       array_agg(DISTINCT s.source_id ORDER BY s.source_id) AS sources,
       min(h.article_url) AS article_url
"""),
            BASE_FROM,
            clause,
            sql.SQL("\nGROUP BY {key}\nORDER BY {order}, {key}").format(
                key=TEXT_KEY, order=sql.SQL(order.value)
            ),
            sql.SQL("\nLIMIT %(limit)s OFFSET %(offset)s"),
        ]
    )
    return query, {**params, "limit": limit, "offset": offset}


# ---- Aggregates ---------------------------------------------------------------------------


class Dimension(Enum):
    SOURCE = "source"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    RUN = "run"
    HOUR_OF_DAY = "hour_of_day"
    WEEKDAY = "weekday"
    SENTIMENT_LABEL = "sentiment_label"
    EMOTION_LABEL = "emotion_label"
    TOPIC = "topic"
    ENTITY = "entity"


DIMENSIONS: dict[Dimension, str] = {
    Dimension.SOURCE: "s.source_id",
    Dimension.DAY: "r.run_date",
    Dimension.WEEK: "date_trunc('week', r.run_date)::date",  # Monday
    Dimension.MONTH: "date_trunc('month', r.run_date)::date",
    Dimension.RUN: "r.scheduled_at",
    Dimension.HOUR_OF_DAY: "r.run_hour",
    Dimension.WEEKDAY: "extract(isodow FROM r.run_date)::int",  # 1 = Monday .. 7 = Sunday
    Dimension.SENTIMENT_LABEL: "m.sentiment_label",
    Dimension.EMOTION_LABEL: "m.emotion_label",
    Dimension.TOPIC: "tp.topic",
    Dimension.ENTITY: "en.entity",
}


class Metric(Enum):
    SENTIMENT = "sentiment"
    VADER = "vader"
    TEXTBLOB = "textblob"
    SUBJECTIVITY = "subjectivity"
    AFINN = "afinn"
    CLICKBAIT = "clickbait"
    READING_EASE = "reading_ease"
    WORD_COUNT = "word_count"
    POSITION = "position"


METRICS: dict[Metric, str] = {
    # The model's P(positive) - P(negative): -1 (certainly negative) .. +1 (certainly positive)
    Metric.SENTIMENT: (
        "((m.sentiment_scores->>'positive')::float8 - (m.sentiment_scores->>'negative')::float8)"
    ),
    Metric.VADER: "l.vader_compound::float8",
    Metric.TEXTBLOB: "l.textblob_polarity::float8",
    Metric.SUBJECTIVITY: "l.textblob_subjectivity::float8",
    Metric.AFINN: "l.afinn_score::float8",
    Metric.CLICKBAIT: "sf.clickbait_score::float8",
    Metric.READING_EASE: "sf.flesch_reading_ease::float8",
    Metric.WORD_COUNT: "sf.word_count::float8",
    Metric.POSITION: "h.position::float8",
}


class Weighting(Enum):
    APPEARANCE = "appearance"  # a headline counts once per hourly capture it appeared in
    DISTINCT = "distinct"  # each distinct headline text counts once per bucket


class StatsOrder(Enum):
    KEYS = "keys"
    COUNT_DESC = "count_desc"
    METRIC_DESC = "metric_desc"  # by the first requested metric's average
    METRIC_ASC = "metric_asc"


@dataclass(frozen=True)
class StatsRequest:
    filter: Filter
    group_by: tuple[Dimension, ...] = ()
    metrics: tuple[Metric, ...] = (Metric.SENTIMENT,)
    weighting: Weighting = Weighting.APPEARANCE
    order: StatsOrder = StatsOrder.KEYS
    min_count: int = 1
    limit: int = 1000


def _dimension_joins(group_by: tuple[Dimension, ...], f: Filter) -> tuple[sql.Composable, dict]:
    joins: list[sql.Composable] = []
    params: dict = {}
    if Dimension.TOPIC in group_by:
        joins.append(sql.SQL("\nJOIN analysis.topics tp ON tp.text_id = ht.text_id"))
    if Dimension.ENTITY in group_by:
        joins.append(
            sql.SQL(
                "\nJOIN analysis.entities en ON en.text_id = ht.text_id"
                " AND (%(d_entity_labels)s::text[] IS NULL OR en.label = ANY(%(d_entity_labels)s))"
            )
        )
        params["d_entity_labels"] = list(f.entity_labels) or None
    return sql.Composed(joins), params


def _label_counts(column: str, prefix: str, labels: tuple[str, ...]) -> list[sql.Composable]:
    return [
        sql.SQL("count(*) FILTER (WHERE {col} = {label}) AS {alias}").format(
            col=sql.SQL(column), label=sql.Literal(label), alias=sql.Identifier(f"{prefix}{label}")
        )
        for label in labels
    ]


def _aggregates(value: sql.Composable, i: int) -> sql.Composed:
    return sql.SQL(
        "avg({v}) AS {a}, stddev_samp({v}) AS {sd}, min({v}) AS {mn}, max({v}) AS {mx}"
    ).format(
        v=value,
        a=sql.Identifier(f"avg_{i}"),
        sd=sql.Identifier(f"sd_{i}"),
        mn=sql.Identifier(f"min_{i}"),
        mx=sql.Identifier(f"max_{i}"),
    )


def stats_query(req: StatsRequest) -> tuple[sql.Composed, dict]:
    if len(set(req.group_by)) != len(req.group_by):
        raise QueryError("`groupBy` lists a dimension twice.")
    if not req.metrics:
        raise QueryError("Request at least one metric.")
    clause, params = where(req.filter)
    joins, join_params = _dimension_joins(req.group_by, req.filter)
    params.update(join_params)

    keys = [sql.Identifier(f"k_{d.value}") for d in req.group_by]
    key_select = [
        sql.SQL("{} AS {}").format(sql.SQL(DIMENSIONS[d]), k)
        for d, k in zip(req.group_by, keys, strict=True)
    ]
    exprs = [sql.SQL(METRICS[m]) for m in req.metrics]

    if req.weighting is Weighting.APPEARANCE:
        selects = [
            *key_select,
            sql.SQL("count(*) AS n"),
            sql.SQL("count(DISTINCT {}) AS texts").format(TEXT_KEY),
            sql.SQL("count(m.text_id) AS analyzed"),
        ]
        for i, e in enumerate(exprs):
            selects.append(_aggregates(e, i))
        selects += _label_counts("m.sentiment_label", "s_", SENTIMENT_LABELS)
        selects += _label_counts("m.emotion_label", "e_", EMOTION_LABELS)
        body = sql.Composed(
            [
                sql.SQL("SELECT ") + sql.SQL(",\n       ").join(selects),
                BASE_FROM,
                joins,
                sql.SQL("\n"),
                clause,
            ]
        )
        group = sql.SQL("\nGROUP BY {}").format(sql.SQL(", ").join(keys)) if keys else sql.SQL("")
        having = sql.SQL("\nHAVING count(*) >= %(min_count)s")
        weight = sql.SQL("n")
    else:
        # One row per (bucket, distinct text) first: that text's average for each metric
        # over its appearances in the bucket, and its labels. Then average those rows.
        inner = [
            *key_select,
            sql.SQL("{} AS tk").format(TEXT_KEY),
            sql.SQL("count(*) AS n"),
            *[
                sql.SQL("avg({}) AS {}").format(e, sql.Identifier(f"v_{i}"))
                for i, e in enumerate(exprs)
            ],
            sql.SQL("max(m.sentiment_label) AS sl"),
            sql.SQL("max(m.emotion_label) AS el"),
        ]
        inner_group = sql.SQL("\nGROUP BY ") + sql.SQL(", ").join(
            [*[sql.SQL(DIMENSIONS[d]) for d in req.group_by], TEXT_KEY]
        )
        selects = [
            *keys,
            sql.SQL("sum(n)::bigint AS n"),
            sql.SQL("count(*) AS texts"),
            sql.SQL("count(sl) AS analyzed"),
        ]
        for i in range(len(exprs)):
            v = sql.Identifier(f"v_{i}")
            selects.append(_aggregates(v, i))
        selects += _label_counts("sl", "s_", SENTIMENT_LABELS)
        selects += _label_counts("el", "e_", EMOTION_LABELS)
        body = sql.Composed(
            [
                sql.SQL("SELECT ") + sql.SQL(",\n       ").join(selects),
                sql.SQL("\nFROM (\nSELECT ") + sql.SQL(", ").join(inner),
                BASE_FROM,
                joins,
                sql.SQL("\n"),
                clause,
                inner_group,
                sql.SQL("\n) per_text"),
            ]
        )
        group = sql.SQL("\nGROUP BY {}").format(sql.SQL(", ").join(keys)) if keys else sql.SQL("")
        having = sql.SQL("\nHAVING count(*) >= %(min_count)s")
        weight = sql.SQL("texts")

    if req.order is StatsOrder.COUNT_DESC:
        order = [sql.SQL("{} DESC").format(weight), *keys]
    elif req.order in (StatsOrder.METRIC_DESC, StatsOrder.METRIC_ASC):
        direction = "DESC" if req.order is StatsOrder.METRIC_DESC else "ASC"
        order = [sql.SQL(f"avg_0 {direction} NULLS LAST"), *keys]
    else:
        order = list(keys)
    order_sql = sql.SQL("\nORDER BY ") + sql.SQL(", ").join(order) if order else sql.SQL("")

    query = sql.Composed([body, group, having, order_sql, sql.SQL("\nLIMIT %(limit)s")])
    return query, {**params, "min_count": req.min_count, "limit": req.limit}


# ---- Front pages --------------------------------------------------------------------------

FRONT_PAGES = sql.SQL("""
SELECT src.id AS source_id, x.scrape_id, x.fetched_at, x.capture_method,
       x.run_id, x.scheduled_at, x.run_date, x.run_hour, x.trigger, x.headline_count
FROM public.sources src
CROSS JOIN LATERAL (
    SELECT s.id AS scrape_id, s.fetched_at, s.capture_method, s.headline_count,
           r.id AS run_id, r.scheduled_at, r.run_date, r.run_hour, r.trigger
    FROM public.scrapes s
    JOIN public.collection_runs r ON r.id = s.run_id
    WHERE s.source_id = src.id
      AND s.fetched_at <= %(at)s
      AND s.fetched_at > %(at)s - make_interval(hours => %(max_age_hours)s)
    ORDER BY s.fetched_at DESC
    LIMIT 1
) x
WHERE (%(sources)s::text[] IS NULL OR src.id = ANY(%(sources)s))
ORDER BY src.id
""")


def front_pages_query(
    at: datetime, sources: tuple[str, ...], max_age_hours: int
) -> tuple[sql.Composable, dict]:
    if not 1 <= max_age_hours <= 168:
        raise QueryError("`maxAgeHours` must be between 1 and 168.")
    return FRONT_PAGES, {
        "at": _aware(at),
        "max_age_hours": max_age_hours,
        "sources": list(sources) or None,
    }


SCRAPE_HEADLINES = sql.SQL("""
SELECT h.id, h.position, h.text, h.article_url, h.scrape_id,
       s.source_id, s.fetched_at, s.capture_method,
       r.id AS run_id, r.scheduled_at, r.run_date, r.run_hour, r.trigger,
       ht.text_id
FROM public.headlines h
JOIN public.scrapes s         ON s.id = h.scrape_id
JOIN public.collection_runs r ON r.id = s.run_id
LEFT JOIN analysis.headline_texts ht ON ht.headline_id = h.id
WHERE h.scrape_id = ANY(%(scrape_ids)s)
ORDER BY h.scrape_id, h.position
""")

# ---- Lookups used by the batch loaders (each takes a list of ids) -------------------------

SOURCES = sql.SQL("SELECT id, name, homepage_url, capture_method FROM public.sources ORDER BY id")

TEXT_ANALYSES = sql.SQL("""
SELECT ids.text_id,
       m.sentiment_label, m.sentiment_score, m.sentiment_scores,
       m.emotion_label, m.emotion_score, m.emotion_scores,
       l.vader_compound, l.vader_positive, l.vader_negative, l.vader_neutral,
       l.textblob_polarity, l.textblob_subjectivity, l.afinn_score, l.nrc_emotions, l.empath,
       sf.char_count, sf.word_count, sf.flesch_reading_ease, sf.flesch_kincaid_grade,
       sf.starts_with_number, sf.is_question, sf.has_exclamation, sf.second_person,
       sf.forward_reference, sf.hyperbole_count, sf.all_caps_words, sf.clickbait_score,
       ts.analyzer_version, ts.analyzed_at
FROM unnest(%(ids)s::bigint[]) AS ids(text_id)
LEFT JOIN analysis.model_scores m    ON m.text_id = ids.text_id
LEFT JOIN analysis.lexicon_scores l  ON l.text_id = ids.text_id
LEFT JOIN analysis.style_features sf ON sf.text_id = ids.text_id
LEFT JOIN analysis.text_status ts    ON ts.text_id = ids.text_id
""")

TOPICS = sql.SQL(
    "SELECT text_id, topic, score FROM analysis.topics"
    " WHERE text_id = ANY(%(ids)s) ORDER BY text_id, score DESC"
)
ENTITIES = sql.SQL(
    "SELECT text_id, entity, label FROM analysis.entities"
    " WHERE text_id = ANY(%(ids)s) ORDER BY text_id, ordinal"
)
KEYPHRASES = sql.SQL(
    "SELECT text_id, phrase, score FROM analysis.keyphrases"
    " WHERE text_id = ANY(%(ids)s) ORDER BY text_id, rank"
)

HEADLINE_IMAGES = sql.SQL("""
SELECT i.headline_id, i.position, i.image_url, i.alt_text,
       d.status AS download_status,
       a.id AS asset_id, a.width, a.height, a.format,
       f.brightness, f.saturation, f.colorfulness, f.warmth, f.is_grayscale,
       f.face_count, f.largest_face_share, f.dominant_expression,
       (SELECT jsonb_object_agg(kind, tag) FROM (
            SELECT DISTINCT ON (t.kind) t.kind, t.tag FROM analysis.image_tags t
            WHERE t.asset_id = a.id ORDER BY t.kind, t.score DESC) best) AS tags,
       (SELECT mt.similarity FROM analysis.headline_texts ht
          JOIN analysis.image_text_match mt ON mt.text_id = ht.text_id AND mt.asset_id = a.id
         WHERE ht.headline_id = i.headline_id) AS headline_match
FROM public.images i
LEFT JOIN public.image_downloads d ON d.image_url = i.image_url
LEFT JOIN public.image_assets a    ON a.id = d.asset_id
LEFT JOIN analysis.image_features f ON f.asset_id = a.id
WHERE i.headline_id = ANY(%(ids)s)
ORDER BY i.headline_id, i.position
""")

STORIES = sql.SQL("""
SELECT id, story_date, label, member_count, source_count, sources
FROM analysis.stories
WHERE story_date BETWEEN %(from_date)s AND %(to_date)s
  AND source_count >= %(min_sources)s
ORDER BY story_date DESC, source_count DESC, member_count DESC, id
LIMIT %(limit)s
""")

STORY_MEMBERS = sql.SQL("""
SELECT sm.story_id, sm.text_id, t.text, sm.similarity
FROM analysis.story_members sm
JOIN analysis.texts t ON t.id = sm.text_id
WHERE sm.story_id = ANY(%(ids)s)
ORDER BY sm.story_id, sm.similarity DESC
""")

LATEST_RUN = sql.SQL("""
SELECT r.id AS run_id, r.scheduled_at, r.run_date, r.run_hour, r.trigger,
       count(s.id) AS sources_captured
FROM public.collection_runs r
LEFT JOIN public.scrapes s ON s.run_id = r.id
WHERE r.id = (SELECT id FROM public.collection_runs ORDER BY scheduled_at DESC LIMIT 1)
GROUP BY r.id
""")


def utcnow() -> datetime:
    return datetime.now(UTC)

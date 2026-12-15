"""GraphQL object types. Each is built from a database row; nested data is fetched lazily
(only when the client asks for it) through the request's batch loaders."""

from __future__ import annotations

import base64
import datetime as dt

import strawberry
from strawberry.scalars import JSON

from headline_api import queries

# ---- Enums (re-exported from queries so the SQL and the schema share one definition) ----

Dimension = strawberry.enum(
    queries.Dimension,
    description="What to group aggregates by. Grouping by TOPIC or ENTITY counts a headline "
    "once per topic/entity it has, so their buckets can overlap.",
)
Metric = strawberry.enum(
    queries.Metric,
    description="A number per headline to aggregate. SENTIMENT is the model's "
    "P(positive) - P(negative), from -1 to +1.",
)
Weighting = strawberry.enum(
    queries.Weighting,
    description="APPEARANCE: a headline counts once per hourly capture it appeared in "
    "(longer-running headlines weigh more). DISTINCT: each distinct headline text counts once "
    "per bucket.",
)
StatsOrder = strawberry.enum(queries.StatsOrder)
HeadlineOrder = strawberry.enum(queries.HeadlineOrder)
TextOrder = strawberry.enum(queries.TextOrder)


def _loaders(info: strawberry.Info):
    return info.context["loaders"]


# ---- Sources and runs ----------------------------------------------------------------------

POSITION_MEANING = {
    "html": "Order on the homepage, top first.",
    "nyt_api": "The NYT Top Stories API's order, which follows the homepage.",
    "rss": "Order in the RSS feed: mostly newest first, NOT homepage prominence.",
}


@strawberry.type
class Source:
    id: strawberry.ID
    name: str
    homepage_url: str
    capture_method: str = strawberry.field(description="html, rss or nyt_api")

    @strawberry.field(description="What a headline's `position` means for this source.")
    def position_meaning(self) -> str:
        return POSITION_MEANING.get(self.capture_method, "Order in the capture.")

    @classmethod
    def from_row(cls, row: dict) -> Source:
        return cls(
            id=strawberry.ID(row["id"]),
            name=row["name"],
            homepage_url=row["homepage_url"],
            capture_method=row["capture_method"],
        )


def _source(info: strawberry.Info, source_id: str) -> Source:
    row = _loaders(info).sources().get(source_id)
    if row is None:  # a source row always exists for a capture; this is belt and braces
        return Source(id=strawberry.ID(source_id), name=source_id, homepage_url="",
                      capture_method="")  # fmt: skip
    return Source.from_row(row)


@strawberry.type(description="One hourly collection run (or a manual one).")
class Run:
    id: strawberry.ID
    scheduled_at: dt.datetime = strawberry.field(description="The run's hourly slot.")
    date: dt.date = strawberry.field(description="Calendar date in New York.")
    hour: int = strawberry.field(description="Hour of day in New York, 0-23.")
    trigger: str = strawberry.field(description="scheduled or manual")

    @classmethod
    def from_row(cls, row: dict) -> Run:
        return cls(
            id=strawberry.ID(str(row["run_id"])),
            scheduled_at=row["scheduled_at"],
            date=row["run_date"],
            hour=row["run_hour"],
            trigger=row["trigger"],
        )


# ---- Analysis of a distinct headline text --------------------------------------------------


@strawberry.type
class LabelScore:
    label: str
    score: float


def _label_scores(scores: dict | None) -> list[LabelScore]:
    items = sorted((scores or {}).items(), key=lambda kv: -kv[1])
    return [LabelScore(label=k, score=float(v)) for k, v in items]


@strawberry.type
class Sentiment:
    label: str = strawberry.field(description="negative, neutral or positive")
    confidence: float = strawberry.field(description="The model's probability for `label`.")
    positive: float
    neutral: float
    negative: float

    @strawberry.field(description="positive - negative, from -1 to +1 (the SENTIMENT metric).")
    def signed(self) -> float:
        return self.positive - self.negative


@strawberry.type
class Emotion:
    label: str = strawberry.field(
        description="anger, disgust, fear, joy, neutral, sadness or surprise"
    )
    confidence: float
    scores: list[LabelScore]


@strawberry.type(description="Word-list (lexicon) scores. No machine-learning model involved.")
class Lexicon:
    vader_compound: float = strawberry.field(description="-1 .. +1")
    vader_positive: float
    vader_negative: float
    vader_neutral: float
    textblob_polarity: float = strawberry.field(description="-1 .. +1")
    textblob_subjectivity: float = strawberry.field(description="0 (objective) .. 1")
    afinn_score: float = strawberry.field(description="Sum of word valences (-5 .. +5 each).")
    nrc_emotions: JSON = strawberry.field(description='NRC word counts, e.g. {"fear": 2}')
    empath: JSON = strawberry.field(description="Non-zero Empath categories.")


@strawberry.type(description="Readability and clickbait-style features.")
class Style:
    char_count: int
    word_count: int
    flesch_reading_ease: float = strawberry.field(description="Higher is easier to read.")
    flesch_kincaid_grade: float
    starts_with_number: bool
    is_question: bool
    has_exclamation: bool
    second_person: bool
    forward_reference: bool = strawberry.field(description='"This is why...", "Here\'s what..."')
    hyperbole_count: int
    all_caps_words: int
    clickbait_score: float = strawberry.field(description="0 .. 1 heuristic")


@strawberry.type
class Topic:
    topic: str
    score: float


@strawberry.type
class Entity:
    text: str
    label: str = strawberry.field(description="spaCy label: PERSON, ORG, GPE, NORP, EVENT, ...")


@strawberry.type
class Keyphrase:
    phrase: str
    score: float = strawberry.field(description="YAKE score: LOWER is more relevant.")


@strawberry.type(
    description="The analyzer's results for one distinct headline text. Fields are null "
    "until the analyzer has processed the text (normally within the hour)."
)
class TextAnalysis:
    text_id: strawberry.ID
    sentiment: Sentiment | None
    emotion: Emotion | None
    lexicon: Lexicon | None
    style: Style | None
    analyzer_version: str | None
    analyzed_at: dt.datetime | None

    @strawberry.field
    async def topics(self, info: strawberry.Info) -> list[Topic]:
        rows = await _loaders(info).topics.load(int(self.text_id))
        return [Topic(topic=r["topic"], score=r["score"]) for r in rows]

    @strawberry.field
    async def entities(self, info: strawberry.Info) -> list[Entity]:
        rows = await _loaders(info).entities.load(int(self.text_id))
        return [Entity(text=r["entity"], label=r["label"]) for r in rows]

    @strawberry.field
    async def keyphrases(self, info: strawberry.Info) -> list[Keyphrase]:
        rows = await _loaders(info).keyphrases.load(int(self.text_id))
        return [Keyphrase(phrase=r["phrase"], score=r["score"]) for r in rows]

    @classmethod
    def from_row(cls, row: dict) -> TextAnalysis:
        sentiment = emotion = lexicon = style = None
        if row.get("sentiment_label") is not None:
            p = row["sentiment_scores"] or {}
            sentiment = Sentiment(
                label=row["sentiment_label"],
                confidence=row["sentiment_score"],
                positive=float(p.get("positive", 0.0)),
                neutral=float(p.get("neutral", 0.0)),
                negative=float(p.get("negative", 0.0)),
            )
            emotion = Emotion(
                label=row["emotion_label"],
                confidence=row["emotion_score"],
                scores=_label_scores(row["emotion_scores"]),
            )
        if row.get("vader_compound") is not None:
            lexicon = Lexicon(**{k: row[k] for k in Lexicon.__annotations__})
        if row.get("char_count") is not None:
            style = Style(**{k: row[k] for k in Style.__annotations__})
        return cls(
            text_id=strawberry.ID(str(row["text_id"])),
            sentiment=sentiment,
            emotion=emotion,
            lexicon=lexicon,
            style=style,
            analyzer_version=row.get("analyzer_version"),
            analyzed_at=row.get("analyzed_at"),
        )


async def _analysis(info: strawberry.Info, text_id: int | None) -> TextAnalysis | None:
    if text_id is None:  # captured, but not yet linked to a text by the analyzer
        return None
    row = await _loaders(info).analysis.load(text_id)
    return TextAnalysis.from_row(row) if row else None


# ---- Images ---------------------------------------------------------------------------------


@strawberry.type(description="An image shown next to a headline, with its analysis if any.")
class Image:
    position: int
    url: str
    alt_text: str | None
    download_status: str | None = strawberry.field(
        description="pending, stored, failed, blocked or skipped"
    )
    asset_id: strawberry.ID | None = strawberry.field(
        description="The distinct image file (the same photo on several pages shares one)."
    )
    width: int | None
    height: int | None
    format: str | None
    brightness: float | None
    saturation: float | None
    colorfulness: float | None
    warmth: float | None
    is_grayscale: bool | None
    face_count: int | None
    largest_face_share: float | None
    dominant_expression: str | None
    tags: JSON | None = strawberry.field(description='Best tag per kind: {"topic", "mood", "shot"}')
    headline_match: float | None = strawberry.field(
        description="CLIP similarity between the image and this headline."
    )

    @classmethod
    def from_row(cls, row: dict) -> Image:
        fields = {k: row.get(k) for k in cls.__annotations__ if k not in ("url", "asset_id")}
        asset = row.get("asset_id")
        return cls(
            url=row["image_url"],
            asset_id=strawberry.ID(str(asset)) if asset is not None else None,
            **fields,
        )


# ---- Headlines ------------------------------------------------------------------------------


@strawberry.type(description="One headline as it appeared in one capture of a front page.")
class Headline:
    id: strawberry.ID
    position: int = strawberry.field(description="1 = first. See Source.positionMeaning.")
    text: str
    article_url: str
    captured_at: dt.datetime = strawberry.field(description="When the page was downloaded.")
    run: Run
    text_id: strawberry.ID | None = strawberry.field(
        description="The distinct text this headline is an instance of (null until linked)."
    )
    source_id: strawberry.Private[str]

    @strawberry.field
    def source(self, info: strawberry.Info) -> Source:
        return _source(info, self.source_id)

    @strawberry.field
    async def analysis(self, info: strawberry.Info) -> TextAnalysis | None:
        return await _analysis(info, int(self.text_id) if self.text_id else None)

    @strawberry.field
    async def images(self, info: strawberry.Info) -> list[Image]:
        return [Image.from_row(r) for r in await _loaders(info).images.load(int(self.id))]

    @classmethod
    def from_row(cls, row: dict) -> Headline:
        return cls(
            id=strawberry.ID(str(row["id"])),
            position=row["position"],
            text=row["text"],
            article_url=row["article_url"],
            captured_at=row["fetched_at"],
            run=Run.from_row(row),
            text_id=strawberry.ID(str(row["text_id"])) if row["text_id"] is not None else None,
            source_id=row["source_id"],
        )


@strawberry.type
class PageInfo:
    has_next_page: bool
    end_cursor: str | None


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"offset:{offset}".encode()).decode()


def decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        kind, _, value = base64.urlsafe_b64decode(cursor.encode()).decode().partition(":")
        offset = int(value)
    except (ValueError, UnicodeDecodeError) as exc:
        raise queries.QueryError("Invalid cursor.") from exc
    if kind != "offset" or offset < 0:
        raise queries.QueryError("Invalid cursor.")
    return offset


@strawberry.type
class HeadlineConnection:
    nodes: list[Headline]
    page_info: PageInfo
    filter: strawberry.Private[queries.Filter]

    @strawberry.field(description="Total matching headlines (an extra query; ask only if needed).")
    def total_count(self, info: strawberry.Info) -> int:
        query, params = queries.count_query(self.filter)
        return info.context["db"].fetch_one(query, params)["n"]


@strawberry.type(description="A distinct headline text, summarised over the filter's window.")
class HeadlineText:
    text_id: strawberry.ID | None
    text: str
    appearances: int = strawberry.field(description="Hourly captures it appeared in.")
    first_seen: dt.datetime = strawberry.field(description="First run slot it appeared in.")
    last_seen: dt.datetime
    best_position: int
    sources: list[str]
    article_url: str

    @strawberry.field
    async def analysis(self, info: strawberry.Info) -> TextAnalysis | None:
        return await _analysis(info, int(self.text_id) if self.text_id else None)

    @classmethod
    def from_row(cls, row: dict) -> HeadlineText:
        tid = row["text_id"]
        return cls(
            text_id=strawberry.ID(str(tid)) if tid is not None else None,
            text=row["text"],
            appearances=row["appearances"],
            first_seen=row["first_seen"],
            last_seen=row["last_seen"],
            best_position=row["best_position"],
            sources=list(row["sources"]),
            article_url=row["article_url"],
        )


@strawberry.type
class HeadlineTextConnection:
    nodes: list[HeadlineText]
    page_info: PageInfo


# ---- Front pages ----------------------------------------------------------------------------


@strawberry.type(description="One source's front page as captured by a single run.")
class FrontPage:
    captured_at: dt.datetime
    run: Run
    headline_count: int
    source_id: strawberry.Private[str]
    scrape_id: strawberry.Private[int]

    @strawberry.field
    def source(self, info: strawberry.Info) -> Source:
        return _source(info, self.source_id)

    @strawberry.field
    async def headlines(
        self, info: strawberry.Info, max_position: int | None = None
    ) -> list[Headline]:
        rows = await _loaders(info).scrape_headlines.load(self.scrape_id)
        return [
            Headline.from_row(r)
            for r in rows
            if max_position is None or r["position"] <= max_position
        ]

    @classmethod
    def from_row(cls, row: dict) -> FrontPage:
        return cls(
            captured_at=row["fetched_at"],
            run=Run.from_row(row),
            headline_count=row["headline_count"],
            source_id=row["source_id"],
            scrape_id=row["scrape_id"],
        )


# ---- Aggregates -----------------------------------------------------------------------------


@strawberry.type
class MetricStat:
    metric: Metric
    avg: float | None
    stddev: float | None = strawberry.field(description="Sample standard deviation.")
    min: float | None
    max: float | None


@strawberry.type(description="Share of analysed headlines with each sentiment label (0..1).")
class SentimentShares:
    negative: float | None
    neutral: float | None
    positive: float | None


@strawberry.type(description="Share of analysed headlines with each emotion label (0..1).")
class EmotionShares:
    anger: float | None
    disgust: float | None
    fear: float | None
    joy: float | None
    neutral: float | None
    sadness: float | None
    surprise: float | None


@strawberry.type(
    description="One group of an aggregate. Only the keys you grouped by are filled in."
)
class StatsBucket:
    source: str | None = None
    day: dt.date | None = None
    week: dt.date | None = strawberry.field(default=None, description="The Monday of the week.")
    month: dt.date | None = strawberry.field(default=None, description="The 1st of the month.")
    run: dt.datetime | None = strawberry.field(default=None, description="The run's hourly slot.")
    hour_of_day: int | None = None
    weekday: int | None = strawberry.field(default=None, description="1 = Monday .. 7 = Sunday")
    sentiment_label: str | None = None
    emotion_label: str | None = None
    topic: str | None = None
    entity: str | None = None
    count: int = strawberry.field(default=0, description="Headline appearances in the bucket.")
    texts: int = strawberry.field(default=0, description="Distinct headline texts.")
    analyzed: int = strawberry.field(
        default=0, description="How many of them (per the weighting) have model scores."
    )
    metrics: list[MetricStat] = strawberry.field(
        default_factory=list, description="One entry per requested metric, in request order."
    )
    sentiment_shares: SentimentShares | None = None
    emotion_shares: EmotionShares | None = None

    @strawberry.field(description="The stats for one metric (it must have been requested).")
    def metric(self, name: Metric) -> MetricStat | None:
        return next((m for m in self.metrics if m.metric == name), None)

    @classmethod
    def from_row(
        cls, row: dict, group_by: list[queries.Dimension], metrics: list[queries.Metric]
    ) -> StatsBucket:
        keys = {d.value: row[f"k_{d.value}"] for d in group_by}
        analyzed = row["analyzed"]

        def share(prefix: str, label: str) -> float | None:
            return row[f"{prefix}{label}"] / analyzed if analyzed else None

        return cls(
            **keys,
            count=row["n"],
            texts=row["texts"],
            analyzed=analyzed,
            metrics=[
                MetricStat(
                    metric=m,
                    avg=row[f"avg_{i}"],
                    stddev=row[f"sd_{i}"],
                    min=row[f"min_{i}"],
                    max=row[f"max_{i}"],
                )
                for i, m in enumerate(metrics)
            ],
            sentiment_shares=SentimentShares(
                **{lb: share("s_", lb) for lb in queries.SENTIMENT_LABELS}
            ),
            emotion_shares=EmotionShares(**{lb: share("e_", lb) for lb in queries.EMOTION_LABELS}),
        )


# ---- Stories --------------------------------------------------------------------------------


@strawberry.type
class StoryMember:
    text_id: strawberry.ID
    text: str
    similarity: float = strawberry.field(description="Cosine similarity to the story centre.")

    @strawberry.field
    async def analysis(self, info: strawberry.Info) -> TextAnalysis | None:
        return await _analysis(info, int(self.text_id))


@strawberry.type(description="The same news event across outlets on one day.")
class Story:
    id: strawberry.ID
    date: dt.date
    label: str = strawberry.field(description="The member headline closest to the centre.")
    member_count: int
    source_count: int
    sources: list[str]

    @strawberry.field
    async def members(self, info: strawberry.Info) -> list[StoryMember]:
        rows = await _loaders(info).story_members.load(int(self.id))
        return [
            StoryMember(
                text_id=strawberry.ID(str(r["text_id"])), text=r["text"], similarity=r["similarity"]
            )
            for r in rows
        ]

    @classmethod
    def from_row(cls, row: dict) -> Story:
        return cls(
            id=strawberry.ID(str(row["id"])),
            date=row["story_date"],
            label=row["label"],
            member_count=row["member_count"],
            source_count=row["source_count"],
            sources=list(row["sources"]),
        )


@strawberry.type
class LatestRun:
    run: Run
    sources_captured: int

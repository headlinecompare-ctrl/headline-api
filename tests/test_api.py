"""End-to-end: GraphQL over HTTP, against the seeded database (see fixtures/seed.sql),
connected as the read-only api_reader role."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration

A, B, C, D = -0.75, 0.88, -0.50, 0.10  # signed model sentiment of the four seeded texts
WINDOW = {"fromDate": "2026-12-01", "toDate": "2026-12-02"}


def by_source(buckets):
    return {b["source"]: b for b in buckets}


# ---- auth --------------------------------------------------------------------------------


def test_health_needs_no_key(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_graphql_requires_key(client):
    q = {"query": "{ sources { id } }"}
    assert client.post("/graphql", json=q).status_code == 401
    assert client.post("/graphql", json=q, headers={"x-api-key": "wrong"}).status_code == 401


def test_ide_page_loads_without_key(client):
    resp = client.get("/graphql", headers={"accept": "text/html"})
    assert resp.status_code == 200
    assert "graphiql" in resp.text.lower()


# ---- lists -------------------------------------------------------------------------------


def test_sources(gql):
    data = gql("{ sources { id name captureMethod positionMeaning } }")
    ids = [s["id"] for s in data["sources"]]
    assert ids == ["bbc", "wsj"]


def test_headlines_for_a_paper_on_a_day_at_an_hour(gql):
    # "All the headlines for a paper for a certain time on a certain day."
    data = gql(
        """query($f: HeadlineFilter) {
             headlines(filter: $f, order: OLDEST) {
               totalCount
               nodes { position text run { date hour } source { id }
                       analysis { sentiment { label signed } } }
             } }""",
        {
            "f": {
                "sources": ["bbc"],
                "since": "2026-12-01T10:00:00-05:00",
                "until": "2026-12-01T11:00:00-05:00",
            }
        },
    )
    conn = data["headlines"]
    assert conn["totalCount"] == 2
    assert [(n["position"], n["text"]) for n in conn["nodes"]] == [
        (1, "Scientists find cure"),
        (2, "Markets fall as recession fears grow"),
    ]
    assert conn["nodes"][0]["run"] == {"date": "2026-12-01", "hour": 10}
    assert conn["nodes"][0]["analysis"]["sentiment"]["label"] == "positive"
    assert conn["nodes"][0]["analysis"]["sentiment"]["signed"] == pytest.approx(B, abs=1e-6)


def test_manual_runs_excluded_by_default(gql):
    q = """query($f: HeadlineFilter) { headlines(filter: $f) { totalCount } }"""
    assert gql(q, {"f": {**WINDOW, "sources": ["bbc"]}})["headlines"]["totalCount"] == 5
    with_manual = {**WINDOW, "sources": ["bbc"], "includeManualRuns": True}
    assert gql(q, {"f": with_manual})["headlines"]["totalCount"] == 6


def test_headlines_pagination(gql):
    q = """query($f: HeadlineFilter, $after: String) {
             headlines(filter: $f, first: 4, after: $after) {
               nodes { id } pageInfo { hasNextPage endCursor } } }"""
    seen, after = [], None
    while True:
        page = gql(q, {"f": WINDOW, "after": after})["headlines"]
        seen += [n["id"] for n in page["nodes"]]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    assert len(seen) == len(set(seen)) == 10


def test_headline_filters(gql):
    q = """query($f: HeadlineFilter) { headlines(filter: $f, first: 50) { nodes { text } } }"""

    def texts(**f):
        return {n["text"] for n in gql(q, {"f": {**WINDOW, **f}})["headlines"]["nodes"]}

    assert texts(sentimentLabels=["positive"]) == {"Scientists find cure"}
    assert texts(topics=["economy"]) == {
        "Markets fall as recession fears grow",
        "Fed holds rates steady",
    }
    assert texts(entities=["Florida"]) == {"Storm hits Florida coast"}
    assert texts(textContains="FED") == {"Fed holds rates steady"}
    assert texts(minPosition=3) == {"Breaking: something new"}


def test_texts_are_distinct(gql):
    data = gql(
        """query($f: HeadlineFilter) { texts(filter: $f, order: APPEARANCES) {
             nodes { text appearances sources } } }""",
        {"f": WINDOW},
    )
    nodes = data["texts"]["nodes"]
    assert nodes[0]["text"] in {"Markets fall as recession fears grow", "Fed holds rates steady"}
    a = next(n for n in nodes if n["text"].startswith("Markets"))
    assert a["appearances"] == 3 and sorted(a["sources"]) == ["bbc", "wsj"]


def test_front_pages_at_a_moment(gql):
    data = gql(
        """{ frontPages(at: "2026-12-01T09:45:00-05:00") {
               source { id } run { trigger } headlines { position text } } }"""
    )
    pages = {p["source"]["id"]: p for p in data["frontPages"]}
    # The manual 09:32 capture is the latest bbc front page at 09:45.
    assert pages["bbc"]["run"]["trigger"] == "manual"
    assert [h["text"] for h in pages["bbc"]["headlines"]] == [
        "Markets fall as recession fears grow"
    ]
    assert [h["text"] for h in pages["wsj"]["headlines"]] == ["Fed holds rates steady"]


def test_front_page_too_old_is_null(gql):
    data = gql("""{ frontPage(source: "bbc", at: "2026-12-05T09:00:00-05:00") { capturedAt } }""")
    assert data["frontPage"] is None


# ---- stats -------------------------------------------------------------------------------

STATS = """query($f: HeadlineFilter, $g: [Dimension!], $w: Weighting!, $m: [Metric!]) {
  stats(filter: $f, groupBy: $g, weighting: $w, metrics: $m) {
    source day count texts analyzed
    sentiment: metric(name: SENTIMENT) { avg min max }
    sentimentShares { negative neutral positive }
  } }"""


def test_average_sentiment_by_newspaper(gql):
    # "Headlines from a date range and their average sentiment by newspaper."
    rows = by_source(gql(STATS, {"f": WINDOW, "g": ["SOURCE"], "w": "APPEARANCE"})["stats"])
    assert rows["bbc"]["count"] == 5 and rows["bbc"]["analyzed"] == 5
    assert rows["bbc"]["sentiment"]["avg"] == pytest.approx((2 * A + 2 * B + C) / 5, abs=1e-5)
    assert rows["bbc"]["sentiment"]["min"] == pytest.approx(A, abs=1e-5)
    # wsj has one headline that isn't analysed yet: counted, but not averaged.
    assert rows["wsj"]["count"] == 5 and rows["wsj"]["analyzed"] == 4
    assert rows["wsj"]["sentiment"]["avg"] == pytest.approx((3 * D + A) / 4, abs=1e-5)
    assert rows["bbc"]["sentimentShares"]["positive"] == pytest.approx(2 / 5)


def test_distinct_weighting_counts_each_text_once(gql):
    rows = by_source(gql(STATS, {"f": WINDOW, "g": ["SOURCE"], "w": "DISTINCT"})["stats"])
    assert rows["bbc"]["texts"] == 3 and rows["bbc"]["count"] == 5
    assert rows["bbc"]["sentiment"]["avg"] == pytest.approx((A + B + C) / 3, abs=1e-5)
    assert rows["wsj"]["sentiment"]["avg"] == pytest.approx((D + A) / 2, abs=1e-5)


def test_top_n_per_day_by_newspaper(gql):
    # "Average sentiment of a newspaper's top 25 headlines per day" (top 1 in this tiny seed).
    data = gql(
        STATS,
        {"f": {**WINDOW, "maxPosition": 1}, "g": ["SOURCE", "DAY"], "w": "APPEARANCE"},
    )
    got = {(r["source"], r["day"]): r["sentiment"]["avg"] for r in data["stats"]}
    assert got == {
        ("bbc", "2026-12-01"): pytest.approx((A + B) / 2, abs=1e-5),
        ("bbc", "2026-12-02"): pytest.approx(C, abs=1e-5),
        ("wsj", "2026-12-01"): pytest.approx(D, abs=1e-5),
        ("wsj", "2026-12-02"): pytest.approx(D, abs=1e-5),
    }


def test_stats_overall_and_by_topic(gql):
    overall = gql(STATS, {"f": WINDOW, "g": [], "w": "APPEARANCE"})["stats"]
    assert len(overall) == 1 and overall[0]["count"] == 10
    data = gql(
        """query($f: HeadlineFilter) { stats(filter: $f, groupBy: [TOPIC], order: COUNT_DESC) {
             topic count } }""",
        {"f": WINDOW},
    )
    assert data["stats"][0] == {"topic": "economy", "count": 6}


def test_stats_rejects_repeated_dimension(gql):
    body = gql(
        """{ stats(groupBy: [SOURCE, SOURCE]) { count } }""",
        expect_errors=True,
    )
    assert "twice" in body["errors"][0]["message"]


def test_window_limits(gql):
    body = gql(
        """{ headlines(filter: {fromDate: "2020-01-01", toDate: "2026-12-01"}) { totalCount } }""",
        expect_errors=True,
    )
    assert "days" in body["errors"][0]["message"]


# ---- stories, images ---------------------------------------------------------------------


def test_stories(gql):
    data = gql(
        """{ stories(fromDate: "2026-12-01", toDate: "2026-12-01") {
               label sourceCount sources members { text similarity } } }"""
    )
    assert len(data["stories"]) == 1  # minSources defaults to 2
    story = data["stories"][0]
    assert story["sources"] == ["bbc", "wsj"]
    assert {m["text"] for m in story["members"]} == {
        "Markets fall as recession fears grow",
        "Fed holds rates steady",
    }


def test_headline_images(gql):
    data = gql(
        """query($f: HeadlineFilter) { headlines(filter: $f) { nodes { id images {
             altText width tags headlineMatch } } } }""",
        {"f": {**WINDOW, "sources": ["bbc"], "until": "2026-12-01T09:30:00-05:00"}},
    )
    images = {n["id"]: n["images"] for n in data["headlines"]["nodes"]}
    assert images["101"] == [
        {
            "altText": "Traders",
            "width": 640,
            "tags": {"topic": "finance", "mood": "tense"},
            "headlineMatch": pytest.approx(0.31),
        }
    ]
    assert images["102"] == []


# ---- guardrails --------------------------------------------------------------------------


def test_depth_limit(seeded_db):
    from fastapi.testclient import TestClient

    from headline_api.app import create_app
    from headline_api.config import Settings

    app = create_app(Settings(database_url=seeded_db, auth_disabled=True, max_query_depth=3))
    with TestClient(app) as c:
        body = c.post(
            "/graphql",
            json={"query": "{ frontPages { headlines { analysis { sentiment { label } } } } }"},
        ).json()
    assert "exceeds maximum operation depth" in body["errors"][0]["message"]


def test_internal_errors_are_masked(client, monkeypatch):
    from headline_api import queries
    from tests.conftest import TEST_KEY

    def boom(*_a, **_k):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(queries, "front_pages_query", boom)
    body = client.post(
        "/graphql", json={"query": "{ frontPages { capturedAt } }"}, headers={"x-api-key": TEST_KEY}
    ).json()
    assert "secret internals" not in str(body)
    assert body["errors"]


def test_reader_cannot_write(seeded_db):
    import psycopg

    with psycopg.connect(seeded_db) as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("DELETE FROM headlines")

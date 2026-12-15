-- A small, hand-checkable world for the integration tests.
--
-- Runs (New York time):  r1 2026-12-01 09:00   r2 2026-12-01 10:00   r3 2026-12-02 09:00
--                        r4 2026-12-01 09:30 (manual: excluded unless includeManualRuns)
--
-- Texts and their model sentiment (signed = P(positive) - P(negative)):
--   A "Markets fall as recession fears grow"  negative  signed -0.75
--   B "Scientists find cure"                  positive  signed +0.88
--   C "Storm hits Florida coast"              negative  signed -0.50
--   D "Fed holds rates steady"                neutral   signed +0.10
--   (one wsj headline in r3 is not linked to a text yet: no analysis)
--
-- Front pages (position: text):
--   bbc  r1: 1 A, 2 B     r2: 1 B, 2 A     r3: 1 C     r4 (manual): 1 A
--   wsj  r1: 1 D          r2: 1 D          r3: 1 D, 2 A, 3 (unlinked)

INSERT INTO sources (id, name, homepage_url, capture_method) VALUES
    ('bbc', 'BBC News', 'https://www.bbc.com/news', 'html'),
    ('wsj', 'The Wall Street Journal', 'https://www.wsj.com', 'rss');

INSERT INTO collection_runs (id, scheduled_at, run_date, run_hour, trigger) OVERRIDING SYSTEM VALUE VALUES
    (1, '2026-12-01 09:00-05', '2026-12-01', 9,  'scheduled'),
    (2, '2026-12-01 10:00-05', '2026-12-01', 10, 'scheduled'),
    (3, '2026-12-02 09:00-05', '2026-12-02', 9,  'scheduled'),
    (4, '2026-12-01 09:30-05', '2026-12-01', 9,  'manual');

INSERT INTO scrapes (id, run_id, source_id, fetched_at, capture_method, s3_key, final_url,
                     http_status, content_sha256, parser_version, headline_count, image_count)
OVERRIDING SYSTEM VALUE VALUES
    (11, 1, 'bbc', '2026-12-01 09:02-05', 'html', 'raw/bbc/1', 'https://www.bbc.com/news', 200, repeat('a', 64), 't', 2, 1),
    (12, 2, 'bbc', '2026-12-01 10:02-05', 'html', 'raw/bbc/2', 'https://www.bbc.com/news', 200, repeat('a', 64), 't', 2, 0),
    (13, 3, 'bbc', '2026-12-02 09:02-05', 'html', 'raw/bbc/3', 'https://www.bbc.com/news', 200, repeat('a', 64), 't', 1, 0),
    (14, 4, 'bbc', '2026-12-01 09:32-05', 'html', 'raw/bbc/4', 'https://www.bbc.com/news', 200, repeat('a', 64), 't', 1, 0),
    (21, 1, 'wsj', '2026-12-01 09:03-05', 'rss',  'raw/wsj/1', 'https://feeds.wsj.com',    200, repeat('b', 64), 't', 1, 0),
    (22, 2, 'wsj', '2026-12-01 10:03-05', 'rss',  'raw/wsj/2', 'https://feeds.wsj.com',    200, repeat('b', 64), 't', 1, 0),
    (23, 3, 'wsj', '2026-12-02 09:03-05', 'rss',  'raw/wsj/3', 'https://feeds.wsj.com',    200, repeat('b', 64), 't', 3, 0);

INSERT INTO headlines (id, scrape_id, position, text, article_url) OVERRIDING SYSTEM VALUE VALUES
    (101, 11, 1, 'Markets fall as recession fears grow', 'https://bbc.com/a'),
    (102, 11, 2, 'Scientists find cure', 'https://bbc.com/b'),
    (103, 12, 1, 'Scientists find cure', 'https://bbc.com/b'),
    (104, 12, 2, 'Markets fall as recession fears grow', 'https://bbc.com/a'),
    (105, 13, 1, 'Storm hits Florida coast', 'https://bbc.com/c'),
    (106, 14, 1, 'Markets fall as recession fears grow', 'https://bbc.com/a'),
    (201, 21, 1, 'Fed holds rates steady', 'https://wsj.com/d'),
    (202, 22, 1, 'Fed holds rates steady', 'https://wsj.com/d'),
    (203, 23, 1, 'Fed holds rates steady', 'https://wsj.com/d'),
    (204, 23, 2, 'Markets fall as recession fears grow', 'https://wsj.com/a'),
    (205, 23, 3, 'Breaking: something new', 'https://wsj.com/e');

INSERT INTO analysis.texts (id, digest, text) OVERRIDING SYSTEM VALUE VALUES
    (1, '\x01', 'Markets fall as recession fears grow'),
    (2, '\x02', 'Scientists find cure'),
    (3, '\x03', 'Storm hits Florida coast'),
    (4, '\x04', 'Fed holds rates steady');

INSERT INTO analysis.headline_texts (headline_id, text_id) VALUES
    (101, 1), (102, 2), (103, 2), (104, 1), (105, 3), (106, 1),
    (201, 4), (202, 4), (203, 4), (204, 1);

INSERT INTO analysis.text_status (text_id, analyzer_version) VALUES
    (1, 'test'), (2, 'test'), (3, 'test'), (4, 'test');

INSERT INTO analysis.model_scores (text_id, sentiment_label, sentiment_score, sentiment_scores,
                                   emotion_label, emotion_score, emotion_scores) VALUES
    (1, 'negative', 0.80, '{"negative": 0.80, "neutral": 0.15, "positive": 0.05}', 'fear', 0.7, '{"fear": 0.7, "neutral": 0.3}'),
    (2, 'positive', 0.90, '{"negative": 0.02, "neutral": 0.08, "positive": 0.90}', 'joy', 0.8, '{"joy": 0.8, "neutral": 0.2}'),
    (3, 'negative', 0.60, '{"negative": 0.60, "neutral": 0.30, "positive": 0.10}', 'fear', 0.5, '{"fear": 0.5, "sadness": 0.5}'),
    (4, 'neutral',  0.70, '{"negative": 0.10, "neutral": 0.70, "positive": 0.20}', 'neutral', 0.9, '{"neutral": 0.9}');

INSERT INTO analysis.lexicon_scores VALUES
    (1, -0.6, 0.0, 0.5, 0.5, -0.2, 0.3, -4, '{"fear": 1}', '{"economics": 1}');

INSERT INTO analysis.style_features VALUES
    (1, 36, 6, 9, 60.0, 7.5, false, false, false, false, false, 0, 0, 0.1);

INSERT INTO analysis.topics (text_id, topic, score) VALUES
    (1, 'economy', 0.7), (2, 'health', 0.6), (4, 'economy', 0.5);

INSERT INTO analysis.entities (text_id, ordinal, entity, label, start_char, end_char) VALUES
    (3, 1, 'Florida', 'GPE', 16, 23),
    (4, 1, 'Fed', 'ORG', 0, 3);

INSERT INTO analysis.keyphrases (text_id, rank, phrase, score) VALUES
    (1, 1, 'recession fears', 0.02);

-- One stored image next to headline 101 (A on bbc r1).
INSERT INTO image_assets (id, sha256, s3_key, content_type, format, width, height, byte_size)
OVERRIDING SYSTEM VALUE VALUES (1, repeat('c', 64), 'images/cc/x.jpg', 'image/jpeg', 'JPEG', 640, 360, 1000);
INSERT INTO images (scrape_id, position, image_url, alt_text, headline_id)
VALUES (11, 1, 'https://img.bbc.com/a.jpg', 'Traders', 101);
INSERT INTO image_downloads (image_url, status, asset_id) VALUES ('https://img.bbc.com/a.jpg', 'stored', 1)
ON CONFLICT (image_url) DO UPDATE SET status = 'stored', asset_id = 1;
INSERT INTO analysis.image_features VALUES
    (1, 0.4, 0.2, 0.3, 0.5, 0.1, false, '[]', 0, 1, 0.1, 'neutral');
INSERT INTO analysis.image_tags (asset_id, kind, tag, score) VALUES
    (1, 'topic', 'finance', 0.4), (1, 'topic', 'weather', 0.1), (1, 'mood', 'tense', 0.3);
INSERT INTO analysis.image_text_match (asset_id, text_id, similarity) VALUES (1, 1, 0.31);

INSERT INTO analysis.stories (id, story_date, label, representative_text_id, member_count,
                              source_count, sources) OVERRIDING SYSTEM VALUE VALUES
    (1, '2026-12-01', 'Markets fall as recession fears grow', 1, 2, 2, '{bbc,wsj}'),
    (2, '2026-12-01', 'Scientists find cure', 2, 1, 1, '{bbc}');
INSERT INTO analysis.story_members (story_id, text_id, similarity) VALUES
    (1, 1, 0.95), (1, 4, 0.61), (2, 2, 1.0);

# 0002: What "average" means, and why there are no rollup tables yet

**Status:** accepted

**Decisions.**
1. **Default weighting is per appearance.** A headline counts once per hourly capture it
   appeared in, so long-running leads weigh more: "what readers saw". `DISTINCT` gives "what
   the paper wrote", where each text counts once per bucket (its metrics averaged over its
   appearances in that bucket first).
2. **The default sentiment number is the transformer model's P(positive) − P(negative)**, in
   −1..+1. The lexicon scores (VADER, TextBlob, AFINN) are available as separate metrics.
3. **Unscored headlines** are counted (`count`) but excluded from averages; `analyzed` says
   how many were included.
4. **Manual runs are excluded by default**, because they duplicate scheduled captures and would
   double-weight that hour.
5. **No rollup tables yet.** `stats` aggregates the raw tables. At roughly 300 appearances per
   hour, a year is about 2.6 million rows, and indexed `GROUP BY` queries on that are fine for
   one user. If p95 latency of `stats` passes about 2 s, add daily per-(source, text) rollups in
   an `api` schema, refreshed by a scheduled Lambda, and route `DAY`/`WEEK`/`MONTH` queries
   with no hour-level filter to them.

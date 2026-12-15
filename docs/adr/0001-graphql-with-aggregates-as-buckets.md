# 0001: GraphQL, with aggregates as grouped "buckets"

**Status:** accepted

**Context.** The frontend's questions are open-ended: one paper at 9am; sentiment per paper per
week; top-25 headlines only; emotions by topic. A REST endpoint per question would never keep
up. GraphQL lets the client choose the fields, but it has no built-in notion of aggregation.

**Decision.** Use Strawberry on FastAPI. Model aggregates as one `stats` field that takes the
same `filter` as the lists, plus `groupBy` (a list of dimensions), `metrics`, `weighting`
and `order`, and returns one bucket per group. Averages are computed in SQL (`GROUP BY`), never
in Python over fetched rows. The SQL is built only from whitelisted fragments
(`DIMENSIONS`, `METRICS`) and bound parameters.

**Consequences.**
- Any combination of filter × dimensions × metrics is one query, with no new code per question.
- The meaning of "average" has to be explicit, hence `weighting` (ADR 0002 records the defaults).
- The client can ask for expensive things. Time-window caps, bucket caps, depth, token and
  alias limits, a statement timeout and API Gateway throttling bound that.

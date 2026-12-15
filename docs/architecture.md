# Architecture

```
 browser / frontend ──HTTPS──▶ API Gateway (HTTP API) ──▶ Lambda "headline-api-api"
   x-api-key header            throttling, access logs      FastAPI + Strawberry (Mangum)
                                                                 │  IAM auth token, TLS verify-full
                                                                 ▼
                       collector's VPC, private subnets ─▶ RDS PostgreSQL "headlines"
                                                               public.*   (collector)
                                                               analysis.* (analyzer)
                                                               api.schema_migrations (this repo)
```

**What this project owns:** the Lambda (and two migration Lambdas), the API Gateway, its own
security group and one ingress rule on the database's, an SSM parameter holding the API key,
two alarms, and the `api_reader` database role. Everything else (VPC, database, alert topic,
kill switch) belongs to the collector. The API looks those up by name.

**Request path:**
1. API Gateway applies the rate limit and forwards the request to the Lambda.
2. The app checks `x-api-key`: SHA-256 of the presented key, compared in constant time with the
   configured digests.
3. Strawberry validates the query against the guardrails: depth, size, aliases.
4. Each top-level field builds **one** parameterised SQL statement (`queries.py`). Nested
   fields such as `analysis`, `topics` and `images` are batched per request by DataLoaders,
   so a page of 100 headlines with analysis is a handful of queries, not hundreds.
5. Results go back as JSON. Errors from the client's own query (a bad window, an unknown
   field) are shown. Anything else is masked as "Unexpected error." and logged.

**Connection handling:** one connection per warm Lambda, opened lazily, reused across
requests, and reopened if it breaks. The `api_reader` role has `default_transaction_read_only`,
`statement_timeout = 10s` and `idle_in_transaction_session_timeout` set on the role itself, so
these hold even if the code were wrong. The API Gateway burst limit (20) caps concurrent
Lambdas, and so database connections, well below what the db.t4g.micro allows.

**Aggregates:** `stats` runs `GROUP BY` directly on the raw tables. At this project's size
(tens of thousands of appearances a month) a year-long `stats` query should take around a
second. If it ever gets slow, ADR 0002 describes the planned rollup tables.

**Migrations:** like the analyzer, two Lambdas. `migrate` (outside the VPC) reads the RDS
master secret, and `migrate_runner` (inside the VPC) applies `migrations/*.sql`, tracked in
`api.schema_migrations`. CI invokes them after every apply.

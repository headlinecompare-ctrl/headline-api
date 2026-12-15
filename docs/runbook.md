# Runbook

## Alarms

**`headline-api-5xx`**: the API returned server errors for 15 minutes.
1. Check **CloudWatch → Log groups → `/aws/lambda/headline-api-api`** for errors.
2. Common causes:
   - **The database is stopped.** The kill switch stops it, and so does AWS's 7-day auto-stop
     restart cycle. Check RDS → `headline-collector`.
   - **The kill switch is on.** The Lambda's concurrency is 0, so every request fails. See
     the collector runbook, "Kill switch".
   - **A migration didn't run.** The error log shows `role "api_reader" does not exist` or
     `permission denied`. Re-run the deploy, or invoke `headline-api-migrate` by hand.

**`headline-api-lambda-errors`**: the API Lambda crashed or timed out (over 29 s). A
GraphQL error is not a crash, so this means a real failure. Use the same logs as above.

## Common questions

**A client gets 401.** The `x-api-key` header is missing or wrong. Read the current key:
`aws ssm get-parameter --with-decryption --name /headline-api/api-key --query Parameter.Value --output text`

**A client gets 429.** It's sending more than 10 requests/second. Raise
`throttle_rate_per_second` in `infra/envs/prod/variables.tf` if that's legitimate.

**"The time window is limited to N days."** Narrow the filter, or use `stats` for long ranges.
The limits live in `src/headline_api/config.py` and can be raised with Lambda environment
variables (`MAX_LIST_RANGE_DAYS`, `MAX_STATS_RANGE_DAYS`, `MAX_PAGE_SIZE`).

**"canceling statement due to statement timeout"** (shown masked as "Unexpected error.").
A query ran over 10 s. Narrow it; if it's a common query, look at ADR 0002 (rollups).

## Rotate the API key

```bash
cd infra/envs/prod
terraform init -backend-config="bucket=<TF_STATE_BUCKET>"
terraform apply -replace=module.api.random_password.api_key
```
The old key stops working as soon as the apply finishes. For a swap with no downtime, first
add the new key's SHA-256 to `extra_api_key_sha256s`, update clients, then replace.

## Local queries against production

Use the collector's database tunnel (collector runbook, "Querying the database from your
computer"), then `DATABASE_URL=postgresql://collector_readonly@localhost:5432/headlines?sslmode=require`
with an IAM token as the password, and `make serve`.

# 0003: A single hashed API key, checked by the app

**Status:** accepted

**Context.** The API is for the owner's frontend and exploration, not the public. API
Gateway's HTTP APIs have no built-in API keys (REST APIs do, at higher cost and complexity).
Cognito or JWT login is more than one user needs.

**Decision.** Terraform generates a random 40-character key and stores it in SSM Parameter Store
(SecureString). The Lambda is given only `sha256(key)` (environment variable `API_KEY_SHA256S`,
comma-separated so a second key can be accepted during rotation). The app compares digests in
constant time and fails closed if none are configured. `/health` and the GraphiQL page (a GET
without a query) need no key; executing any query does.

**Consequences.**
- A leaked Lambda configuration does not leak the key.
- A key embedded in a public web page is public. For a public site: either proxy through
  the site's own backend, or add a public mode, meaning a separate route with stricter limits and
  no key. That's a later decision.

# ADR-0005: In-process token-bucket rate limiting

**Status:** accepted · **Date:** 2026-12-16

## Context
One client must not be able to exhaust the service (NFR4). Clients are identified by API key (ADR-0004). Unauthenticated traffic can only be identified by its source IP.

## Decision
- **Token bucket**, per process, in ~60 lines (`security/rate_limit.py`). A bucket holds up to `per_minute` tokens (the burst) and refills at `per_minute / 60` per second. A request spends one token; a refused request spends none.
- **Buckets:**
  - **valid key:** one bucket per **(key id, scope)**, so heavy reading can't starve a gateway's ingestion. Defaults: `read` 600/min, `ingest` 300/min (a batch of 500 readings counts as one request). The budget is spent **before** the scope check, so a key's 403s are limited too; methods without a scope are charged to its read budget.
  - **failed authentication:** one bucket per **client IP** (default 60/min). Varying the bad key doesn't escape it, and a valid key is never blocked by bad keys from the same IP.
  - **health probes:** not limited. `/readyz` instead reuses its result for 1 s and runs at most one probe at a time, so a flood can't drain the database pool (`/healthz` touches nothing).
- **Enforced in the API-key middleware,** the one place that knows who the caller is, before routing and before the body is read.
- **429 `application/problem+json`** (`urn:weather-api:problem:rate-limited`) with **`Retry-After`** in whole seconds until one token is available.
- **Two tables:**
  - **key buckets:** unbounded, because they're finite (configured keys × 2 scopes) and must never be evicted; eviction would hand a throttled key a fresh burst.
  - **IP buckets:** bounded at 10,000, evicting the least recently used in O(1). An attacker with more than 10,000 addresses can reset their own IP buckets, but that buys only more 401s and never affects key budgets.
- **Configurable** through `WEATHER_RATE_LIMIT_*` settings; `WEATHER_RATE_LIMIT_ENABLED=false` turns it off.

## Why not a library (`slowapi` / `limits`)
- **Supply chain:** each dependency is attack surface to justify. `slowapi` pulls in `limits` and would add two packages for one data structure.
- **Fit:**
  - `slowapi` keys on the request inside route decorators; we need to limit in middleware, before routing and body parsing, with keys only the auth layer knows.
  - Its 429 is not our RFC 9457 problem format.
- **Testability:** an injectable clock makes the behaviour fully testable without sleeping.

A library becomes worth it once storage moves out of process (below), because `limits` has tested Redis backends.

## Consequences and limits
- **Per process.** With N instances, the effective limit is N × the configured value, and a client's budget depends on which instance the load balancer picks. For a real deployment, either:
  - enforce limits at the edge (AWS API Gateway usage plans, or AWS WAF rate-based rules), or
  - move the buckets to a shared store: Redis with an atomic Lua script, or `limits`' Redis storage.

  The middleware interface (`limiter.hit(key, per_minute=…)`) stays the same.
- **Behind a load balancer, trust its forwarding header.** uvicorn only trusts `X-Forwarded-For` from the addresses in `--forwarded-allow-ips` (127.0.0.1 in the image). Behind an ALB that must be set to the ALB's subnet. Otherwise every unauthenticated client appears as the ALB's IP and shares one failed-auth bucket. Valid keys are unaffected, because they're limited per key.
- **No client address** (e.g. a Unix-socket proxy that sets no `client`): failed authentications share one `ip:unknown` bucket. The only effect is that callers who are failing auth anyway get 429 instead of 401. Valid keys are unaffected.
- **Restarts reset the budgets.** That's acceptable for a protective limit, but wrong for billing-grade quotas.
- **A request is a request:** a 500-item batch costs the same as a single reading. The body-size cap (256 KiB) and batch cap (500) bound the cost of each one.

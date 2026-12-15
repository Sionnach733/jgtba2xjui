# ADR-0004: Scoped API keys for authentication

**Status:** accepted · **Date:** 2026-12-15

## Context
Every `/api/v1` endpoint reads or writes sensor data and must be restricted (NFR4). Clients are machines: sensor gateways that ingest, and dashboards or analysts that read. The brief scopes this as a proof of concept.

## Decision
- **Static API keys** in the `X-API-Key` header, each with an id and a set of **scopes**: `ingest`, `read`.
- **Only SHA-256 hashes are configured** (`WEATHER_API_KEYS=key_id:sha256hex:scopes,...`). Plaintext keys exist only on the client. `make api-key` mints a 256-bit key and prints its config entry.
- **Verification:** hash the presented key, compare against **every** configured hash with `hmac.compare_digest` without stopping at the first match, and drop oversized inputs before hashing.
- **One enforcement point:** a dependency on the `/api/v1` parent router. The required scope comes from the HTTP method (`GET`/`HEAD` → `read`; `POST`/`PUT`/`PATCH`/`DELETE` → `ingest`; anything else → 403). A test sends an unauthenticated request to every documented `/api/v1` operation and expects 401.
- **Responses:** missing or invalid key → 401 with an identical body and `WWW-Authenticate`, so callers can't tell "no such key" from "no key". A valid key without the scope → 403. Auth runs before body validation, so unauthenticated callers learn nothing about the schema.
- **Fail closed:** with no keys configured, every `/api/v1` request is refused.

## Why SHA-256 and not bcrypt/argon2
Password hashes are slow on purpose, to resist guessing low-entropy secrets. These keys are 32 random bytes, so guessing is infeasible regardless of hash speed. A slow hash on every request would instead hand attackers a cheap CPU-exhaustion lever. The same reasoning is used by GitHub and Stripe-style token systems.

## Why not OAuth2 / JWT
- They need an authorisation server (Cognito, Auth0, Keycloak) or key-signing infrastructure: heavy for a PoC with machine clients.
- JWTs are hard to revoke before they expire. A removed API key stops working on the next restart.
- The scope model carries over directly: an OAuth2 client-credentials token with `ingest`/`read` scopes would replace the key check in `authorize()`, with no change to routes.

## Rotation
Several keys can be active at once. To rotate: mint a new key (`make api-key`), add its entry alongside the old one, deploy, move clients over, then remove the old entry. Keys are per client (`key_id`), so one client can be revoked without affecting others.

## Consequences and limits
- Key changes need a restart: configuration is read at startup. In production the entries would come from a secrets manager (AWS Secrets Manager or SSM), with a reload or rolling restart.
- No per-key rate limits yet (#13), and no expiry dates: possible extensions to the entry format.
- Keys sent over plain HTTP could be intercepted; TLS terminates at the load balancer in any real deployment.

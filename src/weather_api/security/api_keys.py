"""API keys: generation, configuration parsing and constant-time verification.

Configuration (``WEATHER_API_KEYS``) is a comma-separated list of
``key_id:sha256hex:scopes`` entries, scopes joined with ``+``, for example::

    gateway:9f86d0...0a08:ingest,dashboard:2c26b4...7ae:read

Only SHA-256 hashes are configured, never plaintext keys. SHA-256 (not bcrypt/argon2) is
deliberate: keys are 256-bit random values, so there is nothing to brute-force, and a slow
hash on every request would be a denial-of-service lever. See docs/adr/0004-api-key-auth.md.

Run ``python -m weather_api.security.api_keys --id NAME --scopes ingest,read`` to mint a key.
"""

import argparse
import hashlib
import hmac
import re
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

API_KEY_HEADER = "X-API-Key"
KEY_PREFIX = "wxk_"  # recognisable in logs, diffs and secret scanners
KEY_RANDOM_BYTES = 32
# Generated keys are ~47 chars; anything far longer is not one of ours, so skip hashing it.
MAX_PRESENTED_KEY_LEN = 256

_KEY_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
_PARTS_PER_ENTRY = 3


class Scope(StrEnum):
    INGEST = "ingest"
    READ = "read"


@dataclass(frozen=True, slots=True)
class ApiKey:
    key_id: str
    digest: bytes  # SHA-256 of the key
    scopes: frozenset[Scope]

    def __repr__(self) -> str:  # never print the digest
        scopes = "+".join(sorted(self.scopes))
        return f"ApiKey(key_id={self.key_id!r}, scopes={scopes!r})"


def generate_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(KEY_RANDOM_BYTES)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _parse_scopes(raw: str, position: int) -> frozenset[Scope]:
    names = [s.strip() for s in raw.split("+") if s.strip()]
    if not names:
        msg = f"API key entry {position}: at least one scope is required"
        raise ValueError(msg)
    valid = {s.value for s in Scope}
    unknown = sorted(set(names) - valid)
    if unknown:
        msg = f"API key entry {position}: unknown scope(s) {unknown}; allowed: {sorted(valid)}"
        raise ValueError(msg)
    return frozenset(Scope(n) for n in names)


def _parse_entry(entry: str, position: int) -> ApiKey:
    parts = entry.split(":")
    if len(parts) != _PARTS_PER_ENTRY:
        msg = f"API key entry {position}: expected key_id:sha256hex:scopes"
        raise ValueError(msg)
    key_id, digest_hex, scopes = (p.strip() for p in parts)
    if not _KEY_ID_RE.fullmatch(key_id):
        msg = f"API key entry {position}: key_id must be 1-64 of [A-Za-z0-9_-]"
        raise ValueError(msg)
    digest_hex = digest_hex.lower()
    if not _SHA256_HEX_RE.fullmatch(digest_hex):
        msg = f"API key entry {position}: hash must be 64 hex characters (SHA-256)"
        raise ValueError(msg)
    return ApiKey(key_id, bytes.fromhex(digest_hex), _parse_scopes(scopes, position))


def parse_api_keys(raw: str) -> tuple[ApiKey, ...]:
    """Parse ``WEATHER_API_KEYS``. Error messages give the entry position, never its content."""
    entries = [e for e in (part.strip() for part in raw.split(",")) if e]
    keys = tuple(_parse_entry(e, i) for i, e in enumerate(entries, start=1))
    seen_ids: set[str] = set()
    seen_digests: set[bytes] = set()
    for position, key in enumerate(keys, start=1):
        if key.key_id in seen_ids:
            msg = f"API key entry {position}: duplicate key_id"
            raise ValueError(msg)
        if key.digest in seen_digests:
            msg = f"API key entry {position}: duplicate key hash"
            raise ValueError(msg)
        seen_ids.add(key.key_id)
        seen_digests.add(key.digest)
    return keys


def verify_api_key(presented: str, keys: Sequence[ApiKey]) -> ApiKey | None:
    """Return the matching key, or None.

    Compares against every configured key with ``hmac.compare_digest`` and no early exit, so
    response time doesn't depend on which key (if any) matched.
    """
    if not presented or len(presented) > MAX_PRESENTED_KEY_LEN:
        return None
    digest = hashlib.sha256(presented.encode("utf-8")).digest()
    match: ApiKey | None = None
    for key in keys:
        if hmac.compare_digest(digest, key.digest):
            match = key
    return match


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate an API key and its config entry.")
    parser.add_argument("--id", required=True, help="key id, e.g. 'gateway' (shown in logs)")
    parser.add_argument("--scopes", required=True, help="comma-separated: ingest,read")
    args = parser.parse_args(argv)

    scopes = args.scopes.replace(",", "+")
    key = generate_api_key()
    entry = f"{args.id}:{hash_api_key(key)}:{scopes}"
    try:
        parse_api_keys(entry)
    except ValueError as exc:
        parser.error(str(exc))  # exits with status 2

    out = sys.stdout
    out.write(f"API key = {key}\n")
    out.write(f"WEATHER_API_KEYS entry = {entry}\n")
    out.write("Give the key to the client once; store only the entry in configuration.\n")


if __name__ == "__main__":  # pragma: no cover
    main()

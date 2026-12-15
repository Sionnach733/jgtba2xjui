"""API key generation, configuration parsing and verification (pure functions)."""

import hashlib
import io
from contextlib import redirect_stdout

import pytest
from pydantic import SecretStr, ValidationError

from weather_api.config import Settings
from weather_api.security.api_keys import (
    KEY_PREFIX,
    MAX_PRESENTED_KEY_LEN,
    ApiKey,
    Scope,
    generate_api_key,
    hash_api_key,
    main,
    parse_api_keys,
    verify_api_key,
)

DB = SecretStr("postgresql+asyncpg://u@h/d")


def _entry(key_id: str, key: str, scopes: str) -> str:
    return f"{key_id}:{hash_api_key(key)}:{scopes}"


def test_generated_keys_are_prefixed_long_and_unique() -> None:
    keys = {generate_api_key() for _ in range(50)}

    assert len(keys) == 50
    for key in keys:
        assert key.startswith(KEY_PREFIX)
        assert len(key) >= 40  # 32 random bytes, base64url


def test_hash_is_sha256_hex() -> None:
    assert hash_api_key("abc") == hashlib.sha256(b"abc").hexdigest()


def test_parse_multiple_entries() -> None:
    raw = f" {_entry('gw', 'k1', 'ingest')} , {_entry('dash', 'k2', 'read+ingest')} "

    keys = parse_api_keys(raw)

    assert [(k.key_id, k.scopes) for k in keys] == [
        ("gw", frozenset({Scope.INGEST})),
        ("dash", frozenset({Scope.INGEST, Scope.READ})),
    ]


def test_parse_empty_config_means_no_keys() -> None:
    assert parse_api_keys("") == ()
    assert parse_api_keys("  ") == ()


def test_parse_accepts_uppercase_hex() -> None:
    (key,) = parse_api_keys(f"gw:{hash_api_key('k').upper()}:read")

    assert verify_api_key("k", (key,)) == key


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("gw:abc", "expected key_id:sha256hex:scopes"),
        ("gw:abc:read:extra", "expected key_id:sha256hex:scopes"),
        (f"bad id:{'a' * 64}:read", "key_id"),
        (f"gw:{'a' * 63}:read", "64 hex"),
        (f"gw:{'g' * 64}:read", "64 hex"),
        (f"gw:{'a' * 64}:", "scope"),
        (f"gw:{'a' * 64}:admin", "unknown scope"),
        (f"gw:{'a' * 64}:read,gw:{'b' * 64}:read", "duplicate key_id"),
        (f"gw:{'a' * 64}:read,dash:{'a' * 64}:read", "duplicate key hash"),
    ],
)
def test_parse_rejects_malformed_entries(raw: str, reason: str) -> None:
    with pytest.raises(ValueError, match=reason) as excinfo:
        parse_api_keys(raw)
    # Errors name the entry position, never echo the configured hash.
    assert "a" * 64 not in str(excinfo.value)
    assert "entry 1" in str(excinfo.value) or "entry 2" in str(excinfo.value)


def test_settings_reject_malformed_keys_at_startup_without_echo() -> None:
    raw = f"gw:{'c' * 64}:superuser"

    with pytest.raises(ValidationError) as excinfo:
        Settings(database_url=DB, api_keys=SecretStr(raw))

    assert "c" * 64 not in str(excinfo.value)


def test_settings_default_to_no_keys() -> None:
    # Fail closed: with nothing configured, every protected request is refused.
    assert parse_api_keys(Settings(database_url=DB).api_keys.get_secret_value()) == ()


def test_verify_matches_the_right_key() -> None:
    keys = parse_api_keys(",".join([_entry("a", "key-a", "read"), _entry("b", "key-b", "ingest")]))

    matched = verify_api_key("key-b", keys)

    assert isinstance(matched, ApiKey)
    assert matched.key_id == "b"


@pytest.mark.parametrize(
    "presented", ["", "key-c", "key-a ", "KEY-A", "x" * (MAX_PRESENTED_KEY_LEN + 1)]
)
def test_verify_rejects_unknown_keys(presented: str) -> None:
    keys = parse_api_keys(_entry("a", "key-a", "read"))

    assert verify_api_key(presented, keys) is None


def test_verify_with_no_configured_keys() -> None:
    assert verify_api_key("anything", ()) is None


def test_keygen_cli_prints_a_working_entry(capsys: pytest.CaptureFixture[str]) -> None:
    out = io.StringIO()
    with redirect_stdout(out):
        main(["--id", "gateway", "--scopes", "ingest,read"])

    lines = {
        name.strip(): value.strip()
        for name, value in (
            line.split("=", 1) for line in out.getvalue().splitlines() if "=" in line
        )
    }
    key, entry = lines["API key"], lines["WEATHER_API_KEYS entry"]
    (parsed,) = parse_api_keys(entry)
    assert parsed.key_id == "gateway"
    assert parsed.scopes == frozenset({Scope.INGEST, Scope.READ})
    assert verify_api_key(key, (parsed,)) == parsed


@pytest.mark.parametrize(
    "args", [["--id", "bad id", "--scopes", "read"], ["--id", "gw", "--scopes", "root"]]
)
def test_keygen_cli_rejects_bad_input(args: list[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(args)

    assert excinfo.value.code != 0


@pytest.mark.parametrize(
    ("env", "value", "secret_part"),
    [
        ("WEATHER_API_KEYS", "gw:" + "d" * 64 + ":superuser", "d" * 16),  # pydantic truncates
        ("WEATHER_DATABASE_URL", "postgresql://user:hunter2-pw@db/weather", "hunter2-pw"),
    ],
)
def test_startup_errors_from_environment_do_not_echo_values(
    monkeypatch: pytest.MonkeyPatch, env: str, value: str, secret_part: str
) -> None:
    monkeypatch.setenv("WEATHER_DATABASE_URL", "postgresql+asyncpg://u@h/d")
    monkeypatch.setenv(env, value)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)

    assert secret_part not in str(excinfo.value)

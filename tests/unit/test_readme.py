"""The README stays true to the code (issue #18): routes, dependencies and links are checked."""

import re
import tomllib
from pathlib import Path

import pytest

from weather_api.config import Settings
from weather_api.main import create_app

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text()


def _section(title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", README, re.S | re.M)
    assert match, f"README has no '## {title}' section"
    return match.group(1)


def _api_table_rows() -> set[tuple[str, str]]:
    rows = set()
    for method, paths in re.findall(r"^\| `(GET|POST|PUT|PATCH|DELETE)` \| (.+?) \|", README, re.M):
        for path in re.findall(r"`(/[^`]*)`", paths):
            rows.add((method, path))
    return rows


def test_api_table_lists_exactly_the_routes_the_app_serves(settings: Settings) -> None:
    app = create_app(settings)
    served = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }

    assert _api_table_rows() == served


def test_every_runtime_dependency_is_justified() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    names = {
        re.split(r"[\[<>=~!; ]", spec, maxsplit=1)[0]
        for spec in pyproject["project"]["dependencies"]
    }
    table = _section("Dependencies")

    for name in names:
        row = re.search(rf"^\| `{re.escape(name)}` \|[^|]*\| *(\S[^|]*)\|", table, re.M)
        assert row, f"{name} has no row with a justification in the Dependencies table"


@pytest.mark.parametrize(
    "target",
    sorted({t for t in re.findall(r"\]\(([^)#\s]+)", README) if "://" not in t}),
)
def test_relative_links_resolve(target: str) -> None:
    assert (ROOT / target).exists(), target


def test_no_placeholder_sections_remain() -> None:
    assert "To be completed" not in README
    assert _section("Not done / next steps").strip()
    assert _section("Assumptions").strip()

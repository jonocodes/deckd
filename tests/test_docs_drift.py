"""Drift guards: facts the docs name must exist in the code.

Docs should point at code rather than copy it. Where they do name a code
fact (a metric, an endpoint, a recipe, an env var), these tests fail when
the code stops having it. ADRs and research notes are point-in-time records
and are left out.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path

import pytest

from conftest import DECKS_DIR, make_test_server

from deckd.diagnostics import Metrics

REPO_ROOT = Path(__file__).resolve().parents[1]

_ROOT_DOCS = ["README.md", "CONTEXT.md", "CONTRIBUTING.md", "AGENTS.md"]
LIVE_DOCS = [
    *(REPO_ROOT / name for name in _ROOT_DOCS if (REPO_ROOT / name).exists()),
    *sorted((REPO_ROOT / "docs").glob("*.md")),
    *sorted((REPO_ROOT / "docs" / "agents").glob("*.md")),
]

CODE_DIRS = ["daemon", "client/src", "client/e2e", "scripts", "nix", "packaging", ".github", "tests"]
CODE_FILES = ["Justfile", "client/vite.config.ts", "client/playwright.config.ts", "flake.nix"]


def _doc_ids(docs: list[Path]) -> list[str]:
    return [str(d.relative_to(REPO_ROOT)) for d in docs]


def _code_text() -> str:
    chunks: list[str] = []
    for rel in CODE_DIRS:
        for path in (REPO_ROOT / rel).rglob("*"):
            if path.is_file() and "node_modules" not in path.parts:
                try:
                    chunks.append(path.read_text())
                except (UnicodeDecodeError, OSError):
                    pass
    for rel in CODE_FILES:
        path = REPO_ROOT / rel
        if path.exists():
            chunks.append(path.read_text())
    return "\n".join(chunks)


@functools.cache
def _routes() -> set[tuple[str, str]]:
    server, *_ = make_test_server(decks_dir=DECKS_DIR)
    return {
        (route.method, _normalize_path(route.resource.canonical))
        for route in server.app.router.routes()
    }


def _normalize_path(path: str) -> str:
    return re.sub(r"\{[^}]*\}|<[^>]*>", "*", path.rstrip("`.,;:)"))


def _recipes() -> set[str]:
    justfile = (REPO_ROOT / "Justfile").read_text()
    return set(re.findall(r"^@?([a-z][a-z0-9-]*)(?:\s[^:]*)?:(?!=)", justfile, re.MULTILINE))


@pytest.mark.parametrize("doc", LIVE_DOCS, ids=_doc_ids(LIVE_DOCS))
def test_metric_names_exist(doc: Path) -> None:
    rendered = set(re.findall(r"^# TYPE (\S+)", Metrics().render(), re.MULTILINE))
    unknown = sorted(
        name
        for name in set(re.findall(r"\bdeckd_[a-z_]+", doc.read_text()))
        if not any(metric.startswith(name) for metric in rendered)
    )
    assert not unknown, f"{doc.name} names metrics /metrics doesn't emit: {unknown}"


@pytest.mark.parametrize("doc", LIVE_DOCS, ids=_doc_ids(LIVE_DOCS))
def test_endpoints_exist(doc: Path) -> None:
    routes = _routes()
    unknown = sorted(
        f"{method} {path}"
        for method, path in re.findall(r"\b(GET|POST|PUT|DELETE) +`?(/[\w/{}<>.-]*)", doc.read_text())
        if (method, _normalize_path(path)) not in routes
    )
    assert not unknown, f"{doc.name} names endpoints server.py doesn't route: {unknown}"


@pytest.mark.parametrize("doc", LIVE_DOCS, ids=_doc_ids(LIVE_DOCS))
def test_just_recipes_exist(doc: Path) -> None:
    recipes = _recipes()
    unknown = sorted(
        name for name in set(re.findall(r"`just ([a-z][a-z0-9-]*)", doc.read_text())) if name not in recipes
    )
    assert not unknown, f"{doc.name} names `just` recipes the Justfile lacks: {unknown}"


def test_env_vars_exist() -> None:
    code = _code_text()
    unknown = sorted(
        f"{name} ({doc.relative_to(REPO_ROOT)})"
        for doc in LIVE_DOCS
        for name in set(re.findall(r"\bDECKD_[A-Z0-9_]*[A-Z0-9]", doc.read_text()))
        if name not in code
    )
    assert not unknown, f"Docs name env vars no code reads: {unknown}"

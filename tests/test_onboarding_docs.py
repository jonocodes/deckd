"""Verify links in every repo doc resolve to existing files and headings."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
DOCS_DIR = REPO_ROOT / "docs"

DOCS_TO_CHECK = sorted(
    [
        *REPO_ROOT.glob("*.md"),
        *DOCS_DIR.rglob("*.md"),
    ]
)

MARKDOWN_LINK = re.compile(r"\]\(([^)]+)\)")


def _resolve(target: str, source_dir: Path) -> Path | None:
    """Resolve a markdown link target relative to its source doc's directory."""
    if "://" in target or target.startswith("mailto:"):
        return None
    if target.startswith("/"):
        resolved = REPO_ROOT / target.lstrip("/")
    else:
        resolved = (source_dir / target).resolve()

    if target.count("#") == 1:
        anchor = target.split("#", 1)[1]
        resolved = (source_dir / target.split("#", 1)[0]).resolve()
    else:
        anchor = None

    if not resolved.exists():
        return resolved

    if anchor is not None and resolved.suffix == ".md":
        try:
            text = resolved.read_text()
        except OSError:
            return resolved
        headings = re.findall(r"^#+\s+(.*)$", text, re.MULTILINE)
        if anchor.lower() not in {_slugify(h) for h in headings}:
            return resolved
    return None


def _slugify(heading: str) -> str:
    """Slugify a markdown heading the way GitHub generates anchors:
    lowercase, drop punctuation (keep word chars, spaces, hyphens), then
    turn runs of whitespace into single hyphens. E.g.
    ``Verification state (repo extension)`` -> ``verification-state-repo-extension``.
    """
    slug = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"\s+", "-", slug)
    return slug


DOC_IDS = [str(d.relative_to(REPO_ROOT)) for d in DOCS_TO_CHECK]


@pytest.mark.parametrize("doc_path", DOCS_TO_CHECK, ids=DOC_IDS)
def test_doc_exists(doc_path: Path) -> None:
    assert doc_path.exists(), f"{doc_path.relative_to(REPO_ROOT)} must exist"


@pytest.mark.parametrize("doc_path", DOCS_TO_CHECK, ids=DOC_IDS)
def test_links_resolve(doc_path: Path) -> None:
    if not doc_path.exists():
        pytest.skip(f"{doc_path.relative_to(REPO_ROOT)} does not exist")
    source_dir = doc_path.parent
    text = doc_path.read_text()
    broken: list[str] = []
    for match in MARKDOWN_LINK.finditer(text):
        target = match.group(1)
        missing = _resolve(target, source_dir)
        if missing is not None:
            broken.append(f"  {target!r} -> {missing.relative_to(REPO_ROOT)} not found")
    assert not broken, (
        f"Broken links in {doc_path.relative_to(REPO_ROOT)}:\n" + "\n".join(broken)
    )

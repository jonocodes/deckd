"""Ratchet on history in code comments: issue numbers and "Stage N" notes.

Issue and PR history belongs in git and the tracker, not in comments.
The baseline file pins today's count per file. A file may only go down,
and when it does the baseline must be lowered too, so the gain sticks.

    python scripts/check_comments.py            # check (exit 1 on drift)
    python scripts/check_comments.py --update   # rewrite the baseline
"""
from __future__ import annotations

import ast
import io
import json
import re
import sys
import tokenize
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = REPO_ROOT / "scripts" / "comment_history_baseline.json"

SCAN = ["daemon", "tests", "scripts", "client/src", "client/e2e", "Justfile", ".github/workflows"]
SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".css", ".sh", ".yml", ".yaml"}
SKIP = {"client/src/protocol.generated.ts"}

HISTORY = re.compile(
    r"(?<![\w&/])#\d{1,4}(?![\w])"  # #123
    r"|\bissues? #?\d+"
    r"|\b(?:stage|slice|phase) \d+\b"
    r"|\bAC ?#?\d+\b"
    r"|\bacceptance criteri(?:on|a) \d",
    re.IGNORECASE,
)

_C_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_HASH_COMMENT = re.compile(r"(?:^|\s)#[^\n]*")


def _python_comments(source: str) -> list[str]:
    out: list[str] = []
    try:
        out += [t.string for t in tokenize.generate_tokens(io.StringIO(source).readline) if t.type == tokenize.COMMENT]
        tree = ast.parse(source)
    except (SyntaxError, tokenize.TokenError):
        return out
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc:
                out.append(doc)
    return out


def comments(path: Path) -> list[str]:
    source = path.read_text(errors="ignore")
    if path.suffix == ".py":
        return _python_comments(source)
    if path.suffix in {".ts", ".tsx", ".js", ".mjs", ".css"}:
        return _C_COMMENT.findall(source)
    return [m.group(0) for m in _HASH_COMMENT.finditer(source)]


def files() -> list[Path]:
    found: list[Path] = []
    for entry in SCAN:
        root = REPO_ROOT / entry
        candidates = [root] if root.is_file() else root.rglob("*")
        for path in candidates:
            rel = path.relative_to(REPO_ROOT).as_posix()
            if (
                path.is_file()
                and (path.suffix in SUFFIXES or path.name == "Justfile")
                and "node_modules" not in path.parts
                and rel not in SKIP
            ):
                found.append(path)
    return sorted(found)


def counts() -> dict[str, int]:
    result: dict[str, int] = {}
    for path in files():
        hits = sum(len(HISTORY.findall(text)) for text in comments(path))
        if hits:
            result[path.relative_to(REPO_ROOT).as_posix()] = hits
    return result


def drift(current: dict[str, int], baseline: dict[str, int]) -> tuple[list[str], list[str]]:
    grew = [
        f"{f}: {n} history references in comments (baseline {baseline.get(f, 0)})"
        for f, n in sorted(current.items())
        if n > baseline.get(f, 0)
    ]
    shrank = [
        f"{f}: {current.get(f, 0)} (baseline {n})"
        for f, n in sorted(baseline.items())
        if current.get(f, 0) < n
    ]
    return grew, shrank


def main(argv: list[str]) -> int:
    current = counts()
    if "--update" in argv:
        BASELINE.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n")
        print(f"wrote {BASELINE.relative_to(REPO_ROOT)}: {sum(current.values())} references in {len(current)} files")
        return 0
    grew, shrank = drift(current, json.loads(BASELINE.read_text()))
    for line in grew:
        print(f"new history in comments — move it to the commit message: {line}")
    for line in shrank:
        print(f"fewer history references than the baseline — run `python scripts/check_comments.py --update`: {line}")
    return 1 if grew or shrank else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

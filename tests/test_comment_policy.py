"""Comments explain why, never history: see CONTRIBUTING.md, "Comments and docs"."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "check_comments.py"


def test_history_in_comments_only_goes_down() -> None:
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, cwd=REPO_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_checker_flags_issue_references() -> None:
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        from check_comments import HISTORY
    finally:
        sys.path.pop(0)
    for text in ["fixes #123", "see issue 47", "Stage 2 ships", "AC #3", "acceptance criterion 6"]:
        assert HISTORY.search(text), text
    for text in ["color: #fff", "background: #16849d", "a#b", "&#123;", "stage left"]:
        assert not HISTORY.search(text), text

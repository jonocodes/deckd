from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "codegen_protocol_ts.py"
GENERATED = REPO_ROOT / "client" / "src" / "protocol.generated.ts"


def _run_codegen() -> str:
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO_ROOT,
    )
    return result.stdout


def test_generated_file_exists() -> None:
    assert GENERATED.is_file(), (
        f"missing generated file at {GENERATED}.\n"
        "Run: python scripts/codegen_protocol_ts.py "
        "--out client/src/protocol.generated.ts"
    )


def test_generated_file_matches_codegen() -> None:
    on_disk = GENERATED.read_text()
    fresh = _run_codegen()
    if on_disk != fresh:
        import difflib
        diff = "".join(
            difflib.unified_diff(
                on_disk.splitlines(keepends=True),
                fresh.splitlines(keepends=True),
                fromfile=str(GENERATED),
                tofile="<codegen output>",
                n=3,
            )
        )
        raise AssertionError(
            f"{GENERATED} drifted from daemon/deckd/protocol.py.\n"
            "To fix: python scripts/codegen_protocol_ts.py "
            "--out client/src/protocol.generated.ts\n\n" + diff
        )
"""Tests for the Python -> TypeScript protocol codegen (#76).

The codegen script (`scripts/codegen_protocol_ts.py`) reads
`daemon/deckd/protocol.py` via AST and emits a TypeScript file mirroring
the wire-protocol types. These tests pin the generated output's shape:

- every ServerMessage kind becomes a TypeScript discriminated-union member;
- every ClientMessage kind becomes one too;
- Literal["a", "b"] constraints survive the translation;
- required vs optional fields are preserved (``field: str`` vs ``field: str | None = None``);
- view-id constants (``WINDOWS_VIEW_ID`` etc.) become TS ``export const``;
- docstrings travel as JSDoc so the explanatory prose doesn't rot.

The drift guard itself lives in ``test_protocol_ts_drift.py``: this file
exercises the codegen's outputs; that one asserts the checked-in TS file
matches them. Same logic, two angles — the unit test pins behaviour, the
drift test pins the artifact.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "codegen_protocol_ts.py"


def _run_codegen() -> str:
    """Run the codegen and return the generated TS text. Tests should
    import this lazily so a missing script fails fast with a clear error."""
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO_ROOT,
    )
    return result.stdout


def test_script_exists() -> None:
    assert SCRIPT.is_file(), f"codegen script missing at {SCRIPT}"


def test_generates_module_header() -> None:
    out = _run_codegen()
    assert "/* AUTO-GENERATED" in out
    assert "scripts/codegen_protocol_ts.py" in out
    # The header must warn the reader not to edit by hand — otherwise
    # someone will hand-edit the generated file and the drift guard will
    # fail mysteriously for the next contributor.
    assert "do not edit" in out.lower()


def test_emits_server_message_union() -> None:
    out = _run_codegen()
    assert "export type ServerMessage =" in out
    for kind in (
        "DeckMessage",
        "StateMessage",
        "BrightnessMessage",
        "WidgetUpdateMessage",
        "MediaStateMessage",
        "ChromeMediaMessage",
        "EventMessage",
        "MacroResultMessage",
        "ConfirmRequestMessage",
        "RunningWindowsMessage",
        "ErrorMessage",
    ):
        assert kind in out, f"{kind} missing from generated ServerMessage union"


def test_emits_client_message_union() -> None:
    out = _run_codegen()
    assert "export type ClientMessage =" in out
    for kind in (
        "HelloMessage",
        "PressMessage",
        "JogMessage",
        "JogEndMessage",
        "PadMessage",
        "PadTapMessage",
        "PadDragMessage",
        "TypeMessage",
        "KeyMessage",
        "MediaCommandMessage",
        "SelectViewMessage",
        "ClearViewMessage",
        "RaiseWindowMessage",
        "EnableEventsMessage",
        "DisableEventsMessage",
        "ConfirmResponseMessage",
    ):
        assert kind in out, f"{kind} missing from generated ClientMessage union"


def test_each_message_kind_carries_discriminator() -> None:
    """Every message has a ``type: Literal[...]`` field. The TS shape
    uses a literal union so the discriminant survives."""
    out = _run_codegen()
    # Pick one example we know carries "deck" as its discriminant.
    assert 'type: "deck"' in out
    assert 'type: "press"' in out
    assert 'type: "hello"' in out


def test_literal_constraints_translate() -> None:
    """``Literal["clip", "shrink-to-fit"]`` must round-trip as the
    same literal union in TS — not a bare ``string``."""
    out = _run_codegen()
    # DeckMessage.overflow
    assert '"clip"' in out
    assert '"shrink-to-fit"' in out


def test_optional_fields_become_nullable() -> None:
    """A Python ``field: str | None = None`` becomes TS ``field?: string | null``."""
    out = _run_codegen()
    # PressMessage.id is required; DeckMessage.view is optional.
    # Both should appear in their respective interface blocks.
    assert "view?:" in out or "view: string | null" in out
    assert "theme?:" in out or "theme: string | null" in out


def test_ge_le_constraints_surface_as_jsdoc() -> None:
    """BrightnessMessage.value is Field(ge=0, le=255) — the constraint
    must travel to TS as a JSDoc comment so the consumer can validate
    at runtime if they want."""
    out = _run_codegen()
    # The codegen emits constraints as JSDoc on the relevant field.
    # Pin the rule, not the exact wording — keep the prose editable.
    assert "value:" in out
    assert "0" in out and "255" in out


def test_view_id_constants_become_ts_consts() -> None:
    """Wire-side view-id literals live in protocol.py and must
    travel to TS as ``export const`` so the client can pin a view by
    the same identifier the daemon resolves."""
    out = _run_codegen()
    assert "export const WINDOWS_VIEW_ID" in out
    assert "export const MPRIS_VIEW_ID" in out
    assert "export const EDITOR_VIEW_ID" in out
    assert 'WINDOWS_VIEW_ID = "windows"' in out
    assert 'MPRIS_VIEW_ID = "mpris"' in out
    assert 'EDITOR_VIEW_ID = "editor"' in out


def test_docstring_becomes_jsdoc() -> None:
    """The docstring above ``FocusedAppInfo`` should travel as a JSDoc
    block so the consumer's editor still shows it on hover."""
    out = _run_codegen()
    assert "/**" in out
    assert "FocusedAppInfo" in out


def _jsdoc_above(out: str, field_line: str) -> str:
    """Return the JSDoc block immediately above ``field_line`` in the
    generated TS (empty string when the field has none)."""
    lines = out.splitlines()
    idx = next(i for i, line in enumerate(lines) if line.strip() == field_line)
    if idx == 0 or lines[idx - 1].strip() != "*/":
        return ""
    start = idx - 1
    while not lines[start].strip().startswith("/**"):
        start -= 1
    return "\n".join(lines[start:idx])


def test_field_comment_attaches_to_the_field_below_it() -> None:
    """protocol.py writes field prose as a ``#`` block *above* the
    field. The JSDoc must land on that field, not on the one before it
    (the PR #236 review: ``track_number``'s comment was showing up on
    ``album``; the PR #237 review: ``CanSeek``'s on ``can_go_previous``)."""
    out = _run_codegen()
    album = _jsdoc_above(out, "album?: string | null;")
    track = _jsdoc_above(out, "track_number?: number | null;")
    app_name = _jsdoc_above(out, "app_name?: string | null;")
    assert "track's 1-based number" not in album
    assert "track's 1-based number" in track
    # A constrained field keeps its constraint note alongside the prose.
    assert "constraint: gt=0" in track
    assert "Identity" in app_name
    assert "CanSeek" in _jsdoc_above(out, "can_seek?: boolean | null;")
    assert "CanControl" in _jsdoc_above(out, "can_control?: boolean | null;")
    assert "CanSeek" not in _jsdoc_above(out, "can_go_previous?: boolean | null;")
    assert "Identity" not in _jsdoc_above(out, "can_pause?: boolean | null;")
    # ``#:`` (Sphinx-style) comments lose their marker, not just the ``#``.
    trace = _jsdoc_above(out, "trace_id?: string | null;")
    assert "* When the daemon had a correlation id" in trace
    assert "* :" not in trace


def test_generated_output_is_parseable_typescript() -> None:
    """Pipe the output through ``tsc --noEmit`` to catch syntax bugs
    in the codegen itself — a one-character typo in the emitter would
    otherwise only surface at the drift-check step. The generated file
    references types like ``Icon`` that live in hand-curated parts of
    protocol.ts; we wrap the file in a tiny shim that declares those
    stubs so the check exercises the emitter, not cross-file
    resolution.

    Invoke the *pinned* compiler from client/node_modules rather than
    bare ``npx tsc``: npx silently downloads the newest published
    TypeScript when the client deps aren't installed, so the Python-only
    CI job was typechecking against whatever npm shipped that day. That
    is how TS5112 (new in 5.9 — "tsconfig.json is present but will not be
    loaded if files are specified on commandline") broke this test
    without a single line of the emitter changing. Skip instead when the
    toolchain isn't there; the full `test` job always has it.
    """
    import tempfile
    tsc = REPO_ROOT / "client" / "node_modules" / ".bin" / "tsc"
    if not tsc.exists():
        pytest.skip("client toolchain not installed; run `npm ci` in client/")

    out = _run_codegen()
    shim = "type Icon = unknown;\n"  # stub for the decks-layer Icon
    with tempfile.TemporaryDirectory() as tmpdir:
        # Run from a directory with no tsconfig.json in it. With files named
        # on the commandline tsc ignores the config anyway, and from 5.9 on it
        # errors out rather than just ignoring it.
        ts_path = Path(tmpdir) / "protocol.generated.check.ts"
        ts_path.write_text(shim + out)
        result = subprocess.run(
            [str(tsc), "--noEmit", "--skipLibCheck",
             "--strict", "--target", "es2020",
             "--module", "esnext", "--moduleResolution", "bundler",
             str(ts_path)],
            capture_output=True,
            text=True,
            cwd=tmpdir,
        )
        assert result.returncode == 0, (
            f"generated TS failed to typecheck:\n{result.stdout}\n{result.stderr}"
        )

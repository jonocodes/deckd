from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "codegen_protocol_ts.py"


def _run_codegen() -> str:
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
    out = _run_codegen()
    assert 'type: "deck"' in out
    assert 'type: "press"' in out
    assert 'type: "hello"' in out


def test_literal_constraints_translate() -> None:
    out = _run_codegen()
    # DeckMessage.overflow
    assert '"clip"' in out
    assert '"shrink-to-fit"' in out


def test_optional_fields_become_nullable() -> None:
    out = _run_codegen()
    # PressMessage.id is required; DeckMessage.view is optional.
    assert "view?:" in out or "view: string | null" in out
    assert "theme?:" in out or "theme: string | null" in out


def test_ge_le_constraints_surface_as_jsdoc() -> None:
    """So a TS consumer can validate at runtime if it wants."""
    out = _run_codegen()
    # Pin the rule, not the exact wording, so the prose stays editable.
    volume_doc = out[: out.index("volume?:")].rsplit("/**", 1)[1]
    assert "ge=0" in volume_doc and "le=100" in volume_doc


def test_view_id_constants_become_ts_consts() -> None:
    """So the client pins a view by the same identifier the daemon resolves."""
    out = _run_codegen()
    assert "export const WINDOWS_VIEW_ID" in out
    assert "export const MPRIS_VIEW_ID" in out
    assert "export const EDITOR_VIEW_ID" in out
    assert 'WINDOWS_VIEW_ID = "windows"' in out
    assert 'MPRIS_VIEW_ID = "mpris"' in out
    assert 'EDITOR_VIEW_ID = "editor"' in out


def test_int_constants_become_ts_consts() -> None:
    out = _run_codegen()
    assert "export const WS_CLOSE_UNAUTHORIZED = 4401;" in out


def test_constant_comment_becomes_jsdoc() -> None:
    out = _run_codegen()
    close_code_doc = out[: out.index("export const WS_CLOSE_UNAUTHORIZED")].rsplit("/**", 1)[1]
    assert "onclose" in close_code_doc


def test_package_root_reexport_becomes_ts_const() -> None:
    """``deckctl`` can't afford to import protocol.py, so the password header
    lives in the package root and protocol.py re-exports it into the contract."""
    from deckd import PASSWORD_HEADER

    out = _run_codegen()
    assert f"export const PASSWORD_HEADER = {json.dumps(PASSWORD_HEADER)};" in out


def test_routes_become_one_ts_object() -> None:
    """One object, not loose constants, so the Vite dev proxy can enumerate
    every route."""
    from deckd import routes

    out = _run_codegen()
    block = out[out.index("export const ROUTES = {"):]
    for name, path in vars(routes).items():
        if name.isupper():
            assert f"  {name}: {json.dumps(path)}," in block
    assert block.rstrip().endswith("} as const;")


def test_docstring_becomes_jsdoc() -> None:
    """So the consumer's editor still shows it on hover."""
    out = _run_codegen()
    assert "/**" in out
    assert "FocusedAppInfo" in out


def _jsdoc_above(out: str, field_line: str) -> str:
    lines = out.splitlines()
    idx = next(i for i, line in enumerate(lines) if line.strip() == field_line)
    if idx == 0 or lines[idx - 1].strip() != "*/":
        return ""
    start = idx - 1
    while not lines[start].strip().startswith("/**"):
        start -= 1
    return "\n".join(lines[start:idx])


def test_field_comment_attaches_to_the_field_below_it() -> None:
    """protocol.py writes field prose as a ``#`` block *above* the field;
    an off-by-one would land it on the previous field."""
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
    """Catches emitter syntax bugs before the drift check. Types like
    ``Icon`` live in hand-curated protocol.ts, so a shim stubs them.

    Uses the pinned compiler in client/node_modules and skips without it:
    bare ``npx tsc`` silently downloads the newest TypeScript when client
    deps are missing, so the result would depend on what npm shipped that day.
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


def test_check_defaults_to_the_generated_file() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 0, result.stderr


def test_check_drift_advice_regenerates_the_checked_file(tmp_path: Path) -> None:
    stale = tmp_path / "protocol.generated.ts"
    stale.write_text("// stale\n")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check", "--out", str(stale)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert result.returncode == 1
    assert f"--out {stale}" in result.stderr

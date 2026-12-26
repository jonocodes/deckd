"""docs/PLATFORM-PARITY.md's capability matrix is the spec: a backend advertises a
gated flag iff its row says ✓. The input-injection rows have no flag and aren't
checked."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from deckd.platform_gnome import GnomeShellFocusBackend
from deckd.platform_kde import KdeFocusBackend
from deckd.platform_macos import MacFocusBackend
from deckd.platform_x11 import X11FocusBackend

_DOC = Path(__file__).resolve().parents[1] / "docs" / "PLATFORM-PARITY.md"

_GATED_CAPABILITIES = (
    "watch_active_app",
    "watch_windows",
    "raise_window",
    "raise_app",
    "session_lock",
    "session_blank",
)

# Keys are header substrings and must match exactly one column: a bare "X11"
# would also match a "GNOME (Wayland/X11)" header.
_COLUMN_BACKENDS = {
    "GNOME (Wayland": GnomeShellFocusBackend,
    "KDE": KdeFocusBackend,
    "X11 (generic)": X11FocusBackend,
    "macOS": MacFocusBackend,
}


def _matrix_rows() -> list[list[str]]:
    """Fails loudly so a doc reformat can't turn into a silent skip."""
    text = _DOC.read_text(encoding="utf-8")
    section = re.search(
        r"^## Capability matrix\s*$(.*?)^## ", text, re.MULTILINE | re.DOTALL
    )
    assert section, f"'## Capability matrix' section not found in {_DOC}"
    rows: list[list[str]] = []
    for line in section.group(1).splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append(cells)
    assert len(rows) >= 3, f"capability matrix table not found in {_DOC}"
    return rows


def _column_index(header: list[str], needle: str) -> int:
    for idx, cell in enumerate(header):
        if needle in cell:
            return idx
    raise AssertionError(f"column {needle!r} not found in matrix header {header!r}")


def _cell_says_supported(cell: str) -> bool:
    """◑ (partial) counts as not supported."""
    assert cell, "empty matrix cell"
    marker = cell[0]
    assert marker in "✓✗◑", f"unexpected cell marker in {cell!r}"
    return marker == "✓"


def _doc_expectations() -> dict[str, dict[str, bool]]:
    rows = _matrix_rows()
    header = rows[0]
    col_idx = {name: _column_index(header, name) for name in _COLUMN_BACKENDS}
    expectations: dict[str, dict[str, bool]] = {name: {} for name in _COLUMN_BACKENDS}
    for row in rows[2:]:  # skip header + separator
        label = row[0]
        for cap in _GATED_CAPABILITIES:
            if f"`{cap}`" in label:
                for name, idx in col_idx.items():
                    expectations[name][cap] = _cell_says_supported(row[idx])
    for name, caps in expectations.items():
        missing = set(_GATED_CAPABILITIES) - set(caps)
        assert not missing, f"matrix has no row for {sorted(missing)} (column {name})"
    return expectations


_EXPECTATIONS = _doc_expectations()


@pytest.mark.parametrize("column, backend_cls", list(_COLUMN_BACKENDS.items()))
def test_backend_capabilities_match_doc_matrix(column, backend_cls) -> None:
    advertised = backend_cls().capabilities()
    doc = _EXPECTATIONS[column]
    for cap in _GATED_CAPABILITIES:
        expected = doc[cap]
        actual = cap in advertised
        assert actual == expected, (
            f"{backend_cls.__name__} ({column}): doc marks {cap!r} "
            f"{'✓' if expected else '✗'} but capabilities() "
            f"{'advertises' if actual else 'omits'} it. "
            f"Reconcile daemon/deckd/platform*.py with docs/PLATFORM-PARITY.md "
            f"(the code wins — see #133 / #135)."
        )

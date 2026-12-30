from __future__ import annotations

from pathlib import Path

import pytest

from deckd.decks import Deck, reconcile_and_write_deck, slugify_deck_id


@pytest.mark.parametrize(
    ("match_token", "expected"),
    [
        ("Slack", "slack"),
        ("firefox", "firefox"),
        ("com.gexperts.Tilix", "com.gexperts.tilix"),
        ("Tilix", "tilix"),
        # A ``title:`` web-app glob: ``:`` and ``*`` are not filesystem-safe.
        ("title:*YouTube*", "title-youtube"),
        # Mixed-case with separators collapses runs of separator chars.
        ("My Cool App", "my-cool-app"),
    ],
)
def test_slugify_deck_id(match_token: str, expected: str) -> None:
    assert slugify_deck_id(match_token) == expected


def test_slugify_deck_id_rejects_blank_result() -> None:
    """A match token that slugifies to the empty string can't name a file."""
    with pytest.raises(ValueError):
        slugify_deck_id("***")


def _widget(wid: str, kind: str = "button") -> dict:
    return {"id": wid, "kind": kind}


def test_deck_accepts_unique_widget_ids() -> None:
    deck = Deck.model_validate(
        {
            "match": ["firefox"],
            "widgets": [_widget("back"), _widget("forward")],
        }
    )
    assert [w.id for w in deck.widgets] == ["back", "forward"]


def test_deck_rejects_duplicate_widget_ids() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as exc_info:
        Deck.model_validate(
            {
                "match": ["firefox"],
                "widgets": [_widget("back"), _widget("back")],
            }
        )
    messages = " ".join(e["msg"] for e in exc_info.value.errors())
    assert "duplicate widget id" in messages
    assert "'back'" in messages


import os

from ruamel.yaml import YAML

from deckd.decks import load_deck


def _deck_dict(match: list[str], widgets: list[dict], **extra: object) -> dict:
    out: dict = {"match": match, "widgets": widgets}
    out.update(extra)
    return out


def _button(wid: str, label: str | None = None, action_shell: str | None = None) -> dict:
    w: dict = {"id": wid, "kind": "button"}
    if label is not None:
        w["label"] = label
    if action_shell is not None:
        w["action"] = {"shell": action_shell}
    return w


def _read_yaml(path: Path) -> dict:
    y = YAML()
    return y.load(path.read_text()) or {}


def _canonical(path: Path) -> dict:
    """The post-save canonical shape a 200 response echoes."""
    return load_deck(path).model_dump()


def test_write_creates_new_file_from_scratch(tmp_path: Path) -> None:
    path = tmp_path / "slack.yaml"
    snap = _deck_dict(["Slack"], [_button("snooze", "Snooze", action_shell="echo hi")])

    reconcile_and_write_deck(path, snap)

    assert path.exists()
    on_disk = _read_yaml(path)
    # No stored `id` — the id is the file name (ADR-0016).
    assert "id" not in on_disk
    assert on_disk["match"] == ["Slack"]
    assert on_disk["widgets"][0]["id"] == "snooze"
    assert on_disk["widgets"][0]["label"] == "Snooze"
    assert _canonical(path)["id"] == path.stem


def test_write_preserves_comments_on_unchanged_structure(tmp_path: Path) -> None:
    path = tmp_path / "firefox.yaml"
    path.write_text(
        "# top comment explaining the deck\n"
        "match:\n"
        "  - firefox\n"
        "widgets:\n"
        "  # a button for going back\n"
        "  - id: back\n"
        "    kind: button\n"
        "    label: Back\n"
        "    action:\n"
        "      shell: echo back\n"
    )
    snap = _deck_dict(["firefox"], [_button("back", "Back", action_shell="echo back")])

    reconcile_and_write_deck(path, snap)

    text = path.read_text()
    assert "# top comment explaining the deck" in text
    assert "# a button for going back" in text


def test_write_edits_scalar_field_preserving_widget_comments(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\nwidgets:\n  - id: go\n    kind: button\n"
        "    # the label comment must survive a label edit\n"
        "    label: Old\n    action:\n      shell: old-cmd\n"
    )
    snap = _deck_dict(["app"], [_button("go", "New", action_shell="new-cmd")])

    reconcile_and_write_deck(path, snap)

    text = path.read_text()
    assert "# the label comment must survive a label edit" in text
    on_disk = _read_yaml(path)
    assert on_disk["widgets"][0]["label"] == "New"
    assert on_disk["widgets"][0]["action"]["shell"] == "new-cmd"


def test_write_reorders_widgets_by_id(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\n"
        "widgets:\n  - id: a\n    kind: button\n  - id: b\n    kind: button\n"
    )
    snap = _deck_dict(["app"], [_button("b"), _button("a")])

    reconcile_and_write_deck(path, snap)

    ids = [w["id"] for w in _read_yaml(path)["widgets"]]
    assert ids == ["b", "a"]


def test_write_adds_and_deletes_widgets_by_id(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\n"
        "widgets:\n"
        "  - id: keep\n    kind: button\n"
        "  - id: drop\n    kind: button\n"
    )
    snap = _deck_dict(
        ["app"],
        [_button("keep"), _button("added", "Added", action_shell="echo added")],
    )

    reconcile_and_write_deck(path, snap)

    ids = [w["id"] for w in _read_yaml(path)["widgets"]]
    assert ids == ["keep", "added"]
    assert _canonical(path)["widgets"][1]["action"]["shell"] == "echo added"


def test_write_replaces_match_sequence_atomically(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\n  - alias\nwidgets:\n  - id: w\n    kind: button\n"
    )
    snap = _deck_dict(["only-app"], [_button("w")])

    reconcile_and_write_deck(path, snap)

    on_disk = _read_yaml(path)
    assert on_disk["match"] == ["only-app"]
    # The id is the file name, unaffected by the new patterns (ADR-0016).
    assert _canonical(path)["id"] == "app"


def test_write_reconciles_nested_icon_map(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\n"
        "widgets: []\n"
        "icon:\n  source: lucide\n  name: old-name\n"
    )
    snap = _deck_dict("match" and ["app"], [], icon={"source": "lucide", "name": "new-name"})

    reconcile_and_write_deck(path, snap)

    on_disk = _read_yaml(path)
    assert on_disk["icon"]["source"] == "lucide"
    assert on_disk["icon"]["name"] == "new-name"


@pytest.mark.parametrize(
    "color",
    [
        # Hex — the shape the editor's `<input type="color">` swatch emits.
        # Leading `#` is a YAML comment character, so this only survives if
        # the writer quotes it.
        "#1e3a8a",
        # The escape hatches the swatch can't represent but the schema
        # accepts: a CSS named colour and a functional notation.
        "rebeccapurple",
        "hsl(220, 70%, 40%)",
    ],
)
def test_write_round_trips_widget_color_unchanged(tmp_path: Path, color: str) -> None:
    """The picker may normalise what it *shows*; what the client sends is
    authoritative and must reach disk unrewritten."""
    path = tmp_path / "app.yaml"
    path.write_text("match:\n  - app\nwidgets:\n  - id: go\n    kind: button\n")
    widget = _button("go", "Go")
    widget["color"] = color
    snap = _deck_dict(["app"], [widget])

    reconcile_and_write_deck(path, snap)

    assert _read_yaml(path)["widgets"][0]["color"] == color
    # And through a full parse, which is what the 200 response echoes back.
    assert _canonical(path)["widgets"][0]["color"] == color


def test_write_clearing_widget_color_drops_the_key(tmp_path: Path) -> None:
    """The panel deletes the key rather than sending null, so an unset widget
    stays unset in the YAML instead of gaining an explicit `color: null`."""
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\n"
        'widgets:\n  - id: go\n    kind: button\n    color: "#1e3a8a"\n'
    )
    snap = _deck_dict(["app"], [_button("go")])

    reconcile_and_write_deck(path, snap)

    assert "color" not in _read_yaml(path)["widgets"][0]
    assert _canonical(path)["widgets"][0]["color"] is None


def test_write_is_atomic_no_tempfile_leak_on_success(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text("match:\n  - app\nwidgets: []\n")
    snap = _deck_dict(["app"], [])

    reconcile_and_write_deck(path, snap)

    leftovers = [p for p in tmp_path.iterdir() if p.name.endswith(".tmp") or ".yaml.tmp" in p.name]
    assert leftovers == []
    assert path.exists()


def test_write_removes_top_level_key_dropped_from_snapshot(tmp_path: Path) -> None:
    # The editor sends a full snapshot; a key it omits is removed from disk
    # (full-snapshot authoritativeness, carrying comments only for kept keys).
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\n"
        "widgets: []\n"
        "display_name: Old Name\n"
        "theme: '#1e3a8a'\n"
    )
    # Snapshot drops display_name and theme entirely.
    snap = {"match": ["app"], "widgets": []}

    reconcile_and_write_deck(path, snap)

    on_disk = _read_yaml(path)
    assert "display_name" not in on_disk
    assert "theme" not in on_disk


def test_write_renders_indented_sequences_matching_repo_style(tmp_path: Path) -> None:
    """Match the shipped decks' style, not ruamel's flush-left default."""
    path = tmp_path / "slack.yaml"
    snap = _deck_dict(["Slack"], [_button("snooze", "Snooze")])
    reconcile_and_write_deck(path, snap)
    text = path.read_text()
    assert "match:\n  - Slack\n" in text
    assert "  - id: snooze\n" in text


def test_write_preserves_comments_and_key_order_on_unchanged_widget(
    tmp_path: Path,
) -> None:
    """Reassigning an unchanged value would drop ruamel's attached comment and
    reorder the key to the snapshot's order."""
    path = tmp_path / "firefox.yaml"
    path.write_text(
        "match:\n  - firefox\n"
        "widgets:\n"
        "  - id: back\n"
        "    kind: button\n"
        "    # label: Back\n"
        "    label: Back\n"
        "    action:\n"
        "      key: alt+Left\n"
        "  - id: forward\n"
        "    kind: button\n"
        "    # label: Forward\n"
        "    label: Forward\n"
        "    action:\n"
        "      key: alt+Right\n"
    )
    # Edit only the `back` widget; `forward` is byte-identical to the source.
    snap = _deck_dict(
        ["firefox"],
        [
            {"id": "back", "kind": "button", "label": "Backward", "action": {"key": "alt+Left"}},
            {"id": "forward", "kind": "button", "label": "Forward", "action": {"key": "alt+Right"}},
        ],
    )
    reconcile_and_write_deck(path, snap)

    text = path.read_text()
    # The unchanged widget's comment survives at its original position...
    assert "    # label: Forward\n    label: Forward\n" in text
    # ...and its key order is preserved (label before action, not reordered).
    forward_block = text.split("  - id: forward", 1)[1]
    assert forward_block.index("label: Forward") < forward_block.index("action:")
    assert "label: Backward" in text
    assert _canonical(path)["id"] == "firefox"

@pytest.mark.parametrize("text", ["Off", "On", "yes", "No", "1:30", "null", "~"])
def test_write_quotes_strings_the_loader_would_read_as_another_type(
    tmp_path: Path, text: str
) -> None:
    """ruamel writes YAML 1.2, where ``Off`` and ``1:30`` are plain strings;
    ``load_deck`` reads YAML 1.1, where they are a bool and an int."""
    path = tmp_path / "app.yaml"
    path.write_text("match:\n  - app\nwidgets: []\n")
    snap = _deck_dict([text], [_button("power", text)], display_name=text)

    reconcile_and_write_deck(path, snap)

    deck = load_deck(path)
    assert deck.match == [text]
    assert deck.widgets[0].label == text
    assert deck.display_name == text


_MERGE_KEY_DECK = (
    "# hand-written: b and c inherit a's fields\n"
    "match:\n  - app\n"
    "widgets:\n"
    "  - &base\n"
    "    id: a\n"
    "    kind: button\n"
    "    label: A\n"
    "    action:\n"
    "      key: a\n"
    "  - <<: *base\n"
    "    id: b\n"
    "  - <<: *base\n"
    "    id: c\n"
)
_ANCHOR_BLOCK = (
    "  - &base\n"
    "    id: a\n"
    "    kind: button\n"
    "    label: A\n"
    "    action:\n"
    "      key: a\n"
)


def _merged(wid: str, **fields: object) -> dict:
    """Widget ``wid`` as the editor sees it: ``a``'s fields, then ``fields``."""
    out: dict = {"id": wid, "kind": "button", "label": "A", "action": {"key": "a"}}
    out.update(fields)
    return {k: v for k, v in out.items() if v is not None}


def _save_over_merge_key_deck(tmp_path: Path, widgets: list[dict]) -> tuple[Path, str]:
    path = tmp_path / "app.yaml"
    path.write_text(_MERGE_KEY_DECK)
    snap = _deck_dict(["app"], widgets)
    reconcile_and_write_deck(path, snap)
    expected = Deck.model_validate({**snap, "id": "app"}).model_dump()
    assert load_deck(path).model_dump() == expected
    text = path.read_text()
    assert "&id0" not in text, "ruamel invented an anchor for a shared node"
    return path, text


def test_write_drops_a_field_a_merge_key_supplies(tmp_path: Path) -> None:
    _, text = _save_over_merge_key_deck(
        tmp_path, [_merged("a"), _merged("b", label=None), _merged("c")]
    )

    assert _ANCHOR_BLOCK in text
    assert "  - kind: button\n    action:\n      key: a\n    id: b\n" in text
    assert "  - <<: *base\n    id: c\n" in text
    assert text.count("*base") == 1


def test_write_overrides_a_field_a_merge_key_supplies(tmp_path: Path) -> None:
    _, text = _save_over_merge_key_deck(
        tmp_path, [_merged("a"), _merged("b", label="Bee"), _merged("c")]
    )

    assert _ANCHOR_BLOCK in text
    assert "  - <<: *base\n    id: b\n    label: Bee\n" in text


def test_write_overrides_a_nested_field_without_touching_the_anchor(tmp_path: Path) -> None:
    _, text = _save_over_merge_key_deck(
        tmp_path, [_merged("a"), _merged("b", action={"key": "z"}), _merged("c")]
    )

    assert _ANCHOR_BLOCK in text
    assert "  - <<: *base\n    id: b\n    action:\n      key: z\n" in text
    assert "  - <<: *base\n    id: c\n" in text


def test_write_keeps_the_merge_key_when_an_unrelated_field_changes(tmp_path: Path) -> None:
    _, text = _save_over_merge_key_deck(
        tmp_path, [_merged("a"), _merged("b", color="red"), _merged("c")]
    )

    assert text == _MERGE_KEY_DECK.replace("    id: b\n", "    id: b\n    color: red\n")


def test_write_leaves_unedited_widgets_sharing_the_anchor_alone(tmp_path: Path) -> None:
    _, text = _save_over_merge_key_deck(
        tmp_path, [_merged("a"), _merged("b", kind="blank", label=None, action=None), _merged("c")]
    )

    assert _ANCHOR_BLOCK in text
    assert "  - kind: blank\n    id: b\n" in text
    assert "  - <<: *base\n    id: c\n" in text
    assert text.count("*base") == 1


def test_write_edits_the_anchor_without_changing_what_its_users_inherited(
    tmp_path: Path,
) -> None:
    _, text = _save_over_merge_key_deck(
        tmp_path, [_merged("a", action={"key": "z"}), _merged("b"), _merged("c")]
    )

    assert "  - &base\n    id: a\n    kind: button\n    label: A\n    action:\n      key: z\n" in text


def test_write_drops_a_field_from_the_anchor_without_dropping_it_from_its_users(
    tmp_path: Path,
) -> None:
    _, text = _save_over_merge_key_deck(
        tmp_path, [_merged("a", label=None), _merged("b"), _merged("c")]
    )

    assert "  - &base\n    id: a\n    kind: button\n    action:\n      key: a\n" in text


def test_write_moving_a_widget_ahead_of_its_anchor_inlines_what_it_inherited(
    tmp_path: Path,
) -> None:
    _, text = _save_over_merge_key_deck(tmp_path, [_merged("b"), _merged("a"), _merged("c")])

    assert text.startswith(
        _MERGE_KEY_DECK.split("widgets:\n")[0]
        + "widgets:\n  - kind: button\n    label: A\n    action:\n      key: a\n    id: b\n"
        + _ANCHOR_BLOCK
    )
    assert "  - <<: *base\n    id: c\n" in text


def test_write_deleting_the_anchor_widget_inlines_what_its_users_inherited(
    tmp_path: Path,
) -> None:
    _, text = _save_over_merge_key_deck(tmp_path, [_merged("b"), _merged("c")])

    assert "<<" not in text
    assert "&base" not in text


def test_write_edit_through_a_plain_alias_leaves_the_anchor_alone(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text(
        "match:\n  - app\n"
        "widgets:\n"
        "  - id: a\n    kind: button\n    action: &act\n      key: a\n"
        "  - id: b\n    kind: button\n    action: *act\n"
    )
    snap = _deck_dict(
        ["app"],
        [
            {"id": "a", "kind": "button", "action": {"key": "a"}},
            {"id": "b", "kind": "button", "action": {"key": "z"}},
        ],
    )

    reconcile_and_write_deck(path, snap)

    assert load_deck(path).model_dump() == Deck.model_validate({**snap, "id": "app"}).model_dump()


def test_write_refuses_a_deck_that_would_not_load(tmp_path: Path) -> None:
    from deckd.decks import DeckLoadError

    path = tmp_path / "app.yaml"
    path.write_text(_MERGE_KEY_DECK)
    snap = _deck_dict(["app"], [{"id": "b", "kind": "blank", "label": "B"}])

    with pytest.raises(DeckLoadError) as exc_info:
        reconcile_and_write_deck(path, snap)

    assert "blank widgets take only 'size'" in str(exc_info.value)
    assert path.read_text() == _MERGE_KEY_DECK
    assert [p.name for p in tmp_path.iterdir()] == ["app.yaml"]


def test_write_fsyncs_the_temp_file_before_replacing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (events.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(
        os, "replace", lambda src, dst: (events.append("replace"), real_replace(src, dst))[1]
    )

    reconcile_and_write_deck(tmp_path / "app.yaml", _deck_dict(["app"], []))

    assert events == ["fsync", "replace"]


def test_write_keeps_the_existing_file_mode(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text("match:\n  - app\nwidgets: []\n")
    path.chmod(0o644)

    reconcile_and_write_deck(path, _deck_dict(["app", "other"], []))

    assert path.stat().st_mode & 0o777 == 0o644


def test_write_creates_a_new_file_with_the_umask_mode(tmp_path: Path) -> None:
    old = os.umask(0o022)
    try:
        reconcile_and_write_deck(tmp_path / "app.yaml", _deck_dict(["app"], []))
    finally:
        os.umask(old)

    assert (tmp_path / "app.yaml").stat().st_mode & 0o777 == 0o644


def test_write_leaves_null_fields_out_of_the_file(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    original = "match:\n  - app\nwidgets:\n  - id: a\n    kind: button\n    action:\n      key: a\n"
    path.write_text(original)
    snap = _deck_dict(
        ["app"],
        [{"id": "a", "kind": "button", "action": {"key": "a"}, "macro": None}],
        display_name=None,
        theme=None,
        icon=None,
    )

    reconcile_and_write_deck(path, snap)

    assert path.read_text() == original


def test_write_clearing_a_field_drops_its_key(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text("match:\n  - app\ndisplay_name: App\nwidgets: []\n")

    reconcile_and_write_deck(path, _deck_dict(["app"], [], display_name=None))

    assert path.read_text() == "match:\n  - app\nwidgets: []\n"


def test_write_does_not_materialise_defaults_the_file_leaves_out(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    original = "match:\n  - app\nwidgets:\n  - id: a\n    kind: button\n    action:\n      key: a\n"
    path.write_text(original)
    snap = _deck_dict(
        ["app"],
        [{"id": "a", "kind": "button", "action": {"key": "a"}, "confirm": False}],
        overflow="clip",
        jogstrip=True,
    )

    reconcile_and_write_deck(path, snap)

    assert path.read_text() == original


def test_write_keeps_a_default_the_file_spells_out(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    original = "match:\n  - app\njogstrip: true\nwidgets: []\n"
    path.write_text(original)

    reconcile_and_write_deck(path, _deck_dict(["app"], [], overflow="clip", jogstrip=True))

    assert path.read_text() == original

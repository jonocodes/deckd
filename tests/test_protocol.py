from __future__ import annotations

import pytest
from pydantic import ValidationError

from deckd.protocol import (
    ClientMessage,
    DeckMessage,
    MediaCommandMessage,
    RaiseWindowMessage,
    RunningWindowsMessage,
    WindowListEntry,
)
from pydantic import TypeAdapter

_client_adapter = TypeAdapter(ClientMessage)


@pytest.mark.parametrize(
    "command", ["play-pause", "next", "previous", "seek-back", "seek-forward", "raise"]
)
def test_media_command_without_value_round_trips(command: str) -> None:
    message = MediaCommandMessage(type="media_command", id="media", command=command)

    assert MediaCommandMessage.model_validate_json(message.model_dump_json()) == message
    assert message.value is None


@pytest.mark.parametrize("command", ["volume", "seek", "rate"])
def test_value_media_commands_round_trip(command: str) -> None:
    message = MediaCommandMessage(type="media_command", id="media", command=command, value=55)

    assert MediaCommandMessage.model_validate_json(message.model_dump_json()) == message


def test_deck_view_defaults_to_none_and_round_trips() -> None:
    normal = DeckMessage(type="deck", widgets=[])
    chrome = DeckMessage(type="deck", widgets=[], view="media")

    assert normal.view is None
    assert DeckMessage.model_validate_json(normal.model_dump_json()).view is None
    assert DeckMessage.model_validate_json(chrome.model_dump_json()).view == "media"


@pytest.mark.parametrize("command", ["next", "seek-back", "seek-forward", "raise"])
def test_media_command_rejects_value_for_value_less_commands(command: str) -> None:
    # The daemon owns the ±10 s seek step; a client value must not change it.
    with pytest.raises(ValidationError):
        MediaCommandMessage.model_validate(
            {"type": "media_command", "id": "media", "command": command, "value": 1}
        )


def test_media_command_rejects_missing_value_for_value_commands() -> None:
    with pytest.raises(ValidationError):
        MediaCommandMessage.model_validate(
            {"type": "media_command", "id": "media", "command": "volume"}
        )


def test_running_windows_round_trips_with_icon_and_null_icon() -> None:
    entries = [
        WindowListEntry(
            window_id="w1",
            label="Firefox",
            icon={"source": "simple-icons", "name": "firefox"},
        ),
        WindowListEntry(window_id="w2", label="xterm", icon=None),
    ]
    msg = RunningWindowsMessage(type="running_windows", windows=entries)
    round_tripped = RunningWindowsMessage.model_validate_json(msg.model_dump_json())
    assert round_tripped == msg
    assert round_tripped.windows[1].icon is None


def test_running_windows_empty_list_round_trips() -> None:
    msg = RunningWindowsMessage(type="running_windows", windows=[])
    round_tripped = RunningWindowsMessage.model_validate_json(msg.model_dump_json())
    assert round_tripped.windows == []


def test_running_windows_rejects_empty_window_id() -> None:
    with pytest.raises(ValidationError):
        WindowListEntry(window_id="", label="xterm", icon=None)


def test_running_windows_rejects_empty_label() -> None:
    with pytest.raises(ValidationError):
        WindowListEntry(window_id="w1", label="", icon=None)


def test_running_windows_rejects_unknown_fields() -> None:
    """An older daemon must not silently drop a field it doesn't know."""
    with pytest.raises(ValidationError):
        WindowListEntry.model_validate(
            {"window_id": "w1", "label": "x", "future_field": True}
        )


def test_running_windows_message_rejects_unknown_top_level_field() -> None:
    with pytest.raises(ValidationError):
        RunningWindowsMessage.model_validate(
            {"type": "running_windows", "windows": [], "future": True}
        )


def test_raise_window_round_trips() -> None:
    msg = RaiseWindowMessage(type="raise_window", window_id="42")
    assert RaiseWindowMessage.model_validate_json(msg.model_dump_json()) == msg


def test_raise_window_is_in_client_message_union() -> None:
    parsed = _client_adapter.validate_python({"type": "raise_window", "window_id": "7"})
    assert isinstance(parsed, RaiseWindowMessage)
    assert parsed.window_id == "7"


def test_raise_window_rejects_empty_window_id() -> None:
    with pytest.raises(ValidationError):
        RaiseWindowMessage(type="raise_window", window_id="")


def test_raise_window_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        RaiseWindowMessage.model_validate(
            {"type": "raise_window", "window_id": "1", "extra": True}
        )







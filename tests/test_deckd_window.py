"""``Server._is_deckd_window``: whether a focus event is the deckd client itself,
in which case the current deck is held."""
from __future__ import annotations

from dataclasses import dataclass

from deckd.platform import AppInfo


@dataclass
class _Stub:
    """_is_deckd_window only reads self.port."""

    port: int


def _app(*, app_id: str | None = "firefox", title: str | None = None) -> AppInfo:
    """wm_class=None matches the macOS backend's output shape."""
    return AppInfo(app_id=app_id, wm_class=None, title=title)


def _is_deckd(server: _Stub, app: AppInfo) -> bool:
    from deckd.server import Server

    return Server._is_deckd_window(server, app)


def test_port_in_title_holds() -> None:
    """Some browsers surface the URL in the title bar."""
    assert _is_deckd(_Stub(port=8765), _app(title="127.0.0.1:8765"))


def test_other_port_in_title_does_not_hold() -> None:
    assert not _is_deckd(
        _Stub(port=8765), _app(title="localhost:8080")
    )


def test_no_title_does_not_hold() -> None:
    assert not _is_deckd(_Stub(port=8765), _app(title=None))


def test_exact_deckd_title_holds() -> None:
    assert _is_deckd(_Stub(port=8765), _app(title="deckd"))


def test_exact_deckd_title_with_whitespace_holds() -> None:
    """Some terminals / window managers add surrounding whitespace."""
    assert _is_deckd(
        _Stub(port=8765), _app(title="  deckd  ")
    )


def test_exact_deckd_case_insensitive() -> None:
    assert _is_deckd(_Stub(port=8765), _app(title="DECKD"))


def test_deckd_substring_does_not_hold() -> None:
    """A tab that merely mentions deckd (its GitHub repo) must not freeze the
    deck."""
    assert not _is_deckd(
        _Stub(port=8765), _app(title="deckd on GitHub")
    )
    assert not _is_deckd(
        _Stub(port=8765), _app(title="jonocodes/deckd")
    )
    assert not _is_deckd(
        _Stub(port=8765), _app(title="deckded")
    )


def test_empty_title_does_not_hold() -> None:
    assert not _is_deckd(_Stub(port=8765), _app(title=""))


def test_port_zero_disables_port_branch() -> None:
    """__main__ falls back to port 0 before the server is bound."""
    assert not _is_deckd(_Stub(port=0), _app(title="1234"))
    assert _is_deckd(_Stub(port=0), _app(title="deckd"))

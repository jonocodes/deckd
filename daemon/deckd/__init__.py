"""deckd daemon — app-aware touch control surface."""

# setuptools-scm writes ``_version.py`` at install time; a never-installed
# source tree has none, and an editable install is only as fresh as the last
# ``just setup``.
def _read_version() -> str:
    try:
        from ._version import __version__ as version  # pyright: ignore[reportMissingImports]
    except ImportError:  # pragma: no cover - only in a never-installed tree
        return "0+unknown"
    return str(version)


__version__: str = _read_version()

# Lives here, in a dependency-free module, so the server and ``deckctl`` share it.
PASSWORD_HEADER = "X-Deckd-Password"

"""Loads or generates the shared client password; the check itself lives in ``Server``."""
from __future__ import annotations

import logging
import os
import secrets
import stat
import string
from pathlib import Path

log = logging.getLogger("deckd.auth")

PASSWORD_ALPHABET = string.ascii_letters + string.digits
PASSWORD_LENGTH = 32

# A pre-existing file may be stricter (e.g. 0600), never more permissive.
FILE_MODE = 0o640


class PasswordError(RuntimeError):
    pass


def default_password_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "deckd" / "password"


def generate_password() -> str:
    return "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(PASSWORD_LENGTH))


def load_or_create_password(path: Path) -> str:
    """Raises rather than fall back to an unknown secret, so the daemon refuses to start."""
    if path.exists():
        return _read_existing(path)
    return _create(path)


def _read_existing(path: Path) -> str:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as exc:
        raise PasswordError(f"cannot stat password file {path}: {exc}") from exc

    if mode & ~FILE_MODE:
        raise PasswordError(
            f"password file {path} has insecure permissions {oct(mode)}; "
            f"expected {oct(FILE_MODE)} or stricter. Fix with: "
            f"chmod 640 {path}"
        )

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PasswordError(f"cannot read password file {path}: {exc}") from exc

    value = raw.strip()
    if not value:
        raise PasswordError(f"password file {path} is empty")

    log.info("remote-auth password loaded from %s", path)
    return value


def _create(path: Path) -> str:
    password = generate_password()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # O_EXCL: never clobber a file that appeared since the exists() check.
        # The chmod after defeats a permissive umask.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
        try:
            os.write(fd, (password + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        os.chmod(path, FILE_MODE)
    except OSError as exc:
        raise PasswordError(f"cannot create password file {path}: {exc}") from exc

    log.info("generated remote-auth password file %s", path)
    log.warning(
        "\n"
        "==================================================================\n"
        "  deckd generated a remote-access password:\n"
        "\n"
        "      %s\n"
        "\n"
        "  SAVE THIS — it won't be shown again.\n"
        "  Stored (plaintext, mode 0640) at: %s\n"
        "  Every client needs this password — no source-address exemption,\n"
        "  so local (127.0.0.1 / ::1) connections must present it too.\n"
        "  Start with --no-auth to disable auth entirely.\n"
        "==================================================================",
        password,
        path,
    )
    return password

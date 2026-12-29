"""Restrict secret files on POSIX systems and Windows NTFS volumes."""

from __future__ import annotations

import getpass
import os
import stat
import subprocess
from pathlib import Path

from tesla_assistant.errors import AuthError

TOKEN_FILE_MODE = 0o600
TOKEN_DIR_MODE = 0o700


def is_windows() -> bool:
    """Return True on Windows, where POSIX permission bits are not meaningful."""
    return os.name == "nt"


def restrict_path(path: Path, *, directory: bool = False) -> None:
    """Limit *path* to the current user.

    On Linux and macOS this applies mode 0700 for directories and 0600 for files.
    On Windows, POSIX bits are ignored by the OS, so access is limited with an
    NTFS ACL that grants only the current account.
    """
    if is_windows():
        _restrict_windows_acl(path, directory=directory)
        return
    os.chmod(path, TOKEN_DIR_MODE if directory else TOKEN_FILE_MODE)


def assert_private_file(path: Path) -> None:
    """Reject group- or world-readable secret files on POSIX systems.

    Windows reports synthetic modes such as 0o666 because ``os.chmod`` only
    toggles the read-only flag. ACL restriction is applied when the file is
    written, so the POSIX mode check is skipped there.
    """
    if is_windows():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise AuthError(
            f"Token file {path} is too permissive ({oct(mode)}). Expected 0600."
        )


def assert_exact_private_file(path: Path) -> None:
    """Require mode 0600 after writing a secret file on POSIX systems."""
    if is_windows():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode != TOKEN_FILE_MODE:
        raise AuthError(f"Token file permissions must be 0600, found {oct(mode)}.")


def current_windows_account() -> str:
    try:
        completed = subprocess.run(
            ["whoami"],
            capture_output=True,
            text=True,
            check=False,
        )
        account = (completed.stdout or "").strip()
        if completed.returncode == 0 and account:
            return account
    except OSError:
        pass
    username = os.environ.get("USERNAME") or getpass.getuser()
    if not username:
        raise AuthError("Unable to determine the current Windows account for ACL restriction.")
    return username


def _restrict_windows_acl(path: Path, *, directory: bool) -> None:
    account = current_windows_account()
    grant = f"{account}:(OI)(CI)F" if directory else f"{account}:F"
    commands = (
        ["icacls", str(path), "/inheritance:r"],
        ["icacls", str(path), "/grant:r", grant],
    )
    for argv in commands:
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            raise AuthError(
                f"Failed to restrict Windows ACL on {path}: icacls is unavailable."
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise AuthError(
                f"Failed to restrict Windows ACL on {path}"
                + (f": {detail}" if detail else ".")
            )

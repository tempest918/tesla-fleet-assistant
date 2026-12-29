from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from tesla_assistant.auth import TokenSet, exchange_code, load_tokens, save_tokens
from tesla_assistant.errors import AuthError
from tesla_assistant.permissions import (
    assert_exact_private_file,
    assert_private_file,
    restrict_path,
)
from tests.conftest import FakeRequester


class FakeCompleted:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_unix_restrict_path_sets_0600(tmp_path: Path):
    target = tmp_path / "secret.txt"
    target.write_text("secret\n", encoding="utf-8")
    restrict_path(target)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_windows_save_and_load_skip_posix_mode(monkeypatch, settings):
    monkeypatch.setattr("tesla_assistant.permissions.is_windows", lambda: True)
    icacls_calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        icacls_calls.append(list(argv))
        if argv[0] == "whoami":
            return FakeCompleted(stdout="WIN11\\tester\n")
        return FakeCompleted()

    monkeypatch.setattr("tesla_assistant.permissions.subprocess.run", fake_run)
    tokens = TokenSet("access", "refresh", 12345.0)
    save_tokens(settings.token_file, tokens)
    # Windows reports 0o666 even after a private write; loading must still succeed.
    os.chmod(settings.token_file, 0o666)
    loaded = load_tokens(settings.token_file)
    assert loaded.access_token == "access"
    assert any(call[0] == "icacls" for call in icacls_calls)
    assert any("/inheritance:r" in call for call in icacls_calls)
    assert any(any(part.startswith("WIN11\\tester:") for part in call) for call in icacls_calls)


def test_windows_assert_private_file_ignores_0666(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("tesla_assistant.permissions.is_windows", lambda: True)
    target = tmp_path / "tokens.json"
    target.write_text("{}", encoding="utf-8")
    os.chmod(target, 0o666)
    assert_private_file(target)
    assert_exact_private_file(target)


def test_windows_icacls_failure_is_reported(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("tesla_assistant.permissions.is_windows", lambda: True)

    def fake_run(argv, **kwargs):
        if argv[0] == "whoami":
            return FakeCompleted(stdout="WIN11\\tester\n")
        return FakeCompleted(returncode=1, stderr="Access is denied.")

    monkeypatch.setattr("tesla_assistant.permissions.subprocess.run", fake_run)
    target = tmp_path / "tokens.json"
    target.write_text("{}", encoding="utf-8")
    with pytest.raises(AuthError, match="Windows ACL"):
        restrict_path(target)


def test_exchange_preflights_token_store_before_consuming_code(settings, monkeypatch):
    requester = FakeRequester()

    def boom(path):
        raise AuthError("Cannot write the token store")

    monkeypatch.setattr("tesla_assistant.auth.prepare_token_store", boom)
    with pytest.raises(AuthError, match="token store"):
        exchange_code(settings, "auth-code", requester=requester, now=lambda: 1.0)
    assert requester.calls == []


def test_windows_exchange_succeeds_when_stat_reports_0666(monkeypatch, settings):
    monkeypatch.setattr("tesla_assistant.permissions.is_windows", lambda: True)

    def fake_run(argv, **kwargs):
        if argv[0] == "whoami":
            return FakeCompleted(stdout="WIN11\\tester\n")
        return FakeCompleted()

    monkeypatch.setattr("tesla_assistant.permissions.subprocess.run", fake_run)
    requester = FakeRequester()
    requester.queue(
        200,
        {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 3600,
        },
    )
    tokens = exchange_code(settings, "auth-code", requester=requester, now=lambda: 1_000.0)
    assert tokens.access_token == "new-access"
    os.chmod(settings.token_file, 0o666)
    loaded = load_tokens(settings.token_file)
    assert loaded.refresh_token == "new-refresh"

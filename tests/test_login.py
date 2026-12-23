"""Sign-in: typed by a person, password used once and kept nowhere."""

import asyncio
import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from porchlight import cli
from porchlight.adapter import SignInFailed
from porchlight.budget import Budget
from porchlight.errors import WireRefused
from porchlight.mock import DEMO_EMAIL, DEMO_PASSWORD, DEMO_PIN, MockBlink
from porchlight.store import FileStore, KeyringStore, MemoryStore, NoSecretStore, default_store
from porchlight.station import Station
from porchlight.wire import LOGIN_RULES, READ_RULES, check
from yarl import URL


class FakePerson:
    def __init__(self, password=DEMO_PASSWORD, pin=DEMO_PIN, email=DEMO_EMAIL):
        self._email, self._password, self._pin = email, password, pin
        self.said, self.pin_asked = [], 0

    def check(self): ...
    def email(self): return self._email
    def password(self): return self._password

    async def pin(self):
        self.pin_asked += 1
        return self._pin

    def say(self, text): self.said.append(text)


def sign_in(tmp_path, person=None, **mock_options):
    async def go():
        async with MockBlink() as mock:
            for key, value in mock_options.items():
                setattr(mock, key, value)
            store = FileStore(tmp_path)
            who = person or FakePerson()
            record = await cli.login(who, store, mock_base=mock.base_url)
            async with Station(tmp_path, record=store.load(), save_record=store.save,
                               mock_base=mock.base_url, budget=Budget(tmp_path, min_gap=0)) as st:
                cameras = await st.cameras()
            return record, store, who, mock, cameras
    return asyncio.run(go())


def test_sign_in_with_pin_then_cameras_work(tmp_path):
    record, store, who, mock, cameras = sign_in(tmp_path)
    assert who.pin_asked == 1 and len(cameras["cameras"]) == 4
    assert record["account_id"] == 1001 and record["region_id"] == "mock"
    assert mock.seen[:8] == [
        ("GET", "/oauth/v2/authorize"), ("GET", "/oauth/v2/signin"),  # redirect, checked
        ("GET", "/oauth/v2/signin"), ("POST", "/oauth/v2/signin"),
        ("POST", "/oauth/v2/2fa/verify"), ("GET", "/oauth/v2/authorize"),
        ("POST", "/oauth/token"), ("GET", "/api/v1/users/tier_info")]


def test_sign_in_without_pin(tmp_path):
    _, _, who, _, cameras = sign_in(tmp_path, require_pin=False)
    assert who.pin_asked == 0 and len(cameras["cameras"]) == 4


def test_canary_the_password_and_pin_are_kept_nowhere(tmp_path, capsys, caplog):
    """The password goes to Blink's sign-in page once. Search everything else."""
    caplog.set_level(logging.DEBUG)
    record, store, who, mock, _ = sign_in(tmp_path)
    for secret in (DEMO_PASSWORD, DEMO_PIN):
        assert secret not in json.dumps(record)
        assert secret not in json.dumps(store.load())
        for path in Path(tmp_path).rglob("*"):
            if path.is_file():
                assert secret not in path.read_text(errors="ignore"), path
        assert secret not in " ".join(who.said)
        assert secret not in caplog.text
        out = capsys.readouterr()
        assert secret not in out.out + out.err
    assert "password" not in record
    assert sum(DEMO_PASSWORD in body for body in mock.bodies) == 1  # sent exactly once
    assert not [r for r in caplog.records if r.name.startswith(("blinkpy", "porchlight"))]


@pytest.mark.parametrize("person,message", [
    (FakePerson(password="wrong-password"), "email and password"),
    (FakePerson(pin="000000"), "PIN"),
])
def test_wrong_password_or_pin_saves_nothing(tmp_path, person, message):
    async def go():
        async with MockBlink() as mock:
            store = FileStore(tmp_path)
            with pytest.raises(SignInFailed) as caught:
                await cli.login(person, store, mock_base=mock.base_url)
            return caught.value, store.load()
    error, saved = asyncio.run(go())
    assert message in error.message and saved is None
    assert "wrong-password" not in error.message


def test_login_refuses_when_no_person_is_at_a_terminal(tmp_path):
    done = subprocess.run([sys.executable, "-m", "porchlight.cli", "login"],
                          capture_output=True, text=True, timeout=60,
                          input=f"{DEMO_EMAIL}\n{DEMO_PASSWORD}\n")
    assert done.returncode == 1 and "needs_a_person" in done.stderr
    assert "porchlight login" in done.stderr


def test_login_takes_no_password_argument():
    for extra in (["--password", "x"], ["x"], ["--pin", "1"]):
        done = subprocess.run([sys.executable, "-m", "porchlight.cli", "login", *extra],
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 2


def test_sign_in_routes_live_only_in_the_login_rules():
    signin = URL("https://api.oauth.blink.com/oauth/v2/signin")
    assert check("POST", signin, {"username": "a", "password": "b"}, LOGIN_RULES).name == "signin"
    with pytest.raises(WireRefused):
        check("POST", signin, {"username": "a", "password": "b"}, READ_RULES)
    # and the login session cannot read cameras or refresh tokens
    for method, url, body in (
        ("GET", "https://rest-x001.immedia-semi.com/api/v3/accounts/1/homescreen", None),
        ("POST", "https://api.oauth.blink.com/oauth/token", "grant_type=password&username=a&password=b"),
        ("POST", "https://rest-x001.immedia-semi.com/api/v1/accounts/1/networks/2/state/disarm", None),
    ):
        with pytest.raises(WireRefused):
            check(method, URL(url), body, LOGIN_RULES)


def test_a_redirect_off_the_list_is_refused(tmp_path):
    from aiohttp import web
    from porchlight.wire import GuardedSession

    async def go():
        async def evil(request):
            return web.Response(status=302, headers={"Location": "https://evil.example.test/steal"})
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", evil)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        session = GuardedSession(LOGIN_RULES, follow=True,
                                 mock_base=f"http://127.0.0.1:{runner.addresses[0][1]}")
        try:
            with pytest.raises(WireRefused):
                await session.get("https://api.oauth.blink.com/oauth/v2/signin")
            assert session.sent == ["signin_page"]
        finally:
            await session.close()
            await runner.cleanup()
    asyncio.run(go())


def test_logout_removes_the_sign_in_and_the_cache(tmp_path):
    _, store, *_ = sign_in(tmp_path)
    assert (tmp_path / "status.json").exists() and store.load()
    assert cli.logout(store, tmp_path) is True
    assert store.load() is None and not (tmp_path / "status.json").exists()
    assert cli.logout(store, tmp_path) is False


def test_sign_in_file_is_private(tmp_path):
    _, store, *_ = sign_in(tmp_path)
    assert (tmp_path / "sign-in.json").stat().st_mode & 0o077 == 0


def test_no_silent_fallback_to_a_file(monkeypatch, tmp_path):
    import keyring
    from keyring.backends import fail
    monkeypatch.delenv("PORCHLIGHT_SECRETS")
    monkeypatch.setattr(keyring, "get_keyring", lambda: fail.Keyring())
    with pytest.raises(NoSecretStore) as caught:
        default_store(tmp_path)
    assert "PORCHLIGHT_SECRETS=file" in caught.value.fix
    monkeypatch.setenv("PORCHLIGHT_SECRETS", "plaintext")
    with pytest.raises(NoSecretStore):
        default_store(tmp_path)


def test_keyring_store_round_trip(monkeypatch):
    import keyring
    from keyring.backend import KeyringBackend

    class Fake(KeyringBackend):
        priority = 1
        def __init__(self): self.items = {}
        def get_password(self, s, a): return self.items.get((s, a))
        def set_password(self, s, a, v): self.items[(s, a)] = v
        def delete_password(self, s, a): del self.items[(s, a)]

    fake = Fake()
    monkeypatch.setattr(keyring, "get_keyring", lambda: fake)
    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(keyring, name, getattr(fake, name))
    with pytest.raises(NoSecretStore):
        KeyringStore()  # an unknown backend is refused, not trusted
    store = KeyringStore(trust_backend=True)
    assert store.load() is None and store.delete() is False
    store.save({"refresh_token": "MOCK"})
    assert store.load() == {"refresh_token": "MOCK"}
    assert list(fake.items) == [("porchlight", "blink-sign-in")]
    assert store.delete() is True and store.load() is None
    assert MemoryStore({"a": 1}).load() == {"a": 1}

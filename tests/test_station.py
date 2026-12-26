"""Real blinkpy, through the guarded session, against the mock on this machine."""

import asyncio
import json

import pytest

from porchlight.budget import Budget
from porchlight.errors import (BlinkChanged, BlinkUnreachable, NotSignedIn, RateLimited,
                               UnknownCamera)
from porchlight.mock import DEMO_RECORD, MockBlink
from porchlight.station import Station, normalise, slug


def station_for(mock, home, saved=None, record=None, **kw):
    return Station(home, record=dict(record or DEMO_RECORD), mock_base=mock.base_url,
                   save_record=(saved.append if saved is not None else None),
                   budget=kw.pop("budget", None) or Budget(home, min_gap=0), **kw)


def run(coro):
    return asyncio.run(coro)


def test_cameras_from_both_kinds_of_system(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            result = await station.cameras()
            return result, mock.seen, station.session.sent
    result, seen, sent = run(go())
    assert [c["key"] for c in result["cameras"]] == [
        "maple-house/front-door", "maple-house/back-yard",
        "cedar-cabin/woodshed", "cedar-cabin/kitchen"]
    assert result["source"] == "blink" and result["age_seconds"] == 0
    # exactly three requests, none of them a sign-in or a command
    assert seen == [("POST", "/oauth/token"), ("GET", "/api/v1/users/tier_info"),
                    ("GET", "/api/v3/accounts/1001/homescreen"),
                    ("GET", "/api/v1/accounts/1001/networks/5001/sync_modules/7001/local_storage/status"),
                    ("GET", "/api/v1/accounts/1001/networks/5002/sync_modules/7002/local_storage/status")]
    assert sent == ["token_refresh", "tier_info", "homescreen", "storage_status", "storage_status"]


def test_status_shows_armed_state_and_both_storage_modes(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            return await station.status()
    nets = {n["name"]: n for n in run(go())["networks"]}
    assert nets["Maple House"]["armed"] is True and nets["Cedar Cabin"]["armed"] is False
    assert nets["Maple House"]["sync_modules"][0]["local_storage"] == "unavailable"
    assert nets["Cedar Cabin"]["sync_modules"][0]["local_storage"] == "active"


def test_second_read_comes_from_the_cache_and_says_its_age(tmp_path):
    now = [1_000_000.0]

    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, clock=lambda: now[0]) as st:
            first = await st.status()
            now[0] += 30
            second = await st.status()
            now[0] += 60
            third = await st.status()
            return first, second, third, [p for _, p in mock.seen if p.endswith("homescreen")]
    first, second, third, home_calls = run(go())
    assert (first["source"], second["source"], third["source"]) == ("blink", "cache", "blink")
    assert second["age_seconds"] == 30 and len(home_calls) == 2
    assert (tmp_path / "status.json").stat().st_mode & 0o077 == 0


def test_rotated_refresh_token_is_saved_and_no_password_is_ever_kept(tmp_path):
    saved = []

    async def go():
        async with MockBlink() as mock:
            async with station_for(mock, tmp_path, saved, record={**DEMO_RECORD, "password": "hunter2"}) as st:
                await st.status()
            # a new process with the saved record works; the old token would not
            async with station_for(mock, tmp_path / "b", record=saved[-1]) as again:
                await again.status()
            return mock.issued
    assert run(go()) == 1  # the second process reused the saved access token
    assert saved[0]["refresh_token"] == "MOCK-REFRESH-2"
    assert saved[-1]["region_id"] == "mock" and saved[-1]["account_id"] == 1001
    assert all("password" not in record for record in saved)
    assert "hunter2" not in json.dumps(saved)


def test_token_expiring_mid_session_is_refreshed_without_asking(tmp_path, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("porchlight asked for input"))

    async def go():
        async with MockBlink(expires_in=1) as mock, station_for(mock, tmp_path) as station:
            await station.status(max_age=0)
            await station.status(max_age=0)
            return mock.issued
    assert run(go()) >= 2  # refreshed again, by porchlight, with no prompt


def test_refused_sign_in_is_not_signed_in_and_never_falls_back_to_a_password(tmp_path):
    async def go():
        async with MockBlink() as mock:
            record = {**DEMO_RECORD, "refresh_token": "REVOKED", "password": "hunter2"}
            async with station_for(mock, tmp_path, record=record) as station:
                with pytest.raises(NotSignedIn) as caught:
                    await station.status()
            return caught.value, mock.seen
    error, seen = run(go())
    assert "login" in error.fix and seen == [("POST", "/oauth/token")]


def test_no_record_means_not_signed_in_and_no_request(tmp_path):
    async def go():
        async with Station(tmp_path) as station:
            with pytest.raises(NotSignedIn):
                await station.cameras()
            return station.session
    assert run(go()) is None


@pytest.mark.parametrize("fault,error", [(500, BlinkUnreachable), (429, BlinkUnreachable),
                                         (403, BlinkChanged), ("garbage", BlinkChanged),
                                         (401, NotSignedIn)])
def test_home_screen_failures_are_typed(tmp_path, fault, error):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            mock.fail["/homescreen"] = fault
            with pytest.raises(error):
                await station.status()
    run(go())


def test_changed_shape_is_blink_changed(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            mock.homescreen["cameras"][0].pop("network_id")
            with pytest.raises(BlinkChanged):
                await station.status()
            mock.homescreen.pop("networks")
            with pytest.raises(BlinkChanged):
                await station.status()
    run(go())


def test_spent_budget_stops_the_call_before_blink_hears_it(tmp_path):
    async def go():
        async with MockBlink() as mock:
            budget = Budget(tmp_path, min_gap=0, per_hour=5)
            async with station_for(mock, tmp_path, budget=budget) as station:
                await station.status()
                with pytest.raises(RateLimited):
                    await station.status(max_age=0)
            return len(mock.seen)
    assert run(go()) == 5


def test_unknown_camera(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            assert (await station.camera("cedar-cabin/kitchen"))["kind"] == "mini"
            with pytest.raises(UnknownCamera):
                await station.camera("maple-house/garage")
    run(go())


def test_slug_and_normalise_tolerate_odd_names():
    assert slug("Front Door (new!)") == "front-door-new" and slug("***") == "unnamed"
    assert normalise({"networks": []}) == []


def test_names_from_the_account_cannot_carry_escape_sequences(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            mock.homescreen["cameras"][0]["name"] = "Front\x1b[2J\x07 Door\n" + "x" * 200
            mock.homescreen["cameras"][0]["battery"] = {"not": "text"}
            mock.homescreen["cameras"][0]["signals"]["temp"] = "\x1b[31m"
            return (await station.cameras())["cameras"][0]
    cam = run(go())
    assert "\x1b" not in cam["name"] and "\n" not in cam["name"] and len(cam["name"]) <= 80
    assert cam["temperature_f"] is None and "\x1b" not in str(cam["battery"])


def test_region_lookup_refused_is_not_signed_in(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            mock.fail["/tier_info"] = 401
            with pytest.raises(NotSignedIn):
                await station.status()
    run(go())


def test_state_files_and_locks_are_private_and_temp_files_are_not_reused(tmp_path):
    from porchlight import paths
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            await station.status()
    run(go())
    for path in tmp_path.iterdir():
        assert path.stat().st_mode & 0o077 == 0, path.name
    target = tmp_path / "x.json"
    (tmp_path / "decoy").write_text("other")
    paths.write_private(target, "one")
    paths.write_private(target, "two")
    assert target.read_text() == "two" and not list(tmp_path.glob("*.tmp"))


def test_status_reports_each_usb_drive_and_skips_an_offline_module(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            mock.usb[7002].update(usb_storage_used=100, usb_storage_full=True)
            mock.homescreen["sync_modules"][0]["status"] = "offline"
            return await station.status(), station.session.sent
    status, sent = run(go())
    nets = {n["name"]: n for n in status["networks"]}
    assert nets["Cedar Cabin"]["sync_modules"][0]["usb"] == {
        "state": "active", "used_percent": 100, "full": True}
    assert nets["Maple House"]["sync_modules"][0]["usb"] is None
    assert sent.count("storage_status") == 1  # the offline module was not asked


def test_a_usb_report_blink_will_not_give_does_not_break_status(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            mock.fail["/local_storage/status"] = 404
            first = await station.status()
            mock.fail["/local_storage/status"] = "garbage"
            return first, await station.status(max_age=0)
    for status in run(go()):
        assert all(m["usb"] is None for n in status["networks"] for m in n["sync_modules"])
        assert len(status["networks"]) == 2

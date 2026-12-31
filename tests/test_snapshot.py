"""Pictures: off by default, the cached picture only, saved where only the owner can read."""

import asyncio
import json
import os
import stat
import subprocess
import sys

import pytest

from porchlight.budget import Budget
from porchlight.errors import BlinkChanged, NoPicture, PicturesOff, UnknownCamera
from porchlight.mock import DEMO_RECORD, PICTURE_TS, SYNTHETIC_JPEG, MockBlink
from porchlight.station import Station, picture_addresses

CAMERA = "maple-house/front-door"


def station_for(mock, home, **kw):
    return Station(home, record=dict(DEMO_RECORD), mock_base=mock.base_url,
                   budget=Budget(home, min_gap=0), **kw)


def run(coro):
    return asyncio.run(coro)


def test_pictures_are_off_until_the_owner_turns_them_on(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            assert station.pictures_on() is False
            with pytest.raises(PicturesOff) as refused:
                await station.snapshot(CAMERA)
            return refused.value, mock.seen
    error, seen = run(go())
    assert seen == []  # nothing was asked of Blink
    assert "porchlight pictures on" in error.message and "cannot change this" in error.message
    assert not (tmp_path / "pictures").exists()


def test_snapshot_saves_the_picture_blink_already_holds(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            station.set_pictures(True)
            first = await station.snapshot(CAMERA)
            calls = len(mock.seen)
            second = await station.snapshot(CAMERA)
            return first, second, calls, mock.seen, station.session.sent
    first, second, calls, seen, sent = run(go())
    saved = tmp_path / "pictures" / "maple-house" / "front-door.jpg"
    assert first["path"] == str(saved) and saved.read_bytes() == SYNTHETIC_JPEG
    assert first["source"] == "blink" and first["fresh"] is False
    assert first["taken_at"] == "2026-01-10T18:00:00Z" and first["bytes"] == len(SYNTHETIC_JPEG)
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert stat.S_IMODE(saved.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "pictures").stat().st_mode) == 0o700
    # every request was a read; the camera was never told to take a picture
    assert sent == ["token_refresh", "tier_info", "homescreen", "storage_status", "storage_status",
                    "thumbnail"]
    assert all(method == "GET" or path == "/oauth/token" for method, path in seen)
    # the same picture again costs no call at all
    assert second["source"] == "disk" and len(seen) == calls


def test_a_newer_picture_is_fetched_again(tmp_path):
    now = [float(PICTURE_TS) + 100]

    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, clock=lambda: now[0]) as st:
            st.set_pictures(True)
            await st.snapshot(CAMERA)
            cam = mock.homescreen["cameras"][0]
            cam["thumbnail"] = cam["thumbnail"].replace(str(PICTURE_TS), str(PICTURE_TS + 500))
            now[0] += 600  # past the status cache
            return await st.snapshot(CAMERA)
    again = run(go())
    assert again["source"] == "blink" and again["taken_at"] == "2026-01-10T18:08:20Z"
    assert again["age_seconds"] == 200


def test_unknown_camera_and_missing_picture(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            station.set_pictures(True)
            with pytest.raises(UnknownCamera):
                await station.snapshot("maple-house/nope")
            mock.fail["/thumbnail/thumbnail.jpg"] = 404
            with pytest.raises(NoPicture):
                await station.snapshot(CAMERA)
    run(go())


@pytest.mark.parametrize("address", [
    "https://example.test/x.jpg",
    "@example.test/api/v3/media/accounts/1/networks/2/catalina/3/thumbnail/thumbnail.jpg?ts=1&ext=",
    "/api/v3/media/accounts/1001/networks/5001/catalina/9001/thumbnail/thumbnail.jpg?ts=1&ext=&x=1",
    "/api/v3/media/accounts/1001/networks/5001/catalina/9001/../../../../x?ts=1&ext=",
    "/network/5001/camera/9001/thumbnail", None, 7,
])
def test_a_picture_address_in_any_other_shape_is_never_requested(tmp_path, address):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            station.set_pictures(True)
            mock.homescreen["cameras"][0]["thumbnail"] = address
            with pytest.raises(NoPicture):
                await station.snapshot(CAMERA)
            return station.session.sent
    assert "thumbnail" not in run(go())


def test_an_answer_that_is_not_a_picture_is_not_saved(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            station.set_pictures(True)
            mock.picture = b"<html>sign in</html>"
            with pytest.raises(BlinkChanged):
                await station.snapshot(CAMERA)
            mock.picture = b"\xff\xd8\xff" + b"0" * (9 * 1024 * 1024)
            with pytest.raises(BlinkChanged):
                await station.snapshot(CAMERA)
    run(go())
    assert not list((tmp_path / "pictures").rglob("*.jpg"))


def test_picture_addresses_are_not_in_what_status_returns(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as station:
            return await station.status(), await station.cameras()
    status, cameras = run(go())
    assert "thumbnail" not in json.dumps([status, cameras])
    assert len(picture_addresses(MockBlink().homescreen)) == 4


def test_a_demo_station_has_pictures_without_a_switch(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, synthetic=True) as station:
            return await station.snapshot("cedar-cabin/kitchen")
    assert run(go())["bytes"] == len(SYNTHETIC_JPEG)


def porchlight(*args):
    return subprocess.run([sys.executable, "-m", "porchlight.cli", *args], capture_output=True,
                          text=True, timeout=60, stdin=subprocess.DEVNULL)


def test_only_a_person_at_a_terminal_can_turn_pictures_on():
    assert json.loads(porchlight("pictures", "--json").stdout) == {"pictures": "off"}
    refused = porchlight("pictures", "on")
    assert refused.returncode == 1 and "needs_a_person" in refused.stderr
    assert json.loads(porchlight("pictures", "--json").stdout) == {"pictures": "off"}
    assert not os.path.exists(os.path.join(os.environ["PORCHLIGHT_HOME"], "pictures.on"))


def test_logout_removes_saved_pictures(tmp_path):
    from porchlight.cli import logout
    from porchlight.store import MemoryStore

    (tmp_path / "pictures" / "a").mkdir(parents=True)
    (tmp_path / "pictures" / "a" / "b.jpg").write_bytes(b"x")
    logout(MemoryStore({"refresh_token": "x"}), tmp_path)
    assert not (tmp_path / "pictures").exists()


def test_logout_turns_pictures_and_controls_back_off(tmp_path):
    from porchlight.cli import logout
    from porchlight.store import MemoryStore

    for switch in ("pictures.on", "controls.on"):
        (tmp_path / switch).write_text("")
    logout(MemoryStore({"refresh_token": "x"}), tmp_path)
    assert not (tmp_path / "pictures.on").exists()
    assert not (tmp_path / "controls.on").exists()

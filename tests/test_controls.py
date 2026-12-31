"""Arming and disarming: off by default, named twice, and never on the everyday wire list."""

import asyncio
import json
import os
import subprocess
import sys

import pytest

from porchlight.budget import Budget
from porchlight.errors import ControlsOff, NoUsbDrive, SyncModuleOffline, UnknownSystem, WireRefused
from porchlight.mock import DEMO_RECORD, MockBlink
from porchlight.station import Station
from porchlight.wire import ARM_RULES, READ_RULES, USB_ERASE_RULES, check


def station_for(mock, home, **kw):
    return Station(home, record=dict(DEMO_RECORD), mock_base=mock.base_url,
                   budget=Budget(home, min_gap=0), **kw)


def run(coro):
    return asyncio.run(coro)


def test_controls_are_off_until_the_owner_turns_them_on(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + ARM_RULES) as st:
            with pytest.raises(ControlsOff):
                await st.set_armed("cedar-cabin", True)
            return mock.seen, mock.homescreen["networks"][1]["armed"]
    seen, armed = run(go())
    assert seen == [] and armed is False


def test_arm_and_disarm_change_one_system_and_the_next_read_is_fresh(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + ARM_RULES) as st:
            st.set_controls(True)
            first = await st.set_armed("cedar-cabin", True)
            after = await st.status()
            second = await st.set_armed("maple-house", False)
            return first, second, after, mock.homescreen["networks"], st.session.sent
    first, second, after, nets, sent = run(go())
    assert first == {"system": "cedar-cabin", "requested": "armed", "was": "disarmed"}
    assert second == {"system": "maple-house", "requested": "disarmed", "was": "armed"}
    assert after["source"] == "blink"
    assert {n["name"]: n["armed"] for n in after["networks"]} == {"Maple House": True, "Cedar Cabin": True}
    assert [n["armed"] for n in nets] == [False, True]
    assert sent.count("arm") == 1 and sent.count("disarm") == 1


def test_an_everyday_station_cannot_arm_even_with_controls_on(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as st:
            st.set_controls(True)
            with pytest.raises(WireRefused):
                await st.set_armed("cedar-cabin", True)
            with pytest.raises(UnknownSystem):
                await st.set_armed("nowhere", True)
            return mock.homescreen["networks"][1]["armed"], mock.seen
    armed, seen = run(go())
    assert armed is False and not any(path.endswith("/arm") for _m, path in seen)


def porchlight(*args):
    return subprocess.run([sys.executable, "-m", "porchlight.cli", *args], capture_output=True,
                          text=True, timeout=60, stdin=subprocess.DEVNULL)


def test_command_line_needs_the_name_twice_and_controls_on():
    assert json.loads(porchlight("controls", "--json").stdout) == {"controls": "off"}
    assert "needs_a_person" in porchlight("controls", "on").stderr
    assert "needs_confirmation" in porchlight("disarm", "maple-house").stderr
    assert "needs_confirmation" in porchlight("disarm", "maple-house", "--confirm", "cedar-cabin").stderr
    # erase cannot be undone: --confirm is not enough, a person types the name
    assert "needs_a_person" in porchlight("erase-usb", "maple-house").stderr
    assert "needs_a_person" in porchlight("erase-usb", "maple-house", "--confirm", "maple-house").stderr
    refused = porchlight("disarm", "maple-house", "--confirm", "maple-house", "--json")
    assert refused.returncode == 1
    # nothing is sent while there is no sign-in and controls are off
    assert json.loads(refused.stdout)["error"] in ("controls_off", "not_signed_in")
    assert not os.path.exists(os.path.join(os.environ["PORCHLIGHT_HOME"], "controls.on"))


def test_the_mcp_server_offers_no_arm_or_disarm_tool():
    from porchlight import mcp
    assert [tool["name"] for tool in mcp.TOOLS] == ["blink_list_cameras", "blink_get_status"]
    assert all(tool["annotations"]["readOnlyHint"] for tool in mcp.TOOLS)


def test_erase_usb_needs_controls_and_deletes_clips_on_one_system_only(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + USB_ERASE_RULES) as st:
            with pytest.raises(ControlsOff):
                await st.erase_usb("cedar-cabin")
            assert mock.seen == []
            st.set_controls(True)
            result = await st.erase_usb("cedar-cabin")
            after = await st.status()
            with pytest.raises(WireRefused):  # this station holds no arm rule
                await st.set_armed("cedar-cabin", True)
            return result, after, mock.seen, st.session.sent
    result, after, seen, sent = run(go())
    assert result["usb_before"] == [{"state": "active", "used_percent": 37, "full": False}]
    usb = {n["key"]: n["sync_modules"][0]["usb"]["used_percent"] for n in after["networks"]}
    assert usb == {"maple-house": 0, "cedar-cabin": 0} and after["source"] == "blink"
    deletes = [path for method, path in seen if method == "DELETE"]
    assert deletes == ["/api/v1/accounts/1001/networks/5002/sync_modules/7002/local_storage"]
    assert sent.count("usb_delete_all") == 1


def test_erase_usb_refuses_an_offline_module_and_an_everyday_station(tmp_path):
    async def go():
        async with MockBlink() as mock:
            mock.homescreen["sync_modules"][1]["status"] = "offline"
            async with station_for(mock, tmp_path, rules=READ_RULES + USB_ERASE_RULES) as st:
                st.set_controls(True)
                with pytest.raises(SyncModuleOffline):
                    await st.erase_usb("cedar-cabin")
            seen = list(mock.seen)
        async with MockBlink() as mock, station_for(mock, tmp_path / "b") as st:
            st.set_controls(True)
            with pytest.raises(WireRefused):
                await st.erase_usb("cedar-cabin")
            return [m for m, _p in seen + mock.seen]
    assert "DELETE" not in run(go())


def test_formatting_a_drive_is_on_no_list():
    from yarl import URL
    base = "https://rest-x001.immedia-semi.com/api/v1/accounts/1/networks/2/sync_modules/3/local_storage"
    every = READ_RULES + ARM_RULES + USB_ERASE_RULES
    assert check("DELETE", URL(base), None, every).name == "usb_delete_all"
    for method, url in (("POST", base + "/format"), ("POST", base + "/eject"), ("POST", base),
                        ("DELETE", base + "/status"), ("DELETE", base.rsplit("/", 2)[0])):
        with pytest.raises(WireRefused):
            check(method, URL(url), None, every)
    with pytest.raises(WireRefused):
        check("DELETE", URL(base), None, READ_RULES + ARM_RULES)


def test_two_systems_that_reduce_to_one_key_get_keys_of_their_own(tmp_path):
    async def go():
        async with MockBlink() as mock:
            mock.homescreen["networks"][0]["name"] = "Cedar-Cabin"  # 5001; 5002 is "Cedar Cabin"
            async with station_for(mock, tmp_path,
                                   rules=READ_RULES + ARM_RULES + USB_ERASE_RULES) as st:
                st.set_controls(True)
                status = await st.status()
                with pytest.raises(UnknownSystem):
                    await st.erase_usb("cedar-cabin")
                with pytest.raises(UnknownSystem):
                    await st.set_armed("cedar-cabin", False)
                await st.erase_usb("cedar-cabin-5002")
                return status, mock.seen
    status, seen = run(go())
    assert [n["key"] for n in status["networks"]] == ["cedar-cabin-5001", "cedar-cabin-5002"]
    assert all(c["key"].startswith(n["key"] + "/") for n in status["networks"] for c in n["cameras"])
    changes = [(m, p) for m, p in seen if m in ("POST", "DELETE") and "/networks/" in p]
    assert changes == [("DELETE", "/api/v1/accounts/1001/networks/5002/sync_modules/7002/local_storage")]


def test_two_cameras_with_one_name_get_keys_of_their_own():
    from porchlight.station import normalise, picture_addresses
    home = {"networks": [{"id": 1, "name": "家"}, {"id": 2, "name": "別荘"}],
            "cameras": [{"id": 11, "network_id": 1, "name": "Door"},
                        {"id": 12, "network_id": 1, "name": "door!"},
                        {"id": 13, "network_id": 2, "name": "Door"}]}
    keys = [c["key"] for n in normalise(home) for c in n["cameras"]]
    assert keys == ["unnamed-1/door-11", "unnamed-1/door-12", "unnamed-2/door"]
    assert picture_addresses(home) == {}


def test_erase_usb_leaves_a_module_with_no_drive_alone(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path,
                                                    rules=READ_RULES + USB_ERASE_RULES) as st:
            st.set_controls(True)
            with pytest.raises(NoUsbDrive):
                await st.erase_usb("maple-house")
            return [m for m, _p in mock.seen]
    assert "DELETE" not in run(go())


def test_a_cache_dated_in_the_future_is_not_used(tmp_path):
    now = [1_000_000.0]

    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, clock=lambda: now[0]) as st:
            await st.status()
            now[0] -= 3600  # the clock steps back: the cache is now from the future
            stale = await st.status()
            again = await st.status()
            fresh = await st.status(max_age=0)
            return stale["source"], again["source"], fresh["source"]
    assert run(go()) == ("blink", "cache", "blink")


def test_logout_removes_a_linked_pictures_folder_without_following_it(tmp_path):
    from porchlight.cli import logout
    from porchlight.store import MemoryStore

    outside = tmp_path / "outside"; outside.mkdir()
    (outside / "keep.jpg").write_bytes(b"x")
    home = tmp_path / "home"; home.mkdir()
    (home / "pictures").symlink_to(outside)
    logout(MemoryStore({"refresh_token": "x"}), home)
    assert not (home / "pictures").exists() and not (home / "pictures").is_symlink()
    assert (outside / "keep.jpg").exists()

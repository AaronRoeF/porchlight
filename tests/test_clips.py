"""Clips: the list of what Blink recorded, read with one call, on its own wire rule."""

import asyncio
import calendar
import json
import subprocess
import sys

import pytest
from yarl import URL

from porchlight.budget import Budget
from porchlight.errors import BlinkChanged, WireRefused
from porchlight.mock import DEMO_RECORD, MockBlink
from porchlight.station import Station
from porchlight.wire import ARM_RULES, CLIP_RULES, READ_RULES, USB_ERASE_RULES, check

NOW = calendar.timegm((2026, 1, 10, 18, 0, 0))  # the mock's clips are from the hour before
REST = "https://rest-x001.immedia-semi.com"


def station_for(mock, home, **kw):
    return Station(home, record=dict(DEMO_RECORD), mock_base=mock.base_url,
                   budget=Budget(home, min_gap=0), clock=lambda: NOW, **kw)


def run(coro):
    return asyncio.run(coro)


def test_clips_lists_what_blink_recorded_with_one_call(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + CLIP_RULES) as st:
            result = await st.clips(60)
            return result, mock.seen, st.session.sent
    result, seen, sent = run(go())
    assert result["since"] == "2026-01-10T17:00:00Z" and result["more"] is False
    assert [(c["camera"], c["seconds"], c["detected"]) for c in result["clips"]] == [
        ("maple-house/front-door", 20, ["person"]),
        ("maple-house/back-yard", 8, []),
        ("maple-house/front-door", 12, ["person"])]
    assert sent.count("clip_list") == 1 and "homescreen" not in sent
    assert [m for m, p in seen if p.endswith("/media")] == ["POST"]


def test_clips_returns_no_address_of_a_clip_or_its_picture(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + CLIP_RULES) as st:
            return await st.clips(60)
    text = json.dumps(run(go()))
    assert "contents" not in text and "/api/" not in text and "1001" not in text


def test_a_shorter_window_asks_for_less(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + CLIP_RULES) as st:
            return await st.clips(10)
    result = run(go())
    assert result["since"] == "2026-01-10T17:50:00Z" and len(result["clips"]) == 1


def test_an_everyday_station_cannot_list_clips(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path) as st:
            with pytest.raises(WireRefused):
                await st.clips(60)
            return mock.seen
    assert not any(path.endswith("/media") for _m, path in run(go()))


def test_a_changed_answer_is_named_not_guessed(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + CLIP_RULES) as st:
            del mock.clips[0]["created_at"]
            mock.clips[0]["created_at"] = "2026-01-10T17:59:00+00:00"
            del mock.clips[0]["id"]
            with pytest.raises(BlinkChanged):
                await st.clips(60)
    run(go())


@pytest.mark.parametrize("bad", ["x", None, 5, {"id": float("inf"), "created_at": "2026-01-10T17:59:00+00:00"},
                                 {"id": 1, "created_at": None}])
def test_an_entry_in_an_unknown_shape_is_blink_changed_not_a_crash(tmp_path, bad):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + CLIP_RULES) as st:
            adapter = await st._blink()

            async def odd(_since):
                return {"media": [bad]}
            adapter.clip_list = odd
            with pytest.raises(BlinkChanged):
                await st.clips(60)
    run(go())


def test_long_lists_and_long_names_are_cut_and_more_is_said(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + CLIP_RULES) as st:
            adapter = await st._blink()
            entry = {"id": 1, "created_at": "2026-01-10T17:59:00+00:00", "device_name": "a" * 5000,
                     "network_name": "b", "clip_length": float("nan"), "cv_detection": ["x"] * 50}

            async def many(_since):
                return {"media": [dict(entry, id=n) for n in range(300)]}
            adapter.clip_list = many
            return await st.clips(60)
    result = run(go())
    assert len(result["clips"]) == 200 and result["more"] is True
    first = result["clips"][0]
    assert len(first["camera"]) < 200 and first["seconds"] is None and len(first["detected"]) == 8


def test_odd_dates_print_as_given(capsys):
    from porchlight.cli import print_clips
    print_clips({"minutes": 121, "budget_left_this_hour": 1, "clips": [
        {"at": "0001-01-01T00:00:00+00:00", "camera": "a/b", "seconds": None, "detected": []},
        {"at": "not a date", "camera": "a/b", "seconds": 3, "detected": ["person"]}]})
    out = capsys.readouterr().out
    assert "not a date" in out and "2 hours" in out


LIST = f"{REST}/api/v4/accounts/1001/media"


@pytest.mark.parametrize("url", [
    f"{LIST}?start_time=2026-01-10T17:00:00Z",
])
def test_the_clip_rule_permits_only_the_list(url):
    assert check("POST", URL(url), None, CLIP_RULES).name == "clip_list"


@pytest.mark.parametrize("method,url", [
    ("POST", f"{LIST}/EVM-3001/video/contents"),       # a clip itself
    ("GET", f"{LIST}/EVM-3001/video/contents"),
    ("GET", f"{LIST}/EVM-3001/thumbnail/contents"),
    ("POST", f"{LIST}/delete"),
    ("DELETE", LIST),
    ("GET", f"{LIST}?start_time=2026-01-10T17:00:00Z"),
    ("POST", f"{LIST}?start_time=2026-01-10T17:00:00Z&x=1"),
    ("POST", f"{LIST}?start_time=now"),
    ("POST", f"{LIST}?start_time=2026-01-10T17:00:00%2B0000"),
    ("POST", f"{LIST}?pagination_key=5"),
    ("POST", LIST),                                     # no start_time
    ("POST", f"{LIST}?start_time=2026-01-10T17:00:00Z&start_time=2026-01-09T17:00:00Z"),
    ("POST", f"{REST}/api/v4/accounts/1001/media/"),
])
def test_the_clip_rule_refuses_everything_near_it(method, url):
    with pytest.raises(WireRefused):
        check(method, URL(url), None, READ_RULES + CLIP_RULES)


def test_the_clip_rule_is_on_no_other_list():
    url = URL(f"{LIST}?start_time=2026-01-10T17:00:00Z")
    with pytest.raises(WireRefused):
        check("POST", url, None, READ_RULES + ARM_RULES + USB_ERASE_RULES)


def test_the_mcp_server_offers_no_clip_tool():
    from porchlight import mcp
    assert [tool["name"] for tool in mcp.TOOLS] == ["blink_list_cameras", "blink_get_status"]


def test_command_line_clips_needs_a_sign_in(tmp_path):
    import os
    env = dict(os.environ, PORCHLIGHT_HOME=str(tmp_path), PORCHLIGHT_SECRETS="file")
    out = subprocess.run([sys.executable, "-m", "porchlight.cli", "clips", "--person", "--json"],
                         capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, env=env)
    assert out.returncode == 1 and json.loads(out.stdout)["error"] == "not_signed_in"


def test_a_next_page_named_by_blink_is_not_more_clips(tmp_path):
    """Blink names a next page whenever a page has any clip; only a full page means more."""
    import asyncio
    from porchlight.budget import Budget
    from porchlight.mock import DEMO_RECORD, MockBlink
    from porchlight.station import Station
    from porchlight.wire import CLIP_RULES, READ_RULES

    async def go():
        async with MockBlink() as mock, Station(
                tmp_path, record=dict(DEMO_RECORD), mock_base=mock.base_url,
                budget=Budget(tmp_path, min_gap=0), rules=READ_RULES + CLIP_RULES,
                clock=lambda: 1768068000) as st:
            return await st.clips(600)
    result = asyncio.run(go())
    assert len(result["clips"]) == 3 and result["more"] is False

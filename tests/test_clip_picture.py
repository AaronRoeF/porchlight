"""clip-picture: the one still Blink keeps for a clip, behind the pictures switch and a rule of its own."""

import asyncio
import calendar
import json

import pytest
from yarl import URL

from porchlight.budget import Budget
from porchlight.errors import NoPicture, PicturesOff, UnknownClip, WireRefused
from porchlight.mock import DEMO_RECORD, SYNTHETIC_JPEG, MockBlink
from porchlight.station import Station
from porchlight.wire import (ARM_RULES, CLIP_PICTURE_RULES, CLIP_RULES, READ_RULES,
                             USB_ERASE_RULES, check)

NOW = calendar.timegm((2026, 1, 10, 18, 0, 0))
REST = "https://rest-x001.immedia-semi.com"
ALL = READ_RULES + CLIP_RULES + CLIP_PICTURE_RULES


def station_for(mock, home, **kw):
    return Station(home, record=dict(DEMO_RECORD), mock_base=mock.base_url,
                   budget=Budget(home, min_gap=0), clock=lambda: NOW, **kw)


def run(coro):
    return asyncio.run(coro)


def test_pictures_off_means_no_request_at_all(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            with pytest.raises(PicturesOff):
                await st.clip_picture(3001)
            return mock.seen
    assert run(go()) == []


def test_it_saves_the_picture_privately_with_two_calls(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_pictures(True)
            result = await st.clip_picture(3001)
            return result, st.session.sent, mock.seen
    result, sent, seen = run(go())
    target = tmp_path / "pictures" / "_clips" / "3001.jpg"
    assert result["path"] == str(target) and target.read_bytes() == SYNTHETIC_JPEG
    assert target.stat().st_mode & 0o077 == 0
    assert result["camera"] == "maple-house/front-door" and result["clip"] == 3001
    assert sent.count("clip_list") == 1 and sent.count("clip_picture") == 1
    assert not any("video" in path for _m, path in seen)
    text = json.dumps({k: v for k, v in result.items() if k != "path"})
    assert "/api/" not in text and "contents" not in text


def test_an_unknown_clip_fetches_nothing(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_pictures(True)
            with pytest.raises(UnknownClip):
                await st.clip_picture(4242)
            with pytest.raises(UnknownClip):
                await st.clip_picture(True)
            return [path for _m, path in mock.seen]
    assert not any(path.endswith("/thumbnail/contents") for path in run(go()))


@pytest.mark.parametrize("address", [
    "https://evil.test/api/v4/accounts/1001/media/EVM-3001/thumbnail/contents",       # another server
    "http://rest-x001.immedia-semi.com/api/v4/accounts/1001/media/EVM-3001/thumbnail/contents",
    "/api/v4/accounts/2002/media/EVM-3001/thumbnail/contents",                         # another account
    "/api/v4/accounts/1001/media/EVM-3001/video/contents",                             # the video
    "/api/v4/accounts/1001/media/EVM-3001/thumbnail/contents?x=1",
    "/api/v4/accounts/1001/media/EVM-3001/../../../x/thumbnail/contents",
    "/api/v4/accounts/1001/media/EVM-30%2F01/thumbnail/contents",
    None, 5, "",
])
def test_an_address_in_any_other_shape_is_never_asked_for(tmp_path, address):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_pictures(True)
            mock.clips[0]["thumbnail"] = address
            with pytest.raises(NoPicture):
                await st.clip_picture(3001)
            return [path for _m, path in mock.seen]
    seen = run(go())
    assert not any("thumbnail" in path or "video" in path or path.endswith("/x") for path in seen)


def test_a_full_address_on_blinks_own_server_is_accepted(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_pictures(True)
            adapter = await st._blink()
            host = URL(adapter._blink.urls.base_url).host
            ok = adapter.clip_picture_path(
                f"https://{host}/api/v4/accounts/1001/media/EVM-3001/thumbnail/contents")
            other = adapter.clip_picture_path(
                "https://rest-other.immedia-semi.com/api/v4/accounts/1001/media/EVM-3001/thumbnail/contents")
            return ok, other
    ok, other = run(go())
    assert ok == "/api/v4/accounts/1001/media/EVM-3001/thumbnail/contents" and other is None


def test_a_station_without_the_rule_cannot_fetch_it(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=READ_RULES + CLIP_RULES) as st:
            st.set_pictures(True)
            with pytest.raises(WireRefused):
                await st.clip_picture(3001)
    run(go())


PICTURE = f"{REST}/api/v4/accounts/1001/media/EVM-3001/thumbnail/contents"


def test_the_rule_permits_the_picture_and_nothing_near_it():
    assert check("GET", URL(PICTURE), None, CLIP_PICTURE_RULES).name == "clip_picture"
    for method, url in [
        ("GET", PICTURE.replace("thumbnail", "video")),
        ("DELETE", PICTURE), ("POST", PICTURE),
        ("GET", PICTURE + "?x=1"), ("GET", PICTURE + "/"),
        ("GET", f"{REST}/api/v4/accounts/1001/media/EVM-3001/thumbnail"),
        ("GET", f"{REST}/api/v4/accounts/1001/media/3001/thumbnail/contents"),
    ]:
        with pytest.raises(WireRefused):
            check(method, URL(url), None, ALL)
    with pytest.raises(WireRefused):
        check("GET", URL(PICTURE), None, READ_RULES + CLIP_RULES + ARM_RULES + USB_ERASE_RULES)


def test_the_mcp_server_offers_no_clip_picture_tool():
    from porchlight import mcp
    assert [tool["name"] for tool in mcp.TOOLS] == ["blink_list_cameras", "blink_get_status"]


def test_logout_removes_clip_pictures(tmp_path):
    from porchlight.cli import logout
    from porchlight.store import MemoryStore

    (tmp_path / "pictures" / "_clips").mkdir(parents=True)
    (tmp_path / "pictures" / "_clips" / "3001.jpg").write_bytes(b"x")
    logout(MemoryStore({"refresh_token": "x"}), tmp_path)
    assert not (tmp_path / "pictures").exists()


def test_an_address_that_is_no_address_is_no_picture_not_a_crash():
    from types import SimpleNamespace
    from porchlight.adapter import BlinkAdapter
    adapter = BlinkAdapter.__new__(BlinkAdapter)
    adapter._blink = SimpleNamespace(urls=SimpleNamespace(base_url="https://rest-u001.immedia-semi.com"))
    adapter._auth = SimpleNamespace(account_id=1001)
    for address in ("https://[::1/api/v4/accounts/1001/media/EVM-a/thumbnail/contents", "http://["):
        assert adapter.clip_picture_path(address) is None


def test_the_wire_rule_refuses_dot_segments():
    from yarl import URL
    from porchlight.wire import CLIP_PICTURE_RULES
    host = "https://rest-u001.immedia-semi.com"
    good = URL(host + "/api/v4/accounts/1001/media/EVM-a/thumbnail/contents")
    assert any(rule.matches("GET", good, None) for rule in CLIP_PICTURE_RULES)
    bad = URL(host + "/api/v4/accounts/1001/../2002/media/EVM-a/thumbnail/contents", encoded=True)
    assert ".." in bad.raw_path
    assert not any(rule.matches("GET", bad, None) for rule in CLIP_PICTURE_RULES)


def test_a_linked_pictures_folder_is_refused_before_any_request(tmp_path):
    outside = tmp_path / "outside"; outside.mkdir()
    home = tmp_path / "home"; (home / "pictures").mkdir(parents=True)
    (home / "pictures" / "_clips").symlink_to(outside)

    async def go():
        async with MockBlink() as mock, station_for(mock, home, rules=ALL) as st:
            st.set_pictures(True)
            with pytest.raises(NoPicture):
                await st.clip_picture(3001)
            return mock.seen
    assert not any("media" in path for _m, path in run(go()))
    assert list(outside.iterdir()) == []


def test_an_absurd_id_is_refused_before_any_request(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_pictures(True)
            for bad in (10 ** 300, 0, -7, True, "3001"):
                with pytest.raises(UnknownClip):
                    await st.clip_picture(bad)
            return mock.seen
    assert not any("media" in path for _m, path in run(go()))

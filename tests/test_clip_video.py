"""clip-video and keep: a clip's video saved on this machine, behind the videos switch and a rule of its own."""

import asyncio
import calendar

import pytest

from porchlight.budget import Budget
from porchlight.errors import UnknownClip, VideosOff, WireRefused
from porchlight.mock import DEMO_RECORD, SYNTHETIC_MP4, MockBlink
from porchlight.station import Station
from porchlight.wire import CLIP_PICTURE_RULES, CLIP_RULES, CLIP_VIDEO_RULES, READ_RULES

NOW = calendar.timegm((2026, 1, 10, 18, 0, 0))
ALL = READ_RULES + CLIP_RULES + CLIP_VIDEO_RULES


def station_for(mock, home, **kw):
    return Station(home, record=dict(DEMO_RECORD), mock_base=mock.base_url,
                   budget=Budget(home, min_gap=0), clock=lambda: NOW, **kw)


def run(coro):
    return asyncio.run(coro)


def videos(seen):
    return [path for _m, path in seen if path.endswith("/video/contents")]


def test_videos_off_means_no_request_at_all(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            for call in (st.clip_video(3001), st.keep()):
                with pytest.raises(VideosOff):
                    await call
            return mock.seen
    assert run(go()) == []


def test_pictures_on_does_not_turn_videos_on(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_pictures(True)
            with pytest.raises(VideosOff):
                await st.clip_video(3001)
    run(go())


def test_one_clip_is_saved_privately_under_its_day(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_videos(True)
            return await st.clip_video(3001), st.session.sent, mock.seen
    result, sent, seen = run(go())
    target = tmp_path / "videos" / "2026-01-10"
    saved = list(target.glob("*_front-door_3001.mp4"))
    assert len(saved) == 1 and result["path"] == str(saved[0])
    assert saved[0].read_bytes() == SYNTHETIC_MP4 and saved[0].stat().st_mode & 0o077 == 0
    assert sent.count("clip_list") == 1 and sent.count("clip_video") == 1 and len(videos(seen)) == 1


def test_the_video_rule_is_not_held_by_the_picture_command(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(
                mock, tmp_path, rules=READ_RULES + CLIP_RULES + CLIP_PICTURE_RULES) as st:
            st.set_videos(True)
            with pytest.raises(WireRefused):
                await st.clip_video(3001)
            return mock.seen
    assert videos(run(go())) == []


def test_an_unknown_or_absurd_clip_fetches_no_video(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_videos(True)
            for bad in (9999, 10 ** 300, -1, True, "3001"):
                with pytest.raises(UnknownClip):
                    await st.clip_video(bad)
            return mock.seen
    assert videos(run(go())) == []


def test_keep_saves_what_is_missing_once_oldest_first(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_videos(True)
            first = await st.keep(limit=2)
            second = await st.keep()
            third = await st.keep()
            return first, second, third, mock.seen
    first, second, third, seen = run(go())
    assert len(first["saved"]) == 2 and first["left"] == 1 and first["already_here"] == 0
    assert [one["at"] for one in first["saved"]] == sorted(one["at"] for one in first["saved"])
    assert len(second["saved"]) == 1 and second["already_here"] == 2 and second["left"] == 0
    assert third["saved"] == [] and third["already_here"] == 3
    assert len(videos(seen)) == 3 and len(set(videos(seen))) == 3
    assert len(list((tmp_path / "videos").glob("*/*.mp4"))) == 3


def test_keep_person_only(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_videos(True)
            return await st.keep(person_only=True)
    result = run(go())
    assert sorted(one["clip"] for one in result["saved"]) == [3001, 3003]


def test_a_hostile_video_address_is_never_asked_for(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            for clip in mock.clips:
                clip["media"] = "https://evil.test/api/v4/accounts/1001/media/EVM-1/video/contents"
            st.set_videos(True)
            result = await st.keep()
            return result, mock.seen
    result, seen = run(go())
    assert result["saved"] == [] and result["no_video"] == 3 and videos(seen) == []


def test_a_linked_videos_folder_stops_the_run_before_any_request(tmp_path):
    from porchlight.errors import CannotSave
    outside = tmp_path / "outside"; outside.mkdir()
    home = tmp_path / "home"; home.mkdir()
    (home / "videos").symlink_to(outside)

    async def go():
        async with MockBlink() as mock, station_for(mock, home, rules=ALL) as st:
            st.set_videos(True)
            for call in (st.keep(), st.clip_video(3001)):
                with pytest.raises(CannotSave):
                    await call
            return mock.seen
    assert not any("media" in path for _m, path in run(go())) and list(outside.iterdir()) == []


def test_a_stray_file_where_a_day_folder_goes_is_said_plainly(tmp_path):
    from porchlight.errors import CannotSave
    (tmp_path / "videos").mkdir(); (tmp_path / "videos" / "2026-01-10").write_text("x")

    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_videos(True)
            with pytest.raises(CannotSave):
                await st.keep()
    run(go())


def many(mock, count, bad=()):
    from porchlight.mock import _clip
    mock.clips[:] = [_clip(4000 + n, f"2026-01-10T16:{n // 60:02d}:{n % 60:02d}+00:00", 9001,
                           "Front Door", 5001, "Maple House", 10, "pir", []) for n in range(count)]
    for n in bad:
        mock.clips[n]["media"] = "https://evil.test/x"


def test_dead_clips_do_not_stall_or_abort_keep(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            many(mock, 30, bad=range(25))  # the 25 oldest cannot be fetched
            st.set_videos(True)
            return await st.keep()
    result = run(go())
    assert len(result["saved"]) == 5 and result["no_video"] == 25 and result["left"] == 0


def test_a_clip_blink_no_longer_holds_does_not_stop_the_rest(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            oldest = min(mock.clips, key=lambda clip: clip["created_at"])
            mock.gone.add(oldest["media"])  # still listed; the video answers 404
            st.set_videos(True)
            return await st.keep()
    result = run(go())
    assert len(result["saved"]) == 2 and result["no_video"] == 1 and result["left"] == 0


def test_duplicates_and_fakes_are_not_counted(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            mock.clips.append(dict(mock.clips[0]))  # the same id twice in one list
            day = tmp_path / "videos" / "2026-01-10"; day.mkdir(parents=True)
            (day / "x_3002.mp4").write_bytes(b"")          # empty: not kept
            (day / "y_3003.mp4").mkdir()                    # a folder: not kept
            st.set_videos(True)
            result = await st.keep()
            again = await st.clip_video(3001)
            return result, again, mock.seen
    result, again, seen = run(go())
    assert sorted(one["clip"] for one in result["saved"]) == [3001, 3002, 3003] and result["no_video"] == 0
    assert again["already_here"] is True and len([p for p in videos(seen) if "3001" in p]) == 1


def test_more_than_one_page_is_said(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            many(mock, 205)
            st.set_videos(True)
            return await st.keep(limit=2)
    result = run(go())
    assert result["more"] is True and len(result["saved"]) == 2


def test_only_ascii_digits_name_a_day(tmp_path):
    async def go():
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            mock.clips[0]["created_at"] = "٢٠٢٦-٠١-١٠T١٢:٣٤:٥٦+00:00"
            st.set_videos(True)
            return await st.clip_video(mock.clips[0]["id"])
    assert "/videos/undated/" in run(go())["path"]


def test_something_that_is_not_an_mp4_is_refused(tmp_path):
    from porchlight import mock as mock_module
    from porchlight.errors import BlinkChanged

    async def go(monkey):
        monkey.setattr(mock_module, "SYNTHETIC_MP4", b"<html>not a film</html>")
        async with MockBlink() as mock, station_for(mock, tmp_path, rules=ALL) as st:
            st.set_videos(True)
            with pytest.raises(BlinkChanged):
                await st.clip_video(3001)
    with pytest.MonkeyPatch.context() as monkey:
        run(go(monkey))
    assert list(tmp_path.glob("videos/*/*.mp4")) == []

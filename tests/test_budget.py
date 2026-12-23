import asyncio

import pytest

from porchlight.budget import Budget
from porchlight.errors import RateLimited


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def test_calls_are_spaced_and_slots_are_reserved_across_processes(tmp_path):
    clock = Clock()
    one = Budget(tmp_path, clock=clock)
    two = Budget(tmp_path, clock=clock)  # a second process shares the same file
    assert one.reserve() == 0
    assert two.reserve() == pytest.approx(2.0)
    assert one.reserve() == pytest.approx(4.0)
    clock.now += 10
    assert two.reserve() == 0


def test_hourly_cap_raises_with_a_wait_time(tmp_path):
    clock = Clock()
    budget = Budget(tmp_path, min_gap=0, per_hour=3, clock=clock)
    for _ in range(3):
        budget.reserve()
    assert budget.remaining() == 0
    with pytest.raises(RateLimited) as caught:
        budget.reserve()
    assert caught.value.code == "rate_limited" and caught.value.extra["retry_after_seconds"] > 0
    clock.now += 3601
    assert budget.remaining() == 3 and budget.reserve() == 0


def test_acquire_waits_for_its_slot(tmp_path):
    clock, slept = Clock(), []

    async def sleep(seconds):
        slept.append(seconds)

    budget = Budget(tmp_path, clock=clock, sleep=sleep)
    asyncio.run(budget.acquire())
    asyncio.run(budget.acquire())
    assert slept == [pytest.approx(2.0)]


def test_state_file_is_private_and_survives_garbage(tmp_path):
    budget = Budget(tmp_path, min_gap=0)
    budget.reserve()
    state = tmp_path / "budget.json"
    assert state.stat().st_mode & 0o077 == 0
    state.write_text("not json")
    assert budget.reserve() == 0


def test_an_open_state_folder_is_closed(tmp_path):
    folder = tmp_path / "loose"
    folder.mkdir(mode=0o755)
    Budget(folder)
    assert folder.stat().st_mode & 0o077 == 0

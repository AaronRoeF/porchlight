"""The station: the one piece of code that holds the sign-in, talks to
Blink through the adapter, counts calls and keeps the cache.

Quick start profile: every command loads this in-process. No background
process; the budget's file lock keeps concurrent commands honest.
"""

from __future__ import annotations

import fcntl
import json
import re
import unicodedata
import time
from pathlib import Path
from typing import Callable

from . import paths
from .budget import Budget
from .errors import BlinkChanged, NotSignedIn, UnknownCamera
from .wire import READ_RULES, GuardedSession

STATUS_MAX_AGE_SECONDS = 60
_KINDS = (("cameras", "camera"), ("owls", "mini"), ("doorbells", "doorbell"))


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-") or "unnamed"


def _field(value):
    return None if value is None else clean(value, 40)


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def clean(text, limit: int = 80) -> str:
    """A name from the account, safe to print: no control or escape characters."""
    kept = "".join(ch for ch in str(text) if unicodedata.category(ch)[0] != "C")
    return kept.strip()[:limit]


def normalise(home: dict) -> list[dict]:
    """Blink's home screen, reduced to what porchlight shows. Read-only facts."""
    try:
        networks = {
            int(n["id"]): {"id": int(n["id"]), "name": clean(n["name"]), "key": slug(n["name"]),
                           "armed": bool(n.get("armed")), "sync_modules": [], "cameras": []}
            for n in home["networks"]
        }
        for module in home.get("sync_modules") or []:
            net = networks.get(int(module["network_id"]))
            if net is not None:
                net["sync_modules"].append({
                    "id": int(module["id"]), "name": clean(module.get("name", "")),
                    "online": module.get("status") == "online",
                    "local_storage": clean(module.get("local_storage_status") or "unknown", 30),
                    "last_seen": _field(module.get("last_hb")),
                })
        for field, kind in _KINDS:
            for cam in home.get(field) or []:
                net = networks.get(int(cam["network_id"]))
                if net is None:
                    continue
                signals = cam.get("signals") or {}
                net["cameras"].append({
                    "id": int(cam["id"]), "name": clean(cam["name"]),
                    "key": f"{net['key']}/{slug(cam['name'])}", "kind": kind,
                    "motion_detection": bool(cam.get("enabled")),
                    "battery": _field(cam.get("battery")),
                    "temperature_f": _number(signals.get("temp")),
                    "wifi": _number(signals.get("wifi")),
                    "updated_at": _field(cam.get("updated_at")),
                })
    except (KeyError, TypeError, ValueError) as error:
        raise BlinkChanged("Blink's home screen answer is missing fields porchlight reads.") from error
    return list(networks.values())


class Station:
    def __init__(
        self,
        home: Path | None = None,
        *,
        record: dict | None = None,
        save_record: Callable[[dict], None] | None = None,
        load_record: Callable[[], dict | None] | None = None,
        mock_base: str | None = None,
        budget: Budget | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.home = paths.ensure(Path(home) if home else paths.home())
        self._record = record
        self._save_record = save_record
        self._load_record = load_record
        self._mock_base = mock_base
        self.budget = budget or Budget(self.home)
        self._clock = clock
        self._cache = self.home / "status.json"
        self.session: GuardedSession | None = None
        self._adapter = None

    async def _blink(self):
        """The adapter, holding a fresh token.

        Blink's refresh tokens rotate: the old one dies when a new one is
        issued. So the newest saved record is re-read and any refresh happens
        under one lock, or two porchlight processes would sign each other out.
        """
        if self._adapter is None:
            if not self._record:
                raise NotSignedIn()
            from .adapter import BlinkAdapter  # the only blinkpy importer

            self.session = GuardedSession(
                READ_RULES, before_send=self.budget.acquire, mock_base=self._mock_base)
            with paths.open_lock(self.home / "refresh.lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    if self._load_record is not None:
                        self._record = self._load_record() or self._record
                    adapter = BlinkAdapter(self._record, self.session, on_record=self._on_record)
                    await adapter.ready()
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
            self._adapter = adapter
        return self._adapter

    def _on_record(self, record: dict) -> None:
        self._record = record
        if self._save_record is not None:
            self._save_record(record)

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    def _cached(self, max_age: float) -> dict | None:
        try:
            data = json.loads(self._cache.read_text())
            if self._clock() - float(data["fetched_at"]) <= max_age:
                return data
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    async def status(self, *, max_age: float = STATUS_MAX_AGE_SECONDS) -> dict:
        """Networks, Sync Modules and cameras. Every answer carries its age."""
        if not self._record:
            raise NotSignedIn()
        data = self._cached(max_age)
        source = "cache"
        if data is None:
            home = await (await self._blink()).homescreen()
            data = {"fetched_at": self._clock(), "networks": normalise(home)}
            paths.write_private(self._cache, json.dumps(data))
            source = "blink"
        return {
            "source": source,
            "age_seconds": max(0, int(self._clock() - data["fetched_at"])),
            "fetched_at": data["fetched_at"],
            "budget_left_this_hour": self.budget.remaining(),
            "networks": data["networks"],
        }

    async def cameras(self, **kw) -> dict:
        status = await self.status(**kw)
        cams = [dict(cam, network=net["name"]) for net in status["networks"] for cam in net["cameras"]]
        return {"source": status["source"], "age_seconds": status["age_seconds"], "cameras": cams}

    async def camera(self, key: str, **kw) -> dict:
        for cam in (await self.cameras(**kw))["cameras"]:
            if cam["key"] == key:
                return cam
        raise UnknownCamera(f"No camera `{key}`.")

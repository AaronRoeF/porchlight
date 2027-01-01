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
import math
import time
from pathlib import Path
from typing import Callable

from . import paths
from .budget import Budget
from .errors import (BlinkChanged, ControlsOff, NoPicture, NotSignedIn, PicturesOff, VideosOff, CannotSave,
                     NoUsbDrive, SyncModuleOffline, UnknownCamera, UnknownClip, UnknownSystem)
from .wire import READ_RULES, THUMBNAIL_PATH, GuardedSession

STATUS_MAX_AGE_SECONDS = 60
MAX_CLIP_MINUTES = 7 * 24 * 60  # how far back `clips` will ask
MAX_CLIPS = 200  # the newest this many are listed
MAX_KEEP = 25  # clips `keep` will fetch in one run
_CLIP_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})", re.ASCII)
_KINDS = (("cameras", "camera"), ("owls", "mini"), ("doorbells", "doorbell"))
# the only picture address porchlight will ask for; the number after ts= is when it was taken
_THUMBNAIL = re.compile(THUMBNAIL_PATH + r"\?ts=([0-9]{1,12})&ext=[a-z0-9]{0,5}", re.ASCII)


def _more(body: dict) -> bool:
    """Whether Blink may hold clips beyond the page it sent. Blink names a
    next page whenever a page has any clip, so that alone says nothing: only
    a full page does."""
    size = body.get("page_size")
    size = size if type(size) is int and 0 < size <= MAX_CLIPS else MAX_CLIPS
    return len(body["media"]) >= size


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-") or "unnamed"


def _unique(pairs) -> dict:
    """identity -> key. Two names that reduce to the same key each get their
    Blink number appended, so a key never stands for two things."""
    pairs = list(pairs)
    seen: dict[str, int] = {}
    for _identity, base, _number in pairs:
        seen[base] = seen.get(base, 0) + 1
    return {identity: (base if seen[base] == 1 else f"{base}-{number}")
            for identity, base, number in pairs}


def _keys(home: dict) -> tuple[dict, dict]:
    """(network id -> key, (field, camera id) -> key) for one home screen."""
    nets = _unique((int(n["id"]), slug(n["name"]), int(n["id"])) for n in home.get("networks") or [])
    by_net: dict[int, list] = {}
    for field, _kind in _KINDS:
        for cam in home.get(field) or []:
            by_net.setdefault(int(cam["network_id"]), []).append(
                ((field, int(cam["id"])), slug(cam["name"]), int(cam["id"])))
    cams = {}
    for net_id, pairs in by_net.items():
        if net_id in nets:
            for identity, key in _unique(pairs).items():
                cams[identity] = f"{nets[net_id]}/{key}"
    return nets, cams


def _field(value):
    return None if value is None else clean(value, 40)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def clean(text, limit: int = 80) -> str:
    """A name from the account, safe to print: no control or escape characters."""
    kept = "".join(ch for ch in str(text) if unicodedata.category(ch)[0] != "C")
    return kept.strip()[:limit]


def normalise(home: dict) -> list[dict]:
    """Blink's home screen, reduced to what porchlight shows. Read-only facts."""
    try:
        net_keys, cam_keys = _keys(home)
        networks = {
            int(n["id"]): {"id": int(n["id"]), "name": clean(n["name"]), "key": net_keys[int(n["id"])],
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
                    "key": cam_keys[(field, int(cam["id"]))], "kind": kind,
                    "motion_detection": bool(cam.get("enabled")),
                    "battery": _field(cam.get("battery")),
                    "temperature_f": _number(signals.get("temp")),
                    "wifi": _number(signals.get("wifi")),
                    "updated_at": _field(cam.get("updated_at")),
                })
    except (KeyError, TypeError, ValueError) as error:
        raise BlinkChanged("Blink's home screen answer is missing fields porchlight reads.") from error
    return list(networks.values())


def usb_report(body) -> dict | None:
    """What a Sync Module says about its USB drive, reduced to three facts."""
    if not isinstance(body, dict):
        return None
    full = body.get("usb_storage_full")
    return {"state": clean(body.get("usb_state") or "unknown", 30),
            "used_percent": _number(body.get("usb_storage_used")),
            "full": full if isinstance(full, bool) else None}


def picture_addresses(home: dict) -> dict[str, str]:
    """Camera key -> the address of the picture Blink holds for it. Addresses
    in any other shape are left out, never sent."""
    _nets, cam_keys = _keys(home)
    found = {}
    for field, _kind in _KINDS:
        for cam in home.get(field) or []:
            address, key = cam.get("thumbnail"), cam_keys.get((field, int(cam["id"])))
            if key and isinstance(address, str) and _THUMBNAIL.fullmatch(address):
                found[key] = address
    return found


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
        synthetic: bool = False,
        rules=READ_RULES,
    ):
        self.home = paths.ensure(Path(home) if home else paths.home())
        self._record = record
        self._save_record = save_record
        self._load_record = load_record
        self._mock_base = mock_base
        self.budget = budget or Budget(self.home)
        self._clock = clock
        self._cache = self.home / "status.json"
        self._rules = tuple(rules)
        self._synthetic = synthetic  # a demo: invented pictures, always allowed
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
                self._rules, before_send=self.budget.acquire, mock_base=self._mock_base)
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
            # a timestamp from the future (the clock stepped back) is not fresh
            if max_age > 0 and 0 <= self._clock() - float(data["fetched_at"]) <= max_age:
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
            adapter = await self._blink()
            home = await adapter.homescreen()
            networks = normalise(home)
            for net in networks:
                for module in net["sync_modules"]:
                    # an offline module has nothing to report; asking costs a call
                    module["usb"] = (usb_report(await adapter.storage(net["id"], module["id"]))
                                     if module["online"] else None)
            data = {"fetched_at": self._clock(), "networks": networks,
                    "pictures": picture_addresses(home)}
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

    # -- pictures: off until the owner turns them on at a terminal

    def pictures_on(self) -> bool:
        return self._synthetic or (self.home / "pictures.on").exists()

    def set_pictures(self, on: bool) -> None:
        marker = self.home / "pictures.on"
        if on:
            paths.write_private(marker, "on\n")
        else:
            marker.unlink(missing_ok=True)

    # -- videos: off until the owner turns them on at a terminal

    def videos_on(self) -> bool:
        return self._synthetic or (self.home / "videos.on").exists()

    def set_videos(self, on: bool) -> None:
        marker = self.home / "videos.on"
        if on:
            paths.write_private(marker, "on\n")
        else:
            marker.unlink(missing_ok=True)

    # -- controls: arming and disarming, off until the owner turns them on

    def controls_on(self) -> bool:
        return self._synthetic or (self.home / "controls.on").exists()

    def set_controls(self, on: bool) -> None:
        marker = self.home / "controls.on"
        if on:
            paths.write_private(marker, "on\n")
        else:
            marker.unlink(missing_ok=True)

    @staticmethod
    def _one_system(status: dict, key: str) -> dict:
        found = [n for n in status["networks"] if n["key"] == key]
        if len(found) != 1:  # none, or a key that stands for more than one: act on neither
            raise UnknownSystem(f"No single system `{key}`.")
        return found[0]

    async def set_armed(self, key: str, armed: bool) -> dict:
        """Arm or disarm one system. The caller has already confirmed it."""
        if not self.controls_on():
            raise ControlsOff()
        net = self._one_system(await self.status(), key)
        await (await self._blink()).set_armed(net["id"], armed)
        self._cache.unlink(missing_ok=True)  # the next read asks Blink again
        return {"system": key, "requested": "armed" if armed else "disarmed",
                "was": "armed" if net["armed"] else "disarmed"}

    async def erase_usb(self, key: str) -> dict:
        """Delete every clip on one system's USB drive. The caller has already
        confirmed it. The drive is not formatted."""
        if not self.controls_on():
            raise ControlsOff()
        net = self._one_system(await self.status(max_age=0), key)
        online = [m for m in net["sync_modules"] if m["online"]]
        if not online:
            raise SyncModuleOffline()
        # only a module that reports a drive is asked to erase one
        modules = [m for m in online
                   if (m.get("usb") or {}).get("state") not in (None, "unknown", "unavailable")]
        if not modules:
            raise NoUsbDrive()
        adapter = await self._blink()
        for module in modules:
            await adapter.usb_erase(net["id"], module["id"])
        self._cache.unlink(missing_ok=True)
        return {"system": key, "requested": "delete every clip on the USB drive",
                "usb_before": [m.get("usb") for m in modules]}

    async def clips(self, minutes: int = 60) -> dict:
        """Clips Blink made in the last `minutes`: when, which camera, how
        long, and what Blink says it saw. One call. No clip is fetched."""
        if not self._record:
            raise NotSignedIn()
        minutes = max(1, min(int(minutes), MAX_CLIP_MINUTES))
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._clock() - minutes * 60))
        body = await (await self._blink()).clip_list(since)
        clips = []
        try:
            for entry in body["media"][:MAX_CLIPS]:
                if not isinstance(entry, dict) or not isinstance(entry["created_at"], str):
                    raise TypeError("a clip entry is not in the shape porchlight reads")
                if entry.get("deleted"):
                    continue
                seen = entry.get("cv_detection")
                clips.append({
                    "id": int(entry["id"]),
                    "at": clean(entry["created_at"], 40),
                    "camera": (f"{slug(clean(entry.get('network_name', '')))}"
                               f"/{slug(clean(entry.get('device_name', '')))}"),
                    "camera_name": clean(entry.get("device_name", "")),
                    "system_name": clean(entry.get("network_name", "")),
                    "seconds": _number(entry.get("clip_length")),
                    "trigger": clean(entry.get("source") or "unknown", 30),
                    "detected": sorted(clean(item, 30) for item in seen[:8] if isinstance(item, str))
                                if isinstance(seen, list) else [],
                })
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as error:
            raise BlinkChanged("Blink's clip list is missing fields porchlight reads.") from error
        return {"since": since, "minutes": minutes, "clips": clips,
                "more": _more(body),
                "budget_left_this_hour": self.budget.remaining()}

    def _picture_folder(self, name: str) -> Path:
        """A folder for saved pictures. Never a link: a picture is written
        only inside porchlight's own folder."""
        top = self.home / "pictures"
        for folder in (top, top / name):
            if folder.is_symlink():
                raise NoPicture(f"{folder} is a link. porchlight will not save a picture "
                                "through it; remove the link and try again.")
            paths.ensure(folder)
        return top / name

    async def clip_picture(self, clip_id: int, minutes: int = 24 * 60) -> dict:
        """Save the one still picture Blink keeps for a clip. Two calls: the
        clip list, then the picture. The clip's video is not fetched."""
        if not self.pictures_on():
            raise PicturesOff()
        if not self._record:
            raise NotSignedIn()
        minutes = max(1, min(int(minutes), MAX_CLIP_MINUTES))
        wanted = None if isinstance(clip_id, bool) or not isinstance(clip_id, int) else clip_id
        if wanted is None or not 0 < wanted < 10 ** 18:
            raise UnknownClip(f"No clip {str(clip_id)[:40]} in the last {minutes} minutes.")
        folder = self._picture_folder("_clips")  # no system's key can start with _
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._clock() - minutes * 60))
        adapter = await self._blink()
        body = await adapter.clip_list(since)
        entry = next((item for item in body["media"][:MAX_CLIPS]
                      if isinstance(item, dict) and type(item.get("id")) is int
                      and item["id"] == wanted), None)
        if entry is None or entry.get("deleted"):
            raise UnknownClip(f"No clip {clip_id} in the last {minutes} minutes.")
        path = adapter.clip_picture_path(entry.get("thumbnail"))
        if path is None:
            raise NoPicture("Blink gave no picture address porchlight will ask for.")
        picture = await adapter.thumbnail(path)
        target = folder / f"{int(clip_id)}.jpg"
        paths.write_private(target, picture)
        return {"clip": int(clip_id), "path": str(target), "bytes": len(picture),
                "at": clean(entry.get("created_at") or "", 40),
                "camera": (f"{slug(clean(entry.get('network_name', '')))}"
                           f"/{slug(clean(entry.get('device_name', '')))}")}

    def _videos_folder(self, day: str | None = None) -> Path:
        """The folder kept clips go in, made if missing. Never a link, and
        any trouble with it is said plainly."""
        top = self.home / "videos"
        try:
            for folder in ((top,) if day is None else (top, top / day)):
                if folder.is_symlink():
                    raise CannotSave(f"{folder} is a link. porchlight will not save a video "
                                     "through it; remove the link and try again.")
                paths.ensure(folder)
        except OSError as error:
            raise CannotSave(f"Could not use {top}: {error.strerror or error}.") from error
        return top if day is None else top / day

    def _video_target(self, entry: dict) -> Path:
        """Where one clip's video is kept: videos/<day>/<time>_<camera>_<id>.mp4,
        day and time as Blink gives them (UTC)."""
        when = _CLIP_TIME.match(str(entry.get("created_at") or ""))
        day = when.group(1) if when else "undated"
        clock = "".join(when.groups()[1:]) if when else "000000"
        camera = slug(clean(entry.get("device_name", "")))[:40]
        return self._videos_folder(day) / f"{clock}_{camera}_{int(entry['id'])}.mp4"

    def _kept(self) -> dict[int, Path]:
        """The clips already on this machine: id -> file. Only real, non-empty
        files in real day folders count."""
        found: dict[int, Path] = {}
        top = self.home / "videos"
        if not top.is_dir() or top.is_symlink():
            return found
        for name in sorted(top.glob("*/*.mp4")):
            tail = name.stem.rsplit("_", 1)[-1]
            try:
                real = (tail.isascii() and tail.isdigit() and not name.parent.is_symlink()
                        and not name.is_symlink() and name.is_file() and name.stat().st_size > 0)
            except OSError:
                real = False
            if real:
                found.setdefault(int(tail), name)
        return found

    async def _keep_one(self, adapter, entry: dict) -> dict:
        path = adapter.clip_video_path(entry.get("media"))
        if path is None:
            raise NoPicture("Blink gave no video address porchlight will ask for.")
        target = self._video_target(entry)
        try:
            video = await adapter.video(path)
        except NoPicture as error:
            raise UnknownClip("Blink no longer holds that clip's video.") from error
        try:
            paths.write_private(target, video)
        except OSError as error:
            raise CannotSave(f"Could not save {target}: {error.strerror or error}.") from error
        return self._kept_answer(entry, target, len(video))

    @staticmethod
    def _kept_answer(entry: dict, target: Path, size: int) -> dict:
        return {"clip": int(entry["id"]), "path": str(target), "bytes": size,
                "at": clean(entry.get("created_at") or "", 40),
                "camera": (f"{slug(clean(entry.get('network_name', '')))}"
                           f"/{slug(clean(entry.get('device_name', '')))}")}

    @staticmethod
    def _real_clips(body: dict) -> list[dict]:
        """Blink's list, one entry for each id, without the deleted ones."""
        found: dict[int, dict] = {}
        for item in body["media"][:MAX_CLIPS]:
            if (isinstance(item, dict) and type(item.get("id")) is int
                    and 0 < item["id"] < 10 ** 18 and not item.get("deleted")):
                found.setdefault(item["id"], item)
        return list(found.values())

    async def clip_video(self, clip_id: int, minutes: int = 24 * 60) -> dict:
        """Save one clip's video on this machine. Two calls: the clip list,
        then the video; one if the clip is already here."""
        if not self.videos_on():
            raise VideosOff()
        if not self._record:
            raise NotSignedIn()
        minutes = max(1, min(int(minutes), MAX_CLIP_MINUTES))
        wanted = None if isinstance(clip_id, bool) or not isinstance(clip_id, int) else clip_id
        if wanted is None or not 0 < wanted < 10 ** 18:
            raise UnknownClip(f"No clip {str(clip_id)[:40]} in the last {minutes} minutes.")
        self._videos_folder()
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._clock() - minutes * 60))
        adapter = await self._blink()
        body = await adapter.clip_list(since)
        entry = next((item for item in self._real_clips(body) if item["id"] == wanted), None)
        if entry is None:
            raise UnknownClip(f"No clip {clip_id} in the last {minutes} minutes.")
        here = self._kept().get(wanted)
        if here is not None:
            return {**self._kept_answer(entry, here, here.stat().st_size), "already_here": True}
        return await self._keep_one(adapter, entry)

    async def keep(self, minutes: int = 24 * 60, person_only: bool = False,
                   limit: int = MAX_KEEP) -> dict:
        """Save every clip from the last while that is not on this machine
        yet, oldest first, at most `limit` in one run. One call for the list
        and one for each video asked for. A clip whose video cannot be had
        does not stop the rest, and does not use up the run."""
        if not self.videos_on():
            raise VideosOff()
        if not self._record:
            raise NotSignedIn()
        minutes = max(1, min(int(minutes), MAX_CLIP_MINUTES))
        try:
            limit = max(1, min(int(limit), MAX_KEEP))
        except (TypeError, ValueError, OverflowError):
            limit = MAX_KEEP
        self._videos_folder()  # a folder porchlight cannot use stops the run before any request
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._clock() - minutes * 60))
        adapter = await self._blink()
        body = await adapter.clip_list(since)
        have = self._kept()
        wanted = [item for item in self._real_clips(body)
                  if not person_only or (isinstance(item.get("cv_detection"), list)
                                         and "person" in item["cv_detection"])]
        todo = sorted((item for item in wanted if item["id"] not in have),
                      key=lambda item: str(item.get("created_at") or ""))
        saved, failed, tried = [], 0, 0
        for entry in todo:
            if len(saved) >= limit or tried >= limit + MAX_KEEP:
                break
            tried += 1
            try:
                saved.append(await self._keep_one(adapter, entry))
            except (NoPicture, UnknownClip, BlinkChanged):
                failed += 1  # no usable video for this one; the rest still matter
        return {"since": since, "minutes": minutes, "saved": saved,
                "already_here": len(wanted) - len(todo), "no_video": failed,
                "left": len(todo) - tried,
                # Blink lists one page; older clips of the time asked for may be beyond it
                "more": _more(body),
                "folder": str(self.home / "videos"),
                "budget_left_this_hour": self.budget.remaining()}

    async def snapshot(self, key: str) -> dict:
        """Save the picture Blink already holds for a camera. Wakes nothing:
        the camera is not asked to take a new one."""
        if not self.pictures_on():
            raise PicturesOff()
        await self.camera(key)  # unknown names stop here
        data = self._cached(STATUS_MAX_AGE_SECONDS) or {}
        if "pictures" not in data:  # a cache written before pictures existed
            await self.status(max_age=0)
            data = self._cached(STATUS_MAX_AGE_SECONDS) or {}
        address = (data.get("pictures") or {}).get(key)
        if not address:
            raise NoPicture()
        taken = int(_THUMBNAIL.fullmatch(address).group(1))
        folder = self._picture_folder(key.split("/")[0])
        target, stamp = folder / f"{key.split('/')[1]}.jpg", folder / f"{key.split('/')[1]}.ts"
        source = "disk"
        try:
            same = target.exists() and stamp.read_text().strip() == str(taken)
        except OSError:
            same = False
        if not same:
            picture = await (await self._blink()).thumbnail(address)
            paths.write_private(target, picture)
            paths.write_private(stamp, f"{taken}\n")
            source = "blink"
        return {
            "camera": key, "path": str(target), "bytes": target.stat().st_size,
            "taken_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(taken)),
            "age_seconds": max(0, int(self._clock() - taken)),
            "source": source, "fresh": False,
        }

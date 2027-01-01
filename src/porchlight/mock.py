"""A mock of Blink's servers, on this machine, with synthetic data.

Used by the tests and by `porchlight demo`. Nothing here came from a real
account: the houses, cameras, serials and tokens are invented.

Two invented systems cover a Sync Module with and without a USB drive:
  Maple House  - no USB drive in the Sync Module
  Cedar Cabin  - a USB drive in the Sync Module
"""

from __future__ import annotations

import base64
import copy
import hashlib

from aiohttp import web

ACCOUNT_ID = 1001
DEMO_RECORD = {
    "username": "owner@example.test",
    "refresh_token": "MOCK-REFRESH-1",
    "hardware_id": "0F0E0D0C-0B0A-4908-8706-050403020100",
}

DEMO_EMAIL = "owner@example.test"
DEMO_PASSWORD = "correct-horse-battery-staple"  # invented; the mock's only password
DEMO_PIN = "246810"
CALLBACK = "immedia-blink://applinks.blink.com/signin/callback"

# a 16-pixel colour gradient, made for this file; not a photograph of anything
# not a playable film: only the first bytes of one, enough to be told from anything else
SYNTHETIC_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64
SYNTHETIC_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAASABIAAD/4QCARXhpZgAATU0AKgAAAAgABAEaAAUAAAABAAAAPgEbAAUAAAABAAAARgEo"
    "AAMAAAABAAIAAIdpAAQAAAABAAAATgAAAAAAAABIAAAAAQAAAEgAAAABAAOgAQADAAAAAQABAACgAgAEAAAAAQAA"
    "ABCgAwAEAAAAAQAAABAAAAAA/+0AOFBob3Rvc2hvcCAzLjAAOEJJTQQEAAAAAAAAOEJJTQQlAAAAAAAQ1B2M2Y8A"
    "sgTpgAmY7PhCfv/AABEIABAAEAMBIgACEQEDEQH/xAAfAAABBQEBAQEBAQAAAAAAAAAAAQIDBAUGBwgJCgv/xAC1"
    "EAACAQMDAgQDBQUEBAAAAX0BAgMABBEFEiExQQYTUWEHInEUMoGRoQgjQrHBFVLR8CQzYnKCCQoWFxgZGiUmJygp"
    "KjQ1Njc4OTpDREVGR0hJSlNUVVZXWFlaY2RlZmdoaWpzdHV2d3h5eoOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmq"
    "srO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4eLj5OXm5+jp6vHy8/T19vf4+fr/xAAfAQADAQEBAQEBAQEBAAAA"
    "AAAAAQIDBAUGBwgJCgv/xAC1EQACAQIEBAMEBwUEBAABAncAAQIDEQQFITEGEkFRB2FxEyIygQgUQpGhscEJIzNS"
    "8BVictEKFiQ04SXxFxgZGiYnKCkqNTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqCg4SFhoeI"
    "iYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfIycrS09TV1tfY2dri4+Tl5ufo6ery8/T19vf4+fr/"
    "2wBDAAkJCQkJCRAJCRAWEBAQFh4WFhYWHiYeHh4eHiYuJiYmJiYmLi4uLi4uLi43Nzc3NzdAQEBAQEhISEhISEhI"
    "SEj/2wBDAQsMDBIREh8RER9LMyozS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tL"
    "S0tLS0v/3QAEAAH/2gAMAwEAAhEDEQA/AMpanWoFqda1wZ6Mj//Z")
PICTURE_TS = 1768068000  # 2026-01-10T18:00:00Z


def _thumb(network: int, kind: str, camera: int) -> str:
    return (f"/api/v3/media/accounts/{ACCOUNT_ID}/networks/{network}/{kind}/{camera}"
            f"/thumbnail/thumbnail.jpg?ts={PICTURE_TS}&ext=")


HOMESCREEN = {
    "account": {"id": ACCOUNT_ID},
    "networks": [
        {"id": 5001, "name": "Maple House", "armed": True},
        {"id": 5002, "name": "Cedar Cabin", "armed": False},
    ],
    "sync_modules": [
        {"id": 7001, "network_id": 5001, "name": "Maple House", "status": "online",
         "serial": "SYN-0001", "fw_version": "4.5.0", "local_storage_enabled": False,
         "local_storage_compatible": True, "local_storage_status": "unavailable",
         "last_hb": "2026-01-10T18:00:00+00:00"},
        {"id": 7002, "network_id": 5002, "name": "Cedar Cabin", "status": "online",
         "serial": "SYN-0002", "fw_version": "4.5.0", "local_storage_enabled": True,
         "local_storage_compatible": True, "local_storage_status": "active",
         "last_hb": "2026-01-10T18:00:05+00:00"},
    ],
    "cameras": [
        {"id": 9001, "network_id": 5001, "name": "Front Door", "serial": "CAM-0001",
         "type": "catalina", "enabled": True, "status": "done", "battery": "ok",
         "thumbnail": _thumb(5001, "catalina", 9001),
         "signals": {"temp": 61, "battery": 3, "lfr": 5, "wifi": 4},
         "updated_at": "2026-01-10T18:00:00+00:00"},
        {"id": 9002, "network_id": 5001, "name": "Back Yard", "serial": "CAM-0002",
         "type": "catalina", "enabled": True, "status": "done", "battery": "low",
         "thumbnail": _thumb(5001, "catalina", 9002),
         "signals": {"temp": 58, "battery": 1, "lfr": 4, "wifi": 3},
         "updated_at": "2026-01-10T17:40:00+00:00"},
        {"id": 9003, "network_id": 5002, "name": "Woodshed", "serial": "CAM-0003",
         "type": "catalina", "enabled": False, "status": "done", "battery": "ok",
         "thumbnail": _thumb(5002, "catalina", 9003),
         "signals": {"temp": 39, "battery": 3, "lfr": 3, "wifi": 2},
         "updated_at": "2026-01-10T16:10:00+00:00"},
    ],
    "owls": [
        {"id": 9101, "network_id": 5002, "name": "Kitchen", "serial": "OWL-0001",
         "type": "owl", "enabled": True, "status": "online",
         "thumbnail": _thumb(5002, "owl", 9101),
         "updated_at": "2026-01-10T18:00:00+00:00"},
    ],
    "doorbells": [],
}


def _clip(number, at, camera_id, camera, network_id, network, seconds, source, seen):
    return {"id": number, "created_at": at, "updated_at": at, "deleted": False,
            "device": "catalina", "device_id": camera_id, "device_name": camera,
            "network_id": network_id, "network_name": network, "type": "video",
            "source": source, "clip_length": seconds, "cv_detection": seen,
            "media": f"/api/v4/accounts/{ACCOUNT_ID}/media/EVM-{number}/video/contents",
            "thumbnail": f"/api/v4/accounts/{ACCOUNT_ID}/media/EVM-{number}/thumbnail/contents"}


# invented clips, around the invented cameras' last update on 2026-01-10
CLIPS = [
    _clip(3001, "2026-01-10T17:05:00+00:00", 9001, "Front Door", 5001, "Maple House", 12, "pir", ["person"]),
    _clip(3002, "2026-01-10T17:31:00+00:00", 9002, "Back Yard", 5001, "Maple House", 8, "pir", []),
    _clip(3003, "2026-01-10T17:58:00+00:00", 9001, "Front Door", 5001, "Maple House", 20, "pir", ["person"]),
]


class MockBlink:
    """`async with MockBlink() as mock:` then point a session at mock.base_url."""

    def __init__(self, *, expires_in: int = 3600):
        self.expires_in = expires_in
        self.homescreen = copy.deepcopy(HOMESCREEN)
        self.picture = SYNTHETIC_JPEG
        self.usb = {
            7001: {"local_storage_enabled": False, "usb_state": "unavailable",
                   "usb_storage_used": 0, "usb_storage_full": False},
            7002: {"local_storage_enabled": True, "usb_state": "active",
                   "usb_storage_used": 37, "usb_storage_full": False},
        }
        self.clips = copy.deepcopy(CLIPS)
        self.gone: set[str] = set()  # clips still listed whose video Blink no longer holds
        self.refresh_token = DEMO_RECORD["refresh_token"]
        self.access_token: str | None = None
        self.issued = 0
        self.seen: list[tuple[str, str]] = []
        self.fail: dict[str, object] = {}  # path suffix -> status int, or "garbage"
        self.require_pin = True
        self.bodies: list[str] = []  # every request body, so tests can search them
        self._challenge: str | None = None
        self._signed_in = False
        self._pin_ok = False
        self._runner: web.AppRunner | None = None
        self.base_url = ""

    async def __aenter__(self):
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = self._runner.addresses[0][1]
        self.base_url = f"http://127.0.0.1:{port}"
        return self

    async def __aexit__(self, *exc):
        if self._runner is not None:
            await self._runner.cleanup()

    async def _handle(self, request: web.Request):
        path = request.path
        self.seen.append((request.method, path))
        for suffix, what in self.fail.items():
            if path.endswith(suffix):
                if what == "garbage":
                    return web.Response(text="<html>not json</html>", content_type="text/html")
                return web.json_response({"message": "mock failure"}, status=int(what))
        self.bodies.append(await request.text())
        if path == "/oauth/v2/authorize":
            if request.query.get("code_challenge"):
                self._challenge = request.query["code_challenge"]
                self._signed_in = self._pin_ok = False
                return web.Response(status=302, headers={"Location": "/oauth/v2/signin"})
            if self._signed_in and (self._pin_ok or not self.require_pin):
                return web.Response(status=302, headers={"Location": f"{CALLBACK}?code=MOCK-CODE"})
            return web.Response(status=401)
        if path == "/oauth/v2/signin" and request.method == "GET":
            return web.Response(content_type="text/html", text=(
                '<html><script id="oauth-args" type="application/json">'
                '{"csrf-token": "MOCK-CSRF"}</script></html>'))
        if path == "/oauth/v2/signin" and request.method == "POST":
            form = await request.post()
            if (form.get("csrf-token") != "MOCK-CSRF" or form.get("username") != DEMO_EMAIL
                    or form.get("password") != DEMO_PASSWORD):
                return web.json_response({"message": "bad credentials"}, status=401)
            self._signed_in = True
            if self.require_pin:
                return web.json_response({"tsv_state": "sms"}, status=412)
            return web.Response(status=302, headers={"Location": "/oauth/v2/authorize"})
        if path == "/oauth/v2/2fa/verify" and request.method == "POST":
            form = await request.post()
            if not self._signed_in or form.get("2fa_code") != DEMO_PIN:
                return web.json_response({"status": "invalid"}, status=400)
            self._pin_ok = True
            return web.json_response({"status": "auth-completed"}, status=201)
        if request.method == "POST" and path == "/oauth/token":
            form = await request.post()
            if form.get("grant_type") == "authorization_code":
                digest = hashlib.sha256(str(form.get("code_verifier", "")).encode()).digest()
                challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
                if form.get("code") != "MOCK-CODE" or challenge != self._challenge:
                    return web.json_response({"error": "invalid_grant"}, status=400)
                self.refresh_token = "LOGIN-REFRESH-0"  # force the branch below to issue
                form = {"grant_type": "refresh_token", "refresh_token": self.refresh_token}
            if (form.get("grant_type") != "refresh_token"
                    or form.get("refresh_token") != self.refresh_token):
                return web.json_response({"error": "invalid_grant"}, status=401)
            self.issued += 1
            self.access_token = f"MOCK-ACCESS-{self.issued}"
            self.refresh_token = f"MOCK-REFRESH-{self.issued + 1}"  # rotates, like Blink's
            return web.json_response({
                "access_token": self.access_token, "refresh_token": self.refresh_token,
                "expires_in": self.expires_in, "token_type": "Bearer"})
        if request.headers.get("Authorization") != f"Bearer {self.access_token}":
            return web.json_response({"message": "Unauthorized"}, status=401)
        if request.method == "GET" and path == "/api/v1/users/tier_info":
            return web.json_response({"tier": "mock", "account_id": ACCOUNT_ID})
        if request.method == "GET" and path == f"/api/v3/accounts/{ACCOUNT_ID}/homescreen":
            return web.json_response(self.homescreen)
        if request.method == "POST" and path.rsplit("/", 1)[-1] in ("arm", "disarm") \
                and path.startswith(f"/api/v1/accounts/{ACCOUNT_ID}/networks/"):
            wanted = int(path.split("/")[-3])
            for net in self.homescreen["networks"]:
                if net["id"] == wanted:
                    net["armed"] = path.endswith("/arm")
                    return web.json_response({"id": 1, "network_id": wanted, "state": "new"})
            return web.json_response({"message": "no such network"}, status=404)
        if request.method == "POST" and path == f"/api/v4/accounts/{ACCOUNT_ID}/media":
            since = request.query.get("start_time", "")
            # timestamps in one format compare as text
            found = [clip for clip in self.clips if clip["created_at"][:19] >= since[:19]]
            found.sort(key=lambda clip: clip["created_at"], reverse=True)
            if request.query.get("pagination_key"):
                found = []
            return web.json_response({"media": found[:200], "page_size": 200,
                                      "pagination_key": 7300000000000000001 if found else None})
        if request.method == "GET" and path.endswith("/thumbnail/contents"):
            if not any(clip["thumbnail"] == path for clip in self.clips):
                return web.json_response({"message": "no such picture"}, status=404)
            return web.Response(body=self.picture, content_type="image/jpeg")
        if request.method == "GET" and path.endswith("/video/contents"):
            if path in self.gone or not any(clip["media"] == path for clip in self.clips):
                return web.json_response({"message": "no such video"}, status=404)
            return web.Response(body=SYNTHETIC_MP4, content_type="video/mp4")
        if request.method == "DELETE" and path.endswith("/local_storage"):
            module = int(path.split("/")[-2])
            if module not in self.usb:
                return web.json_response({"message": "no such module"}, status=404)
            self.usb[module].update(usb_storage_used=0, usb_storage_full=False)
            return web.json_response({"id": 2, "state": "new"})
        if request.method == "GET" and path.endswith("/local_storage/status"):
            module = int(path.split("/")[-3])
            if module not in self.usb:
                return web.json_response({"message": "no such module"}, status=404)
            return web.json_response(self.usb[module])
        if request.method == "GET" and path.endswith("/thumbnail/thumbnail.jpg"):
            known = {cam["thumbnail"] for field in ("cameras", "owls", "doorbells")
                     for cam in self.homescreen.get(field, [])}
            if request.path_qs not in known:
                return web.json_response({"message": "no such picture"}, status=404)
            return web.Response(body=self.picture, content_type="image/jpeg")
        return web.json_response({"message": "mock has no such route"}, status=404)

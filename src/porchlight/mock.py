"""A mock of Blink's servers, on this machine, with synthetic data.

Used by the tests and by `porchlight demo`. Nothing here came from a real
account: the houses, cameras, serials and tokens are invented.

Two invented systems cover the two ways a Blink system stores clips:
  Maple House  - clips kept in Blink's cloud
  Cedar Cabin  - clips kept on a USB drive in the Sync Module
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
         "thumbnail": "/media/synthetic/front_door",
         "signals": {"temp": 61, "battery": 3, "lfr": 5, "wifi": 4},
         "updated_at": "2026-01-10T18:00:00+00:00"},
        {"id": 9002, "network_id": 5001, "name": "Back Yard", "serial": "CAM-0002",
         "type": "catalina", "enabled": True, "status": "done", "battery": "low",
         "thumbnail": "/media/synthetic/back_yard",
         "signals": {"temp": 58, "battery": 1, "lfr": 4, "wifi": 3},
         "updated_at": "2026-01-10T17:40:00+00:00"},
        {"id": 9003, "network_id": 5002, "name": "Woodshed", "serial": "CAM-0003",
         "type": "catalina", "enabled": False, "status": "done", "battery": "ok",
         "thumbnail": "/media/synthetic/woodshed",
         "signals": {"temp": 39, "battery": 3, "lfr": 3, "wifi": 2},
         "updated_at": "2026-01-10T16:10:00+00:00"},
    ],
    "owls": [
        {"id": 9101, "network_id": 5002, "name": "Kitchen", "serial": "OWL-0001",
         "type": "owl", "enabled": True, "status": "online",
         "thumbnail": "/media/synthetic/kitchen",
         "updated_at": "2026-01-10T18:00:00+00:00"},
    ],
    "doorbells": [],
}


class MockBlink:
    """`async with MockBlink() as mock:` then point a session at mock.base_url."""

    def __init__(self, *, expires_in: int = 3600):
        self.expires_in = expires_in
        self.homescreen = copy.deepcopy(HOMESCREEN)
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
        return web.json_response({"message": "mock has no such route"}, status=404)

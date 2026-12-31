"""The adapter: the only file in porchlight that imports blinkpy.

It uses blinkpy for what blinkpy knows (Blink's addresses, headers and
request shapes) and does the rest itself, because blinkpy's own start-up
does more than porchlight permits: it falls back to a password sign-in when
a token refresh fails, keeps the password in its record, and commands the
Sync Module while refreshing. None of that is reachable from here, and the
wire list would refuse it anyway.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from typing import Awaitable, Callable

from aiohttp import ClientError, ClientTimeout
from blinkpy import api
from blinkpy.auth import Auth, UnauthorizedError
from blinkpy.blinkpy import Blink
from blinkpy.helpers.constants import TIER_ENDPOINT
from blinkpy.helpers.pkce import generate_pkce_pair
from blinkpy.helpers.util import BlinkURLHandler
from yarl import URL

from .errors import BlinkChanged, BlinkUnreachable, NoPicture, NotSignedIn, PorchlightError
from .wire import CLIP_PICTURE_PATH, CLIP_VIDEO_PATH

# blinkpy logs request addresses and, on a failed sign-in, part of Blink's
# answer. None of it is porchlight's to print or keep.
_log = logging.getLogger("blinkpy")
_log.addHandler(logging.NullHandler())
_log.propagate = False
_log.setLevel(logging.CRITICAL + 1)

# What a sign-in record may hold. There is no password field.
RECORD_KEYS = (
    "username", "refresh_token", "hardware_id", "token", "expires_in",
    "expiration_date", "host", "region_id", "client_id", "account_id", "user_id",
)
REFRESH_MARGIN_SECONDS = 120
_NEVER = 2**40  # far-future timestamp shown to blinkpy only
MAX_PICTURE_BYTES = 8 * 1024 * 1024
MAX_VIDEO_BYTES = 64 * 1024 * 1024


def clean_record(record: dict) -> dict:
    return {key: record.get(key) for key in RECORD_KEYS if record.get(key) is not None}


async def _tier(auth):
    """The account's region. blinkpy raises its own error on a refusal."""
    try:
        return await api.request_tier(auth, TIER_ENDPOINT)
    except UnauthorizedError as error:
        raise NotSignedIn("Blink refused the sign-in.") from error


class BlinkAdapter:
    def __init__(self, record: dict, session, *, on_record: Callable[[dict], None] | None = None):
        record = clean_record(record or {})
        if not record.get("refresh_token") or not record.get("hardware_id"):
            raise NotSignedIn()
        self._session = session
        self._on_record = on_record
        self._auth = Auth(dict(record), no_prompt=True, session=session,
                          save_password=False, password_login=False)
        # porchlight decides when to refresh. blinkpy's own mid-request refresh
        # uses the older password-era route, so it is kept permanently asleep.
        self._expires_at = float(record.get("expiration_date") or 0)
        self._auth.expiration_date = _NEVER
        self._blink = Blink(session=session)
        self._blink.auth = self._auth

    def record(self) -> dict:
        auth = self._auth
        return clean_record({
            "username": auth.data.get("username"),
            "refresh_token": auth.refresh_token, "hardware_id": auth.hardware_id,
            "token": auth.token, "expires_in": auth.expires_in,
            "expiration_date": self._expires_at or None, "host": auth.host,
            "region_id": auth.region_id, "client_id": auth.client_id,
            "account_id": auth.account_id, "user_id": auth.user_id,
        })

    async def ready(self) -> None:
        """Hold a fresh token and know the account's region. Never signs in."""
        auth = self._auth
        if not auth.token or self._expires_at - time.time() < REFRESH_MARGIN_SECONDS:
            try:
                data = await api.oauth_refresh_token(auth, auth.refresh_token, auth.hardware_id)
            except PorchlightError:
                raise
            except (ClientError, asyncio.TimeoutError, TimeoutError, OSError) as error:
                raise BlinkUnreachable() from error
            except ValueError as error:
                raise BlinkChanged("Blink's token answer was not readable.") from error
            if not isinstance(data, dict) or not data.get("access_token"):
                raise NotSignedIn("Blink refused the saved sign-in; it has expired or been revoked.")
            auth.token = data["access_token"]
            auth.refresh_token = data.get("refresh_token") or auth.refresh_token
            auth.expires_in = data.get("expires_in", 3600)
            self._expires_at = time.time() + float(auth.expires_in)
            self._save()  # refresh tokens rotate: save before anything else can fail
        if not auth.region_id or not auth.account_id:
            tier = await _tier(auth)
            if not isinstance(tier, dict) or "tier" not in tier or "account_id" not in tier:
                raise BlinkUnreachable("Blink did not return the account's region.")
            auth.tier_info = tier
            auth.extract_tier_info()
            self._save()
        if self._blink.urls is None:
            self._blink.urls = BlinkURLHandler(auth.region_id)

    def _save(self) -> None:
        if self._on_record is not None:
            self._on_record(self.record())

    async def homescreen(self) -> dict:
        """One read of the account's home screen: networks, Sync Modules, cameras."""
        await self.ready()
        try:
            response = await api.request_homescreen(self._blink, force=True)
        except UnauthorizedError as error:
            raise NotSignedIn("Blink refused the saved sign-in.") from error
        if response is None:
            raise BlinkUnreachable()
        status = getattr(response, "status", None)
        if status == 401:
            raise NotSignedIn("Blink refused the saved sign-in.")
        if status == 429 or (isinstance(status, int) and status >= 500):
            raise BlinkUnreachable(f"Blink answered {status}.")
        if status != 200:
            raise BlinkChanged(f"Blink answered {status} to the home screen request.")
        try:
            body = await response.json()
        except (ValueError, ClientError) as error:
            raise BlinkChanged("Blink's home screen answer was not readable.") from error
        if not isinstance(body, dict) or not isinstance(body.get("networks"), list):
            raise BlinkChanged("Blink's home screen answer has no list of networks.")
        return body

    async def storage(self, network_id: int, sync_id: int) -> dict | None:
        """What a Sync Module last reported about its USB drive, or None when
        Blink has nothing to say. A read: it does not make the module do work."""
        await self.ready()
        url = (f"{self._blink.urls.base_url}/api/v1/accounts/{int(self._auth.account_id)}"
               f"/networks/{int(network_id)}/sync_modules/{int(sync_id)}/local_storage/status")
        try:
            response = await self._session.get(
                url, headers={"Authorization": f"Bearer {self._auth.token}"},
                timeout=ClientTimeout(total=30))
            try:
                if response.status == 401:
                    raise NotSignedIn("Blink refused the saved sign-in.")
                if response.status != 200:
                    return None
                body = await response.json(content_type=None)
            finally:
                response.release()
        except PorchlightError:
            raise
        except (ClientError, asyncio.TimeoutError, TimeoutError, OSError, ValueError):
            return None
        return body if isinstance(body, dict) else None

    async def _json(self, method: str, url: str):
        """One request; returns (status, parsed body or None)."""
        send = {"POST": self._session.post, "DELETE": self._session.delete}.get(
            method, self._session.get)
        try:
            response = await send(url, headers={"Authorization": f"Bearer {self._auth.token}"},
                                  timeout=ClientTimeout(total=30))
            try:
                if response.status == 401:
                    raise NotSignedIn("Blink refused the saved sign-in.")
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None
                return response.status, body
            finally:
                response.release()
        except PorchlightError:
            raise
        except (ClientError, asyncio.TimeoutError, TimeoutError, OSError) as error:
            raise BlinkUnreachable() from error

    async def set_armed(self, network_id: int, armed: bool) -> None:
        """Ask Blink to arm or disarm one system."""
        await self.ready()
        word = "arm" if armed else "disarm"
        status, _body = await self._json(
            "POST", f"{self._blink.urls.base_url}/api/v1/accounts/{int(self._auth.account_id)}"
                    f"/networks/{int(network_id)}/state/{word}")
        if status == 429 or status >= 500:
            raise BlinkUnreachable(f"Blink answered {status}.")
        if status != 200:
            raise BlinkChanged(f"Blink answered {status} to the {word} request.")

    async def clip_list(self, start_time: str) -> dict:
        """One page of Blink's list of clips made since `start_time` (UTC,
        `YYYY-MM-DDTHH:MM:SSZ`), newest first. A read: nothing is fetched or changed."""
        await self.ready()
        status, body = await self._json(
            "POST", f"{self._blink.urls.base_url}/api/v4/accounts/{int(self._auth.account_id)}"
                    f"/media?start_time={start_time}")
        if status == 429 or status >= 500:
            raise BlinkUnreachable(f"Blink answered {status}.")
        if status != 200 or not isinstance(body, dict) or not isinstance(body.get("media"), list):
            raise BlinkChanged("Blink's clip list did not come back in the shape porchlight reads.")
        return body

    async def usb_erase(self, network_id: int, sync_id: int) -> None:
        """Ask Blink to delete every clip on a Sync Module's USB drive. Cannot be undone."""
        await self.ready()
        status, _body = await self._json(
            "DELETE", f"{self._blink.urls.base_url}/api/v1/accounts/{int(self._auth.account_id)}"
                      f"/networks/{int(network_id)}/sync_modules/{int(sync_id)}/local_storage")
        if status == 429 or status >= 500:
            raise BlinkUnreachable(f"Blink answered {status}.")
        if status not in (200, 202):
            raise BlinkChanged(f"Blink answered {status} to the request to delete the USB clips.")

    def clip_picture_path(self, address) -> str | None:
        """The path of a clip's picture, if the address Blink gave is one
        porchlight will ask for: this account, Blink's own server, that exact
        shape. Anything else is None, and is never sent."""
        return self._clip_path(address, CLIP_PICTURE_PATH)

    def clip_video_path(self, address) -> str | None:
        """The same test, for a clip's video."""
        return self._clip_path(address, CLIP_VIDEO_PATH)

    def _clip_path(self, address, shape: str) -> str | None:
        if not isinstance(address, str) or len(address) > 400:
            return None
        try:
            url = URL(address)
        except ValueError:  # not an address at all
            return None
        if url.is_absolute():
            base = URL(self._blink.urls.base_url)
            if url.scheme != "https" or url.host != base.host or url.port != 443:
                return None
        if url.query_string or url.fragment or "%" in url.raw_path:
            return None
        path = url.raw_path
        if not re.fullmatch(shape, path, re.ASCII):
            return None
        if f"/accounts/{int(self._auth.account_id)}/" not in path:
            return None
        return path

    async def thumbnail(self, path: str) -> bytes:
        """The picture Blink already holds for a camera. Wakes nothing."""
        body = await self._download(path, MAX_PICTURE_BYTES, "picture")
        if not body.startswith(b"\xff\xd8\xff"):
            raise BlinkChanged("Blink's answer to the picture request was not a JPEG.")
        return body

    async def video(self, path: str) -> bytes:
        """One clip's video, as Blink holds it."""
        body = await self._download(path, MAX_VIDEO_BYTES, "video", seconds=300)
        if body[4:8] != b"ftyp":
            raise BlinkChanged("Blink's answer to the video request was not an MP4.")
        return body

    async def _download(self, path: str, most: int, what: str, seconds: int = 30) -> bytes:
        await self.ready()
        try:
            response = await self._session.get(
                f"{self._blink.urls.base_url}{path}",
                headers={"Authorization": f"Bearer {self._auth.token}"},
                timeout=ClientTimeout(total=seconds, sock_read=30))
            try:
                status = response.status
                if status == 401:
                    raise NotSignedIn("Blink refused the saved sign-in.")
                if status == 404:
                    raise NoPicture()
                if status == 429 or status >= 500:
                    raise BlinkUnreachable(f"Blink answered {status}.")
                if status != 200:
                    raise BlinkChanged(f"Blink answered {status} to the {what} request.")
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body += chunk
                    if len(body) > most:
                        raise BlinkChanged(f"Blink's {what} is larger than porchlight accepts.")
            finally:
                response.release()
        except PorchlightError:
            raise
        except (ClientError, asyncio.TimeoutError, TimeoutError, OSError) as error:
            raise BlinkUnreachable() from error
        return bytes(body)


class SignInFailed(PorchlightError):
    """Blink did not accept the sign-in."""

    code = "sign_in_failed"
    fix = "Check the email, password and PIN, then run `porchlight login` again."


async def sign_in(session, email: str, password: str,
                  ask_pin: Callable[[], Awaitable[str]]) -> dict:
    """One interactive sign-in. Returns a record of tokens; the password is
    sent once to Blink's sign-in page and is not kept, returned or logged."""
    auth = Auth({"username": email}, no_prompt=True, session=session, save_password=False)
    auth.expiration_date = _NEVER
    hardware_id = str(uuid.uuid4()).upper()
    verifier, challenge = generate_pkce_pair()
    try:
        if not await api.oauth_authorize_request(auth, hardware_id, challenge):
            raise SignInFailed("Blink's sign-in page did not open.", fix="Try again later.")
        csrf = await api.oauth_get_signin_page(auth)
        if not csrf:
            raise BlinkChanged("Blink's sign-in page is not in the shape porchlight knows.")
        outcome = await api.oauth_signin(auth, email, password, csrf)
        del password
        if outcome == "2FA_REQUIRED":
            pin = (await ask_pin()).strip()
            if not await api.oauth_verify_2fa(auth, csrf, pin):
                raise SignInFailed("Blink did not accept the PIN.")
        elif outcome != "SUCCESS":
            raise SignInFailed("Blink did not accept the email and password.")
        code = await api.oauth_get_authorization_code(auth)
        if not code:
            raise BlinkChanged("Blink signed in but gave no authorisation code.")
        tokens = await api.oauth_exchange_code_for_token(auth, code, verifier, hardware_id)
    except PorchlightError:
        raise
    except (ClientError, asyncio.TimeoutError, TimeoutError, OSError) as error:
        raise BlinkUnreachable() from error
    if not isinstance(tokens, dict) or not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise SignInFailed("Blink signed in but issued no tokens.")
    auth.token = tokens["access_token"]
    expires_in = tokens.get("expires_in", 3600)
    tier = await _tier(auth)
    if not isinstance(tier, dict) or "tier" not in tier or "account_id" not in tier:
        raise BlinkUnreachable("Signed in, but Blink did not return the account's region.")
    return clean_record({
        "username": email, "refresh_token": tokens["refresh_token"], "hardware_id": hardware_id,
        "token": auth.token, "expires_in": expires_in,
        "expiration_date": time.time() + float(expires_in),
        "region_id": tier["tier"], "host": f"{tier['tier']}.immedia-semi.com",
        "account_id": tier["account_id"],
    })

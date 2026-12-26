"""The wire list.

Every request porchlight may send to Blink is named here. Anything else is
refused before a connection opens: other hosts, other paths, other methods,
unlisted query strings, redirects. Arm, disarm, delete, settings, motion on or off
and live view are absent, so they cannot be sent.

The list grows only when a feature that needs a request is built, and the
tests in tests/test_wire.py classify every request blinkpy knows how to make.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterable
from urllib.parse import parse_qs

from aiohttp import ClientSession, CookieJar
from yarl import URL

from .errors import WireRefused

OAUTH_HOST = "api.oauth.blink.com"
REST_HOST = re.compile(r"rest-[a-z0-9]+\.immedia-semi\.com")
LOOPBACK = ("127.0.0.1", "::1")
THUMBNAIL_PATH = (r"/api/v[0-9]+/media/accounts/[0-9]+/networks/[0-9]+"
                  r"/[a-z]+/[0-9]+/thumbnail/thumbnail\.jpg")


@dataclass(frozen=True)
class Rule:
    name: str
    method: str
    host: str  # "oauth" or "rest"
    path: str  # full-match regular expression
    form: tuple[tuple[str, str], ...] = ()  # form fields the body must carry
    query: bool = False  # may carry any query string
    query_keys: tuple[str, ...] = ()  # or only these keys, with plain values

    def matches(self, method: str, url: URL, data) -> bool:
        if method.upper() != self.method:
            return False
        host = url.host or ""
        if self.host == "oauth":
            if host != OAUTH_HOST:
                return False
        elif not REST_HOST.fullmatch(host):
            return False
        # judge the path exactly as it will be sent: no percent-escapes, ASCII only
        if "%" in url.raw_path or not re.fullmatch(self.path, url.raw_path, re.ASCII):
            return False
        if url.raw_query_string and not self.query:
            if not self.query_keys or "%" in url.raw_query_string:
                return False
            for key, value in url.query.items():
                if key not in self.query_keys or not re.fullmatch(r"[A-Za-z0-9]*", value, re.ASCII):
                    return False
        if self.form:
            if not isinstance(data, str):
                return False
            fields = parse_qs(data, keep_blank_values=True)
            for key, value in self.form:
                if fields.get(key) != [value]:
                    return False
            if "password" in fields or "username" in fields:
                return False
        return True


# Requests a signed-in porchlight may send. Read-only by construction.
READ_RULES: tuple[Rule, ...] = (
    Rule("token_refresh", "POST", "oauth", r"/oauth/token",
         form=(("grant_type", "refresh_token"),)),
    Rule("tier_info", "GET", "rest", r"/api/v1/users/tier_info"),
    Rule("homescreen", "GET", "rest", r"/api/v3/accounts/[0-9]+/homescreen"),
    # the picture Blink already holds for a camera; asking for it wakes nothing
    # how full the Sync Module's USB drive is, as the Sync Module last reported it
    Rule("storage_status", "GET", "rest",
         r"/api/v1/accounts/[0-9]+/networks/[0-9]+/sync_modules/[0-9]+/local_storage/status"),
    Rule("thumbnail", "GET", "rest", THUMBNAIL_PATH, query_keys=("ts", "ext")),
)


# Requests only `porchlight login` may send, in a session of its own that a
# person at a terminal starts. The password travels in `signin` and nowhere else.
LOGIN_RULES: tuple[Rule, ...] = (
    Rule("authorize", "GET", "oauth", r"/oauth/v2/authorize", query=True),
    Rule("signin_page", "GET", "oauth", r"/oauth/v2/signin"),
    Rule("signin", "POST", "oauth", r"/oauth/v2/signin"),
    Rule("verify_pin", "POST", "oauth", r"/oauth/v2/2fa/verify"),
    Rule("token_exchange", "POST", "oauth", r"/oauth/token",
         form=(("grant_type", "authorization_code"),)),
    Rule("tier_info", "GET", "rest", r"/api/v1/users/tier_info"),
)

_REDIRECTS = (301, 302, 303, 307, 308)
_MAX_HOPS = 4


def check(method: str, url: URL, data, rules: Iterable[Rule]) -> Rule:
    """Return the rule that permits this request, or raise WireRefused."""
    if url.scheme != "https" or url.port != 443 or url.user or url.password:
        raise WireRefused(f"refused {method} to {url.host}: not plain https")
    if url.fragment:
        raise WireRefused(f"refused {method} {url.host}{url.path}: fragment not permitted")
    for rule in rules:
        if rule.matches(method, url, data):
            return rule
    raise WireRefused(f"refused {method} {url.host}{url.path}: not on the wire list")


class GuardedSession:
    """The only HTTP object the adapter and blinkpy ever hold.

    It is deliberately not an aiohttp session: it has `get`, `post` and
    `close` and nothing else, so a call porchlight did not plan for fails
    instead of being sent.

    `mock_base` is for tests and `porchlight demo`: after the same check,
    the request goes to a mock on this machine instead of Blink. A mock that
    is not on loopback is refused.
    """

    def __init__(
        self,
        rules: Iterable[Rule] = READ_RULES,
        *,
        before_send: Callable[[Rule], Awaitable[None]] | None = None,
        mock_base: str | None = None,
        follow: bool = False,
    ):
        self._follow = follow  # follow redirects, each hop checked against the list
        self._rules = tuple(rules)
        self._before_send = before_send
        self._mock = URL(mock_base) if mock_base else None
        if self._mock is not None and self._mock.host not in LOOPBACK:
            raise WireRefused("a mock must be on this machine (loopback)")
        self._inner: ClientSession | None = None
        self.sent: list[str] = []  # rule names, in order; no URLs, no bodies

    async def _send(self, method: str, url, *, data=None, headers=None, timeout=None,
                    params=None, allow_redirects=None, **extra):
        if extra:
            raise WireRefused(f"refused {method}: unexpected options {sorted(extra)}")
        target = URL(str(url))
        if params:
            target = target.with_query(params)
        if allow_redirects and not self._follow:
            raise WireRefused(f"refused {method}: this session never follows redirects")
        follow = self._follow and allow_redirects is not False
        for _hop in range(_MAX_HOPS + 1):
            rule = check(method, target, data, self._rules)
            if self._before_send is not None:
                await self._before_send(rule)
            real = target
            if self._mock is not None:
                real = (target.with_scheme(self._mock.scheme)
                        .with_host(self._mock.host).with_port(self._mock.port))
            if self._inner is None:
                # the mock lives on an IP address, which the default jar ignores
                jar = CookieJar(unsafe=True) if self._mock is not None else None
                self._inner = ClientSession(cookie_jar=jar)
            kwargs = {"data": data, "headers": headers, "allow_redirects": False}
            if timeout is not None:
                kwargs["timeout"] = timeout
            self.sent.append(rule.name)
            response = await self._inner.request(method, real, **kwargs)
            if not follow or response.status not in _REDIRECTS:
                return response
            location = response.headers.get("Location", "")
            response.release()
            target = target.join(URL(location))  # judged as Blink's address, not the mock's
            method, data = "GET", None
        raise WireRefused("refused: too many redirects")

    async def get(self, url, **kw):
        return await self._send("GET", url, **kw)

    async def post(self, url, **kw):
        return await self._send("POST", url, **kw)

    async def close(self):
        if self._inner is not None:
            await self._inner.close()
            self._inner = None

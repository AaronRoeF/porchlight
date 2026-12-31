"""The wire list: what may be sent to Blink, and proof the rest is refused."""

import asyncio
import inspect
import re
from pathlib import Path

import pytest
from yarl import URL

from porchlight.errors import WireRefused
from porchlight.wire import READ_RULES, GuardedSession, check

REST = "https://rest-x001.immedia-semi.com"
OAUTH = "https://api.oauth.blink.com"
REFRESH = "grant_type=refresh_token&refresh_token=x&client_id=ios&scope=client&hardware_id=h"


def permitted(method, url, data=None):
    try:
        return check(method, URL(url), data, READ_RULES).name
    except WireRefused:
        return None


def test_the_wire_list_is_exactly_this():
    """Adding a request is a reviewed change: this list must be edited too."""
    assert [(r.name, r.method, r.host, r.path) for r in READ_RULES] == [
        ("token_refresh", "POST", "oauth", r"/oauth/token"),
        ("tier_info", "GET", "rest", r"/api/v1/users/tier_info"),
        ("homescreen", "GET", "rest", r"/api/v3/accounts/[0-9]+/homescreen"),
        ("storage_status", "GET", "rest",
         r"/api/v1/accounts/[0-9]+/networks/[0-9]+/sync_modules/[0-9]+/local_storage/status"),
        ("thumbnail", "GET", "rest",
         r"/api/v[0-9]+/media/accounts/[0-9]+/networks/[0-9]+/[a-z]+/[0-9]+/thumbnail/thumbnail\.jpg"),
    ]


def test_permits_the_three_reads():
    assert permitted("POST", f"{OAUTH}/oauth/token", REFRESH) == "token_refresh"
    assert permitted("GET", f"{REST}/api/v1/users/tier_info") == "tier_info"
    assert permitted("GET", f"{REST}/api/v3/accounts/1001/homescreen") == "homescreen"


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/v1/accounts/1001/networks/5001/state/arm"),
    ("POST", "/api/v1/accounts/1001/networks/5001/state/disarm"),
    ("POST", "/network/5001/camera/9001/enable"),
    ("POST", "/network/5001/camera/9001/disable"),
    ("POST", "/network/5001/camera/9001/update"),
    ("POST", "/network/5001/camera/9001/clip"),
    ("POST", "/network/5001/camera/9001/thumbnail"),
    ("POST", "/api/v6/accounts/1001/networks/5001/cameras/9001/liveview"),
    ("POST", "/api/v1/accounts/1001/networks/5001/owls/9101/config"),
    ("POST", "/api/v1/accounts/1001/networks/5001/owls/9101/lights/on"),
    ("POST", "/api/v1/accounts/1001/notifications/configuration"),
    ("POST", "/api/v4/account/1001/client/77/logout"),
    ("POST", "/api/v1/accounts/1001/media/delete"),
    ("POST", "/api/v1/accounts/1001/networks/5001/sync_modules/7001/local_storage/manifest/1/clip/delete/2"),
    ("POST", "/api/v3/accounts/1001/homescreen"),
    ("GET", "/api/v3/accounts/1001/homescreen/../networks/5001/state/arm"),
    ("GET", "/api/v3/accounts/abc/homescreen"),
    ("GET", "/api/v3/accounts/1%2Fhomescreen"),
    ("GET", "/api/v3/accounts/\u0661\u0662/homescreen"),  # digits, but not ASCII ones
    ("DELETE", "/api/v3/accounts/1001/homescreen"),
])
def test_refuses_everything_else(method, path):
    assert permitted(method, REST + path) is None


@pytest.mark.parametrize("url", [
    "http://rest-x001.immedia-semi.com/api/v1/users/tier_info",
    "https://rest-x001.immedia-semi.com:8443/api/v1/users/tier_info",
    "https://user:pw@rest-x001.immedia-semi.com/api/v1/users/tier_info",
    "https://rest-x001.immedia-semi.com.evil.test/api/v1/users/tier_info",
    "https://evil-rest-x001.immedia-semi.com/api/v1/users/tier_info",
    "https://rest-x001.immedia-semi.com.:443/api/v1/users/tier_info",
    "https://immedia-semi.com/api/v1/users/tier_info",
    "https://api.oauth.blink.com/api/v1/users/tier_info",
    "https://rest-x001.immedia-semi.com/api/v1/users/tier_info?x=1",
    "https://127.0.0.1/api/v1/users/tier_info",
])
def test_refuses_wrong_host_scheme_port_or_query(url):
    assert permitted("GET", url) is None


@pytest.mark.parametrize("body", [
    "grant_type=password&username=a&password=b",
    "grant_type=refresh_token&refresh_token=x&password=b",
    "grant_type=authorization_code&code=x",
    "grant_type=refresh_token&grant_type=password&refresh_token=x",
    None,
    {"grant_type": "refresh_token"},
])
def test_token_route_takes_only_a_refresh(body):
    assert permitted("POST", f"{OAUTH}/oauth/token", body) is None


def test_sign_in_routes_are_not_reachable():
    for method, path in (("GET", "/oauth/v2/authorize"), ("GET", "/oauth/v2/signin"),
                         ("POST", "/oauth/v2/signin"), ("POST", "/oauth/v2/2fa/verify")):
        assert permitted(method, OAUTH + path) is None


def test_session_has_only_get_post_delete_close():
    session = GuardedSession()
    for name in ("put", "patch", "head", "request", "ws_connect"):
        assert not hasattr(session, name)


def test_an_everyday_session_refuses_every_delete():
    async def run():
        session = GuardedSession()
        for path in ("/api/v1/accounts/1/networks/2/sync_modules/3/local_storage",
                     "/api/v3/accounts/1001/homescreen", "/api/v1/users/tier_info"):
            with pytest.raises(WireRefused):
                await session.delete(REST + path)
        assert session.sent == []
        await session.close()
    asyncio.run(run())


def test_session_refuses_before_any_connection():
    async def run():
        session = GuardedSession()
        with pytest.raises(WireRefused):
            await session.post(f"{REST}/api/v1/accounts/1001/networks/5001/state/arm")
        with pytest.raises(WireRefused):
            await session.get(f"{REST}/api/v1/users/tier_info", allow_redirects=True)
        assert session._inner is None and session.sent == []
    asyncio.run(run())


def test_mock_must_be_on_this_machine():
    with pytest.raises(WireRefused):
        GuardedSession(mock_base="http://192.0.2.10:8080")


# --- every request blinkpy knows how to make is classified -----------------

READS = {"request_homescreen", "request_local_storage_status"}
REFUSED = {
    # changes something, commands hardware, or is not built yet
    "request_system_arm", "request_system_disarm", "request_set_notification_flag",
    "request_motion_detection_enable", "request_motion_detection_disable",
    "request_update_config", "request_floodlight", "request_camera_action",
    "request_camera_liveview", "request_new_image", "request_new_video",
    "request_network_update", "request_logout", "request_local_storage_manifest",
    "request_local_storage_clip", "get_local_storage_manifest",
    "_request_clip_page", "_request_media_page",
    # reads porchlight does not use
    "request_networks", "request_user", "request_network_status", "request_syncmodule",
    "request_notification_flags", "request_command_status", "request_command_done",
    "request_sync_events", "request_video_count", "request_videos", "request_clips",
    "request_cameras", "request_camera_info", "request_camera_usage",
    "request_camera_sensors", "request_doorbell_config",
    "request_get_config", "request_homescreen_v4",
    # destructive or hardware commands on a Sync Module's USB drive
    "request_local_storage_delete_all", "request_local_storage_format",
    "request_local_storage_eject", "request_local_storage_mount",
}
NOT_VIA_BLINK = {"request_login", "request_tier"}  # take auth, covered by other tests
PLUMBING = {"http_get", "http_post", "http_delete", "wait_for_command"}
SIGN_IN = {"oauth_authorize_request", "oauth_exchange_code_for_token",
           "oauth_get_authorization_code", "oauth_get_signin_page", "oauth_signin",
           "oauth_verify_2fa", "oauth_refresh_token"}  # only the last is ever called

ARGS = {"network": 5001, "camera_id": 9001, "sync_id": 7001, "manifest_id": 1,
        "manifest_request_id": 1, "clip_id": 2, "command_id": 3, "camera_type": "",
        "product_type": "owl", "data_dict": {}, "data": {}, "enable": True, "action": "snap",
        "time": None, "page": 0, "pagination_key": None, "arm_action": "enable"}


def blinkpy_request_functions():
    from blinkpy import api
    return {name: fn for name, fn in vars(api).items()
            if inspect.iscoroutinefunction(inspect.unwrap(fn))
            and getattr(inspect.unwrap(fn), "__module__", "") == api.__name__
            and name not in PLUMBING and name not in SIGN_IN}


def test_blinkpy_sign_in_functions_are_the_known_set():
    from blinkpy import api
    assert {n for n in vars(api) if n.startswith("oauth_")} == SIGN_IN


def test_every_blinkpy_request_is_classified():
    names = set(blinkpy_request_functions())
    unclassified = names - READS - REFUSED - NOT_VIA_BLINK
    assert not unclassified, f"new blinkpy requests need a decision: {sorted(unclassified)}"


def test_every_blinkpy_request_is_permitted_or_refused_as_classified(monkeypatch):
    """Call each blinkpy request for real and judge the URL it builds."""
    from blinkpy import api
    from blinkpy.helpers.util import BlinkURLHandler

    built: list[tuple[str, str]] = []

    class Auth:
        header = {"Authorization": "Bearer t"}

        async def query(self, url=None, reqtype="get", **kw):
            built.append((reqtype.upper(), url))
            return None

    class Blink:
        auth = Auth()
        urls = BlinkURLHandler("x001")
        account_id = 1001
        client_id = 77

    async def no_wait(*a, **kw):
        return True

    monkeypatch.setattr(api, "wait_for_command", no_wait)
    results = {}

    async def run():
        for name, fn in sorted(blinkpy_request_functions().items()):
            if name in NOT_VIA_BLINK:
                continue
            params = list(inspect.signature(inspect.unwrap(fn)).parameters.values())[1:]
            kwargs = {p.name: ARGS[p.name] for p in params
                      if p.kind is p.POSITIONAL_OR_KEYWORD and p.name in ARGS}
            built.clear()
            try:
                await fn(Blink(), **kwargs, force=True) if any(
                    p.kind is p.VAR_KEYWORD for p in params) else await fn(Blink(), **kwargs)
            except Exception:
                pass
            results[name] = [permitted(method, url) for method, url in built]

    asyncio.run(run())
    assert results["request_homescreen"] == ["homescreen"]
    for name in REFUSED:
        assert results[name], f"{name} built no request; the test cannot judge it"
        assert not any(results[name]), f"{name} would be sent: {results[name]}"


def test_only_the_adapter_imports_blinkpy():
    source = Path(__file__).resolve().parents[1] / "src" / "porchlight"
    importers = sorted(path.name for path in source.glob("*.py")
                       if re.search(r"^\s*(from|import)\s+blinkpy\b", path.read_text(), re.M))
    assert importers == ["adapter.py"]


PICTURE = REST + "/api/v3/media/accounts/1/networks/2/catalina/3/thumbnail/thumbnail.jpg"


def test_the_picture_request_is_permitted_only_in_its_exact_shape():
    assert permitted("GET", PICTURE + "?ts=1768068000&ext=") == "thumbnail"
    assert permitted("GET", PICTURE) == "thumbnail"
    for method, url in (
        ("POST", PICTURE + "?ts=1&ext="),                       # a command, not a read
        ("GET", PICTURE + "?ts=1&ext=&next=1"),                 # a query key not listed
        ("GET", PICTURE + "?ts=1%0A&ext="),                     # an escaped value
        ("GET", PICTURE + "?ts=../../x&ext="),                  # a value that is not plain
        ("GET", PICTURE.replace("thumbnail.jpg", "clip.mp4")),  # another file
        ("GET", PICTURE.replace("/thumbnail/thumbnail.jpg", "/thumbnail")),
        ("GET", PICTURE.replace("rest-x001.immedia-semi.com", "example.test")),
        ("GET", PICTURE.replace("immedia-semi.com/", "immedia-semi.com@example.test/")),
        ("GET", REST + "/api/v3/accounts/1/homescreen?ts=1"),   # no other request gains a query
    ):
        assert permitted(method, url) is None, (method, url)


def test_a_refusal_does_not_carry_account_or_device_numbers():
    from yarl import URL
    from porchlight.wire import READ_RULES, WireRefused, check

    url = URL(f"{REST}/api/v1/accounts/1001/networks/5001/camera/9001/config")
    with pytest.raises(WireRefused) as refused:
        check("POST", url, None, READ_RULES)
    text = str(refused.value)
    assert "accounts/N/networks/N/camera/N/config" in text
    assert "1001" not in text and "5001" not in text and "9001" not in text

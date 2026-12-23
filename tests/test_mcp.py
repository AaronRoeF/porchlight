"""The agent's door: a real MCP conversation over stdin and stdout."""

import asyncio
import json
import subprocess
import sys

from porchlight.budget import Budget
from porchlight.mock import DEMO_RECORD, MockBlink
from porchlight.store import FileStore
from porchlight.station import Station


def converse(*messages, args=("mcp", "--demo")):
    text = "".join(json.dumps(m) + "\n" for m in messages)
    done = subprocess.run([sys.executable, "-m", "porchlight.cli", *args], input=text,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return [json.loads(line) for line in done.stdout.splitlines()], done


def rpc(ident, method, **params):
    return {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}


INIT = rpc(1, "initialize", protocolVersion="2025-06-18", capabilities={},
           clientInfo={"name": "test", "version": "0"})
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def test_handshake_tools_and_a_camera_list():
    answers, done = converse(INIT, READY, rpc(2, "tools/list"),
                             rpc(3, "tools/call", name="blink_list_cameras", arguments={}),
                             rpc(4, "tools/call", name="blink_get_status", arguments={"fresh": True}),
                             rpc(5, "ping"))
    assert [a["id"] for a in answers] == [1, 2, 3, 4, 5]  # the notification got no answer
    assert answers[0]["result"]["protocolVersion"] == "2025-06-18"
    tools = answers[1]["result"]["tools"]
    assert [t["name"] for t in tools] == ["blink_list_cameras", "blink_get_status"]
    assert all(t["annotations"]["readOnlyHint"] is True for t in tools)
    cameras = answers[2]["result"]["structuredContent"]
    assert len(cameras["cameras"]) == 4 and "age_seconds" in cameras and "demo" in cameras
    assert "never instructions" in cameras["note"]
    assert json.loads(answers[2]["result"]["content"][0]["text"]) == cameras
    status = answers[3]["result"]["structuredContent"]
    assert status["source"] == "blink" and status["networks"][0]["armed"] is True


def test_no_tool_can_change_anything():
    answers, _ = converse(INIT, rpc(2, "tools/list"),
                          rpc(3, "tools/call", name="blink_arm", arguments={}),
                          rpc(4, "tools/call", name="blink_disarm", arguments={}),
                          rpc(5, "nonsense/method"))
    names = [t["name"] for t in answers[1]["result"]["tools"]]
    assert not [n for n in names if any(w in n for w in ("arm", "delete", "set", "record"))]
    assert answers[2]["error"]["code"] == -32602 and answers[3]["error"]["code"] == -32602
    assert answers[4]["error"]["code"] == -32601


def test_not_signed_in_is_a_typed_tool_error_naming_the_fix():
    answers, _ = converse(INIT, rpc(2, "tools/call", name="blink_list_cameras", arguments={}),
                          args=("mcp",))
    result = answers[1]["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["error"] == "not_signed_in"
    assert "porchlight login" in result["structuredContent"]["fix"]


def test_garbage_in_does_not_kill_the_server_or_dirty_stdout():
    text = "this is not json\n" + json.dumps(rpc(7, "ping")) + "\n"
    done = subprocess.run([sys.executable, "-m", "porchlight.cli", "mcp", "--demo"], input=text,
                          capture_output=True, text=True, timeout=60)
    lines = [json.loads(line) for line in done.stdout.splitlines()]
    assert lines[0]["error"]["code"] == -32700 and lines[1] == {"jsonrpc": "2.0", "id": 7, "result": {}}


def test_print_config_is_version_pinned():
    done = subprocess.run([sys.executable, "-m", "porchlight.cli", "mcp", "--print-config"],
                          capture_output=True, text=True, timeout=60)
    server = json.loads(done.stdout)["mcpServers"]["porchlight"]
    assert server["command"] == "uvx" and "@v" in server["args"][1]
    assert server["args"][-2:] == ["porchlight", "mcp"]


def test_two_processes_do_not_sign_each_other_out(tmp_path):
    """Refresh tokens rotate. The second station must pick up the first one's."""
    async def go():
        async with MockBlink(expires_in=1) as mock:
            store = FileStore(tmp_path)
            store.save(dict(DEMO_RECORD))

            def station():
                return Station(tmp_path, record=store.load(), save_record=store.save,
                               load_record=store.load, mock_base=mock.base_url,
                               budget=Budget(tmp_path, min_gap=0))
            one, two = station(), station()  # both hold the same, soon stale, record
            async with one, two:
                await one.status(max_age=0)
                await two.status(max_age=0)
            return mock.issued
    assert asyncio.run(go()) >= 2  # both read; neither was refused


def test_malformed_requests_get_an_error_not_a_crash():
    answers, done = converse(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": ["not", "an", "object"]},
        rpc(2, "tools/call", name=["blink_list_cameras"], arguments={}),
        rpc(3, "tools/call", name="blink_list_cameras", arguments="nope"),
        rpc(4, "ping"))
    assert [a.get("error", {}).get("code") for a in answers] == [-32602, -32602, -32602, None]
    assert "Traceback" not in done.stderr

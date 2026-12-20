import json
import subprocess
import sys


def porchlight(*args):
    return subprocess.run([sys.executable, "-m", "porchlight.cli", *args],
                          capture_output=True, text=True, timeout=60)


def test_demo_shows_invented_cameras_and_says_it_is_a_demo():
    done = porchlight("demo")
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("DEMO:")
    assert "maple-house/front-door" in done.stdout and "cedar-cabin/kitchen" in done.stdout
    assert "not affiliated" in done.stdout


def test_demo_json():
    data = json.loads(porchlight("demo", "--json").stdout)
    assert data["demo"] is True and len(data["cameras"]) == 4


def test_cameras_without_sign_in_names_the_fix():
    done = porchlight("cameras")
    assert done.returncode == 1
    assert "not_signed_in" in done.stderr and "porchlight login" in done.stderr
    as_json = json.loads(porchlight("status", "--json").stdout)
    assert as_json["error"] == "not_signed_in"

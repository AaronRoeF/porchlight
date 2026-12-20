"""The `porchlight` command."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import sys
import tempfile

from . import __version__, paths
from .errors import PorchlightError
from .secrets import default_store
from .station import Station
from .wire import LOGIN_RULES, GuardedSession

SOURCE = "git+https://github.com/AaronRoeF/porchlight"
NOTICE = "porchlight is unofficial: not affiliated with or endorsed by Blink or Amazon."
DEMO_BANNER = "DEMO: invented cameras served from this machine. No Blink account, no network."


def _age(seconds: int) -> str:
    return "just now" if seconds < 5 else f"{seconds} s ago"


def print_cameras(result: dict) -> None:
    rows = [("CAMERA", "KIND", "MOTION", "BATTERY", "TEMP", "LAST UPDATE")]
    for cam in result["cameras"]:
        temp = cam.get("temperature_f")
        rows.append((cam["key"], cam["kind"], "on" if cam["motion_detection"] else "off",
                     str(cam.get("battery") or "-"), f"{temp} F" if temp is not None else "-",
                     str(cam.get("updated_at") or "-")))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    print(f"({len(result['cameras'])} cameras, read {_age(result['age_seconds'])} from {result['source']})")


def print_status(result: dict) -> None:
    for net in result["networks"]:
        print(f"{net['name']}: {'armed' if net['armed'] else 'disarmed'}")
        for module in net["sync_modules"]:
            print(f"  Sync Module: {'online' if module['online'] else 'OFFLINE'}, "
                  f"local storage {module['local_storage']}")
        for cam in net["cameras"]:
            print(f"  {cam['name']}: motion {'on' if cam['motion_detection'] else 'off'}"
                  + (f", battery {cam['battery']}" if cam.get("battery") else ""))
    print(f"(read {_age(result['age_seconds'])} from {result['source']}; "
          f"{result['budget_left_this_hour']} calls left this hour)")


class NeedsAPerson(PorchlightError):
    """Sign-in has to be typed by a person at a terminal."""

    code = "needs_a_person"
    fix = "Open a terminal and run `porchlight login` yourself. An agent cannot do this step."


class Terminal:
    """Reads the email, password and PIN from the keyboard, never from
    arguments, the environment or a pipe."""

    def check(self) -> None:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise NeedsAPerson()

    def email(self) -> str:
        return input("Blink email: ").strip()

    def password(self) -> str:
        return getpass.getpass("Blink password (not shown, not saved): ")

    async def pin(self) -> str:
        return input("PIN Blink just sent you: ").strip()

    def say(self, text: str) -> None:
        print(text)


async def login(io, store, *, mock_base: str | None = None) -> dict:
    """Sign in once and save the tokens. Returns the saved record."""
    from .adapter import sign_in  # the only blinkpy importer

    io.check()
    io.say(NOTICE)
    io.say("Your password goes to Blink's sign-in page once. porchlight does not save it.")
    session = GuardedSession(LOGIN_RULES, mock_base=mock_base, follow=True)
    try:
        record = await sign_in(session, io.email(), io.password(), io.pin)
    finally:
        await session.close()
    store.save(record)
    io.say(f"Signed in. The sign-in is saved in {store.name}. Try `porchlight cameras`.")
    return record


def logout(store, home) -> bool:
    removed = store.delete()
    for leftover in ("status.json",):
        (home / leftover).unlink(missing_ok=True)
    return removed


async def _run(args) -> int:
    if args.command == "demo":
        from .budget import Budget
        from .mock import DEMO_RECORD, MockBlink

        with tempfile.TemporaryDirectory(prefix="porchlight-demo-") as folder:
            async with MockBlink() as mock:
                async with Station(folder, record=dict(DEMO_RECORD), mock_base=mock.base_url,
                                   budget=Budget(folder, min_gap=0)) as station:
                    cameras, status = await station.cameras(), await station.status()
        if args.json:
            print(json.dumps({"demo": True, "cameras": cameras["cameras"],
                              "networks": status["networks"]}, indent=2))
        else:
            print(DEMO_BANNER + "\n")
            print_cameras(cameras)
            print()
            print_status(status)
            print("\nNext: `porchlight login` signs in to your own account. " + NOTICE)
        return 0
    if args.command == "mcp" and args.print_config:
        print(json.dumps({"mcpServers": {"porchlight": {
            "command": "uvx", "args": ["--from", f"{SOURCE}@v{__version__}", "porchlight", "mcp"]}}},
            indent=2))
        return 0
    if args.command == "mcp" and args.demo:
        from .budget import Budget
        from .mcp import serve
        from .mock import DEMO_RECORD, MockBlink
        from .secrets import MemoryStore

        with tempfile.TemporaryDirectory(prefix="porchlight-demo-") as folder:
            async with MockBlink() as mock:
                memory = MemoryStore(dict(DEMO_RECORD))
                await serve(lambda: Station(
                    folder, record=memory.load(), save_record=memory.save,
                    load_record=memory.load, mock_base=mock.base_url,
                    budget=Budget(folder, min_gap=0)), demo=True)
        return 0
    home = paths.ensure(paths.home())
    if args.command == "login":
        Terminal().check()  # before touching the secret store
        await login(Terminal(), default_store(home))
        return 0
    store = default_store(home)
    if args.command == "logout":
        if logout(store, home):
            print("Removed the sign-in and cached status from this machine.\n"
                  "This computer may still be listed in the Blink app's account settings; "
                  "remove it there to end the session on Blink's side.")
        else:
            print("There was no sign-in on this machine.")
        return 0
    if args.command == "mcp":
        from .mcp import serve

        await serve(lambda: Station(home, record=store.load(), save_record=store.save,
                                    load_record=store.load))
        return 0
    async with Station(home, record=store.load(), save_record=store.save,
                       load_record=store.load) as station:
        max_age = 0 if getattr(args, "fresh", False) else 60
        result = await (station.cameras(max_age=max_age) if args.command == "cameras"
                        else station.status(max_age=max_age))
    if args.json:
        print(json.dumps(result, indent=2))
    elif args.command == "cameras":
        print_cameras(result)
    else:
        print_status(result)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="porchlight", description=NOTICE)
    parser.add_argument("--version", action="version", version=f"porchlight {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("demo", "show invented cameras; needs no account"),
                       ("cameras", "list your cameras"),
                       ("status", "armed state, Sync Modules and cameras"),
                       ("login", "sign in to Blink (you run this yourself)"),
                       ("logout", "remove the sign-in from this machine"),
                       ("mcp", "serve your agent over MCP (stdio); read-only")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--json", action="store_true", help="machine-readable output")
        if name == "mcp":
            cmd.add_argument("--demo", action="store_true", help="serve invented cameras; no account")
            cmd.add_argument("--print-config", action="store_true",
                             help="print a config block for MCP clients and exit")
        if name in ("cameras", "status"):
            cmd.add_argument("--fresh", action="store_true", help="ask Blink now, skip the cache")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except PorchlightError as error:
        if getattr(args, "json", False):
            print(json.dumps(error.as_dict()))
        else:
            print(f"error: {error.code}: {error.message}", file=sys.stderr)
            if error.fix:
                print(f"fix:   {error.fix}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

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
from .store import default_store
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
            usb = module.get("usb")
            if usb:
                used = usb.get("used_percent")
                drive = (f"; USB drive {usb['state']}"
                         + (f", {used}% used" if used is not None else "")
                         + (", FULL" if usb.get("full") else ""))
            else:
                drive = "; no USB report" + ("" if module["online"] else " while offline")
            print(f"  Sync Module: {'online' if module['online'] else 'OFFLINE'}, "
                  f"local storage {module['local_storage']}{drive}")
        for cam in net["cameras"]:
            print(f"  {cam['name']}: motion {'on' if cam['motion_detection'] else 'off'}"
                  + (f", battery {cam['battery']}" if cam.get("battery") else ""))
    print(f"(read {_age(result['age_seconds'])} from {result['source']}; "
          f"{result['budget_left_this_hour']} calls left this hour)")


def print_clips(result: dict) -> None:
    import datetime

    clips = result["clips"]
    rows = []
    for clip in clips:
        try:
            when = datetime.datetime.fromisoformat(clip["at"]).astimezone().strftime("%a %H:%M:%S")
        except (ValueError, OverflowError, OSError):
            when = clip["at"]
        seconds = f"{clip['seconds']}s" if clip.get("seconds") is not None else "-"
        rows.append((when, clip["camera"], seconds, ", ".join(clip["detected"]) or "-"))
    if rows:
        width = max(len(row[1]) for row in rows + [("", "CAMERA", "", "")])
        print(f"{'WHEN':<12}  {'CAMERA':<{width}}  {'LENGTH':<6}  BLINK SAW")
        for when, camera, seconds, saw in rows:
            print(f"{when:<12}  {camera:<{width}}  {seconds:<6}  {saw}")
    hours = result["minutes"] / 60
    span = f"{result['minutes']} minutes" if result["minutes"] < 120 else f"{round(hours, 1):g} hours"
    print(f"({len(clips)} clip{'' if len(clips) == 1 else 's'} in the last {span}"
          + ("; there are more, only the newest are shown" if result.get("more") else "")
          + f"; {result['budget_left_this_hour']} calls left this hour)")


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
    import shutil

    removed = store.delete()
    for leftover in ("status.json", "pictures.on", "controls.on", "videos.on"):
        (home / leftover).unlink(missing_ok=True)
    pictures = home / "pictures"
    if pictures.is_symlink():
        pictures.unlink()  # the link goes; what it points at was never porchlight's
    elif pictures.exists():
        shutil.rmtree(pictures)  # a failure here is reported, not hidden
    return removed


def _long_age(seconds: int) -> str:
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = seconds // size
            return f"{count} {word}{'s' if count != 1 else ''} ago"
    return "just now"


def print_snapshot(result: dict) -> None:
    print(result["path"])
    print(f"(taken {result['taken_at']}, {_long_age(result['age_seconds'])}; "
          f"{result['bytes']} bytes, from {result['source']}; the camera was not woken)")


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
        from .store import MemoryStore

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
        removed = logout(store, home)
        if (home / "videos").exists():
            print(f"Clips you kept are still in {home / 'videos'}; delete that folder "
                  "yourself if you want them gone.")
        if removed:
            print("Removed the sign-in, cached status and saved pictures from this machine.\n"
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
    if args.command in ("pictures", "controls", "videos"):
        station = Station(home)
        name = args.command
        if args.switch:
            if not (sys.stdin.isatty() and sys.stderr.isatty()):
                raise NeedsAPerson(
                    f"Turning {name} on or off has to be done by a person at a terminal.",
                    fix=f"Open a terminal and run `porchlight {name} on` yourself.")
            getattr(station, f"set_{name}")(args.switch == "on")
        on = getattr(station, f"{name}_on")()
        if args.json:
            print(json.dumps({name: "on" if on else "off"}))
        elif name == "pictures":
            print("Pictures are on: `porchlight snapshot` saves camera pictures on this machine."
                  if on else "Pictures are off. `porchlight pictures on` turns them on.")
        elif name == "videos":
            print("Videos are on: `porchlight clip-video` and `porchlight keep` save clips on this "
                  "machine." if on else "Videos are off. `porchlight videos on` turns them on.")
        else:
            print("Controls are on: `porchlight arm`, `porchlight disarm` and `porchlight erase-usb` "
                  "work on this machine, for you and for any program that can run commands as you."
                  if on else "Controls are off. `porchlight controls on` turns them on.")
        return 0
    if args.command in ("arm", "disarm", "erase-usb"):
        from .errors import NeedsConfirmation
        from .wire import ARM_RULES, READ_RULES, USB_ERASE_RULES

        doing = ("delete every clip on its USB drive (this cannot be undone)"
                 if args.command == "erase-usb" else f"{args.command} it")
        confirm = args.confirm
        at_terminal = sys.stdin.isatty() and sys.stderr.isatty()
        if args.command == "erase-usb":
            # cannot be undone, so --confirm is not enough: a person types the name
            if not at_terminal:
                raise NeedsAPerson(
                    "Erasing a USB drive has to be done by a person at a terminal.",
                    fix=f"Open a terminal and run `porchlight erase-usb {args.system}` yourself.")
            confirm = None
        if confirm is None and at_terminal:
            confirm = input(f"Type the system's name ({args.system}) to {doing}: ").strip()
        if confirm != args.system:
            raise NeedsConfirmation()
        if args.command == "erase-usb":
            async with Station(home, record=store.load(), save_record=store.save,
                               load_record=store.load,
                               rules=READ_RULES + USB_ERASE_RULES) as station:
                result = await station.erase_usb(args.system)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print(f"Asked Blink to delete every clip on {result['system']}'s USB drive. "
                      "The Sync Module does it in its own time; "
                      "`porchlight status --fresh` shows how full the drive is.")
            return 0
        async with Station(home, record=store.load(), save_record=store.save,
                           load_record=store.load, rules=READ_RULES + ARM_RULES) as station:
            result = await station.set_armed(args.system, args.command == "arm")
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Asked Blink to set {result['system']} to {result['requested']} "
                  f"(it was {result['was']}). `porchlight status --fresh` shows the result.")
        return 0
    if args.command == "clips":
        from .wire import CLIP_RULES, READ_RULES

        async with Station(home, record=store.load(), save_record=store.save,
                           load_record=store.load, rules=READ_RULES + CLIP_RULES) as station:
            result = await station.clips(args.since)
        if args.person:
            result["clips"] = [clip for clip in result["clips"] if "person" in clip["detected"]]
        print(json.dumps(result, indent=2)) if args.json else print_clips(result)
        return 0
    if args.command in ("clip-video", "keep"):
        from .wire import CLIP_RULES, CLIP_VIDEO_RULES, READ_RULES

        async with Station(home, record=store.load(), save_record=store.save, load_record=store.load,
                           rules=READ_RULES + CLIP_RULES + CLIP_VIDEO_RULES) as station:
            if args.command == "clip-video":
                result = await station.clip_video(args.clip, args.since)
            else:
                result = await station.keep(args.since, args.person, args.limit)
        if args.json:
            print(json.dumps(result, indent=2))
        elif args.command == "clip-video":
            print(result["path"])
            print(f"(clip {result['clip']}, {result['camera']}, {result['at']}; "
                  f"{result['bytes']} bytes" + ("; it was already here)" if result.get("already_here") else ")"))
        else:
            for one in result["saved"]:
                print(one["path"])
            print(f"Saved {len(result['saved'])} clip(s) to {result['folder']}; "
                  f"{result['already_here']} were already there"
                  + (f"; {result['left']} more to fetch, run it again" if result["left"] else "")
                  + (f"; {result['no_video']} had no video porchlight could fetch" if result["no_video"] else "") + ".")
            if result["more"]:
                print("Blink has older clips in that time than one list shows. Run `porchlight keep` "
                      "with a shorter --since, and more often.")
        return 0
    if args.command == "clip-picture":
        from .wire import CLIP_PICTURE_RULES, CLIP_RULES, READ_RULES

        async with Station(home, record=store.load(), save_record=store.save, load_record=store.load,
                           rules=READ_RULES + CLIP_RULES + CLIP_PICTURE_RULES) as station:
            result = await station.clip_picture(args.clip, args.since)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(result["path"])
            print(f"(the picture Blink keeps for clip {result['clip']}, {result['camera']}, "
                  f"{result['at']}; {result['bytes']} bytes)")
        return 0
    if args.command == "snapshot":
        async with Station(home, record=store.load(), save_record=store.save,
                           load_record=store.load) as station:
            result = await station.snapshot(args.camera)
        print(json.dumps(result, indent=2)) if args.json else print_snapshot(result)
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
                       ("logout", "remove the sign-in and saved pictures from this machine"),
                       ("pictures", "show, or turn on or off, saving camera pictures"),
                       ("snapshot", "save the latest picture Blink holds for a camera"),
                       ("clips", "list recent clips: when, which camera, and what Blink saw"),
                       ("clip-picture", "save the still picture Blink keeps for a clip (pictures must be on)"),
                       ("videos", "show, or turn on or off, saving clips' videos"),
                       ("clip-video", "save one clip's video on this machine (videos must be on)"),
                       ("keep", "save every recent clip not on this machine yet (videos must be on)"),
                       ("controls", "show, or turn on or off, arming, disarming and erasing a USB drive"),
                       ("arm", "arm a system (controls must be on)"),
                       ("disarm", "disarm a system (controls must be on)"),
                       ("erase-usb", "delete every clip on a system's USB drive (controls must be on)"),
                       ("mcp", "serve your agent over MCP (stdio); read-only")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--json", action="store_true", help="machine-readable output")
        if name == "mcp":
            cmd.add_argument("--demo", action="store_true", help="serve invented cameras; no account")
            cmd.add_argument("--print-config", action="store_true",
                             help="print a config block for MCP clients and exit")
        if name in ("pictures", "controls", "videos"):
            cmd.add_argument("switch", nargs="?", choices=("on", "off"))
        if name in ("arm", "disarm", "erase-usb"):
            cmd.add_argument("system", help="a system's key, e.g. maple-house")
            cmd.add_argument("--confirm", metavar="SYSTEM",
                             help="the same key again; without it you are asked at the terminal"
                                  " (erase-usb always asks)")
        if name == "clips":
            cmd.add_argument("--since", type=int, default=60, metavar="MINUTES",
                             help="how far back to look (default 60, at most 10080)")
            cmd.add_argument("--person", action="store_true",
                             help="only clips Blink marked as showing a person")
        if name == "keep":
            cmd.add_argument("--since", type=int, default=1440, metavar="MINUTES",
                             help="how far back to look (default 1440, at most 10080)")
            cmd.add_argument("--person", action="store_true",
                             help="only clips Blink marked as showing a person")
            cmd.add_argument("--limit", type=int, default=25, metavar="N",
                             help="at most this many videos in one run (default and most: 25)")
        if name in ("clip-picture", "clip-video"):
            cmd.add_argument("clip", type=int, help="a clip's id, from `porchlight clips --json`")
            cmd.add_argument("--since", type=int, default=1440, metavar="MINUTES",
                             help="how far back to look for the clip (default 1440)")
        if name == "snapshot":
            cmd.add_argument("camera", help="as listed by `porchlight cameras`, e.g. house/front-door")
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

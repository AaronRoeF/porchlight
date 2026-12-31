# porchlight guide

porchlight is unofficial: not affiliated with or endorsed by Blink or
Amazon. It talks to Blink's servers through the community
[blinkpy](https://github.com/fronzbot/blinkpy) library, and Blink can
change or block that at any time.

This guide covers version 0.0.4. Every name and number in the examples is
invented: it is the output of `porchlight demo`.

## Install

You need Python 3.10 or later and [uv](https://docs.astral.sh/uv/).

    uv tool install git+https://github.com/AaronRoeF/porchlight

To try it without installing or signing in:

    uvx --from git+https://github.com/AaronRoeF/porchlight porchlight demo

## Commands

| Command | What it does | Calls to Blink |
|---|---|---|
| `porchlight demo` | Shows invented cameras served from your own machine | none |
| `porchlight login` | Signs in. You type the email, password and PIN yourself | sign-in only |
| `porchlight cameras` | Lists cameras: kind, motion detection, battery, temperature, last update | one plus one per online Sync Module, or none if asked in the last 60 seconds |
| `porchlight status` | Armed state, Sync Modules with their USB drive, and cameras for each system | same |
| `porchlight pictures` | Says whether saving pictures is on. `on` and `off` change it | none |
| `porchlight snapshot <camera>` | Saves the latest picture Blink holds for a camera | one, or none if that picture is already saved |
| `porchlight clips` | Lists recent clips: when, which camera, how long, what Blink saw | one |
| `porchlight clip-picture <id>` | Saves the still picture Blink keeps for one clip | two |
| `porchlight videos` | Says whether saving clips' videos is on. `on` and `off` change it | none |
| `porchlight clip-video <id>` | Saves one clip's video on this machine | two |
| `porchlight keep` | Saves every recent clip that is not on this machine yet, at most 25 in one run | one plus one for each video asked for |
| `porchlight controls` | Says whether arming, disarming and erasing a USB drive is on. `on` and `off` change it | none |
| `porchlight arm <system>` / `disarm <system>` | Arms or disarms one system | one or two |
| `porchlight erase-usb <system>` | Deletes every clip on that system's USB drive | two or three |
| `porchlight logout` | Removes the sign-in, cached status and saved pictures | none |
| `porchlight mcp` | Serves your agent over MCP (stdio) | as the tools are called |

`cameras`, `status`, `pictures`, `snapshot`, `clips`, `clip-picture`, `videos`,
`clip-video`, `keep` and `demo` take `--json`.
`cameras` and `status` take `--fresh` to skip the 60-second cache.

### Sign in

    porchlight login

Run it in a terminal. It refuses to run from a script, a pipe or an agent,
because the password must be typed by a person. The password goes to
Blink's sign-in page once and is not saved. What is saved is a sign-in
record: a token, your account email, and the account and device IDs Blink
issued. It goes in your operating system's secret store (the macOS
Keychain, or the Secret Service on a Linux desktop).

### List cameras

    $ porchlight cameras
    CAMERA                  KIND    MOTION  BATTERY  TEMP  LAST UPDATE
    maple-house/front-door  camera  on      ok       61 F  2026-01-10T18:00:00+00:00
    maple-house/back-yard   camera  on      low      58 F  2026-01-10T17:40:00+00:00
    cedar-cabin/woodshed    camera  off     ok       39 F  2026-01-10T16:10:00+00:00
    cedar-cabin/kitchen     mini    on      -        -     2026-01-10T18:00:00+00:00
    (4 cameras, read just now from blink)

The first column is the name you pass to `snapshot`. It is the system's
name, a slash, and the camera's name, in lower case with dashes.

### Status

    $ porchlight status
    Maple House: armed
      Sync Module: online, local storage unavailable; USB drive unavailable, 0% used
      Front Door: motion on, battery ok
      Back Yard: motion on, battery low
    Cedar Cabin: disarmed
      Sync Module: online, local storage active; USB drive active, 37% used
      Woodshed: motion off, battery ok
      Kitchen: motion on
    (read just now from cache; 115 calls left this hour)

These are the values Blink reports. porchlight does not interpret them.
A full USB drive shows as `FULL`. A Sync Module that is offline has no USB
report, and the line says so.

### Pictures

Saving pictures is off until you turn it on:

    porchlight pictures on
    porchlight snapshot maple-house/front-door

`pictures on` and `pictures off` only work when a person runs them in a
terminal. An agent that tries gets a refusal that says so.

`snapshot` saves the picture Blink already has for the camera and prints
the file's path and when the picture was taken. It does not ask the camera
to take a new one, so the picture can be hours or days old; the output
always gives its age. Asking for the same picture twice costs no call.

Pictures are saved under porchlight's folder in `pictures/<system>/`, in
files only you can read. `porchlight logout` deletes them.

### Clips

    porchlight clips
    porchlight clips --since 720 --person

    WHEN          CAMERA                  LENGTH  BLINK SAW
    Sat 17:58:00  maple-house/front-door  20s     person
    Sat 17:31:00  maple-house/back-yard   8s      -
    Sat 17:05:00  maple-house/front-door  12s     person
    (3 clips in the last 60 minutes; 117 calls left this hour)

Lists the clips Blink made in the last 60 minutes, newest first. `--since`
takes minutes, up to 10080 (a week). `--person` keeps only the clips Blink
marked as showing a person; that mark is Blink's, and not every camera
makes one. At most the 200 newest clips are listed. Times are in your
machine's time zone.

It reads the list and nothing else: no clip is fetched, saved or deleted,
and the answer holds no address of a clip. The MCP server has no clip
tool, so the list does not go to an AI model unless your agent runs the
command itself.

### A clip's picture

    porchlight clips --json          # each clip has an id
    porchlight clip-picture 3001

Saves the one still picture Blink keeps for that clip under
`pictures/_clips/` in porchlight's folder, in a file only you can read, and
prints where it put it. It needs pictures on (`porchlight pictures on`),
and `logout` deletes it with the rest. `--since` says how far back to look
for the clip, in minutes (default 1440, a day).

The picture is one frame, usually from the first moment of motion, so the
person or thing that set the camera off may be only partly in view. The
`clip-picture` never fetches the clip's video: it holds no request for it. The
address Blink gives for the picture is checked before use: it must be on
Blink's own server, for your account, in the one shape porchlight knows.

### Keeping your clips

    porchlight videos on             # once, yourself, at a terminal
    porchlight keep                  # every clip from the last day you do not have yet
    porchlight keep --since 10080    # the last week
    porchlight keep --person         # only clips Blink marked as showing a person
    porchlight clip-video 3001       # just one

`keep` saves each clip's video once, under `videos/<day>/` in porchlight's
folder as `<time>_<camera>_<id>.mp4`, in a file only you can read. Day and
time are UTC, as Blink gives them. Run `keep` again and it fetches only
what is new; it stops at 25 videos in one run and says how many are left.
A clip whose video cannot be fetched is counted and skipped, and the rest
are still saved. Blink answers with one page of its list, at most 200 of
the newest clips; when there are older ones in the time you asked for,
`keep` says so. Run it more often, or with a shorter `--since`.
`clip-video` gives back the file already here if `keep` has saved that
clip.

Videos are off until you run `porchlight videos on`; pictures on does not
turn them on. Like the other switches it is a file, not a lock: any program
running as you can turn it on or run `keep`. The saved clips are yours: `logout` leaves the `videos`
folder in place and says so, and nothing deletes or thins it. Watch the
disk yourself. The MCP server has no video tool, so a clip is not sent to
an AI model unless your agent opens the file itself.

### Arm and disarm

Off until you turn it on. The same switch also allows `erase-usb`:

    porchlight controls on
    porchlight disarm maple-house
    porchlight arm maple-house --confirm maple-house

`controls on` and `controls off` refuse to run outside a terminal. Every `arm` and `disarm` needs the system named twice: either
you type it again when asked, or you pass `--confirm` with the same name.
The name is the part before the slash in `porchlight cameras`. Blink
applies the change a moment later; `porchlight status --fresh` shows it.

### Erase a USB drive's clips

    porchlight erase-usb maple-house

This asks the Sync Module to delete every clip on its USB drive. It cannot
be undone. It needs controls on, and it always asks you to type the
system's name at a terminal: `--confirm` is not accepted for it. It only
asks a Sync Module that reports a USB drive. It
works when the drive is full and the clip list reads empty. It does not
format the drive: porchlight has no request for that. The Sync Module does
the work in its own time, so check `porchlight status --fresh` afterwards.

The switch is a file in porchlight's folder, not a lock. If your agent can
run commands on your machine, turning controls on lets it arm and disarm
too, and a program running as you could turn the switch on itself. Turn
controls off when you are done. The MCP server itself has no tool for any
of this.

## Use it from an AI agent

    porchlight mcp --print-config

prints a block for your MCP client's configuration. `porchlight mcp --demo`
serves the same tools on invented cameras, so you can wire up an agent
before you sign in.

| Tool | Returns |
|---|---|
| `blink_list_cameras` | The camera list, with how old the answer is |
| `blink_get_status` | Armed state, Sync Modules and cameras, with how old the answer is |

Both are read-only. The MCP server does not serve pictures in this version.
What the tools return does go to whatever AI model your agent uses:
system, Sync Module and camera names, Blink's numeric ID for each, armed
state, battery, temperature, WiFi strength, motion detection on or off,
when each last checked in, and the USB drive report. Your account ID,
email and picture addresses are not returned.

## Where things are kept

| What | Where |
|---|---|
| Sign-in record | the operating system's secret store |
| Cached status, call counter, saved pictures | macOS: `~/Library/Application Support/porchlight`; Linux: `~/.local/share/porchlight` |

Set `PORCHLIGHT_HOME` to use another folder. The folder and its files are
readable only by you.

On a machine with no secret store, such as a server, `login` stops with
`no_secret_store`. Setting `PORCHLIGHT_SECRETS=file` keeps the sign-in
record in a file in that folder instead, readable only by you. porchlight
never does this unless you set it.

`logout` removes the sign-in record, the cached status and the saved
pictures, and turns `pictures` and `controls` back off.

## Errors

Every error names what went wrong and what fixes it. With `--json`, and
from the MCP tools, the same facts come back as `error`, `message` and
`fix`.

| Code | Meaning | Fix |
|---|---|---|
| `not_signed_in` | No usable sign-in on this machine | Run `porchlight login` yourself |
| `sign_in_failed` | Blink did not accept the sign-in | Check the email, password and PIN, then run `porchlight login` again |
| `no_secret_store` | This machine has no secret store | Set `PORCHLIGHT_SECRETS=file`, or use a desktop session |
| `needs_a_person` | The step must be typed at a terminal | Run it yourself in a terminal |
| `pictures_off` | Saving pictures is off | Run `porchlight pictures on` yourself |
| `videos_off` | Saving clips' videos is off | Run `porchlight videos on` yourself |
| `cannot_save` | porchlight could not write into its `videos` folder | Look at the folder named in the message; remove a link or stray file |
| `controls_off` | Arming and disarming is off | Run `porchlight controls on` yourself |
| `needs_confirmation` | The system was not named a second time | Add `--confirm <system>` |
| `unknown_system` | No system by that name | Run `porchlight status --json` |
| `no_usb_drive` | No Sync Module on that system reports a USB drive | Run `porchlight status --fresh` |
| `sync_module_offline` | The Sync Module cannot be reached | Check its power and WiFi |
| `no_picture` | Blink holds no picture for that camera or clip | For a camera, take one in the Blink app; a clip may simply have none |
| `unknown_clip` | No clip with that id in the time asked for | Run `porchlight clips --json`; add `--since` |
| `unknown_camera` | No camera by that name | Run `porchlight cameras` |
| `rate_limited` | The hourly call limit is spent | Wait for the time given |
| `blink_unreachable` | Blink's servers did not answer | Try again later |
| `blink_changed` | Blink answered in a shape porchlight does not know | Upgrade; open an issue if it persists |
| `wire_refused` | A request that is not on the list was stopped | It was not sent; report it as a bug. The message has the numbers in the address replaced by `N` |
| `internal` | From the MCP tools only: something unexpected failed inside porchlight | Report it as a bug |

## Limits it keeps

- **Five requests.** Signed in, porchlight can send exactly five kinds of
  request: refresh the token, look up the account's region, read the home
  screen, read a Sync Module's USB drive report, and fetch a camera's
  stored picture. The list is in
  [`src/porchlight/wire.py`](../src/porchlight/wire.py). Anything else is
  refused before a connection opens, so it cannot delete or change a
  setting. `clips`, `clip-picture`, `clip-video` and `keep`, `arm`, `disarm` and `erase-usb` each hold a
  request of their own.
- **No background work.** Nothing runs unless you or your agent run it.
- **A call limit.** At least two seconds between calls and at most 120 an
  hour, across every porchlight process on the machine.

What it does not protect is in the
[README](../README.md#what-it-does-not-protect). To report a security
problem, see [SECURITY.md](../SECURITY.md).

## Not built yet

Asking a camera to take a new picture, copying clips to your machine, a health
check command, and pictures over MCP.

`arm`, `disarm` and `erase-usb` are new in this version and have only been
tested against the mock, not yet against a real account.

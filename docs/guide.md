# porchlight guide

porchlight is unofficial: not affiliated with or endorsed by Blink or
Amazon. It talks to Blink's servers through the community
[blinkpy](https://github.com/fronzbot/blinkpy) library, and Blink can
change or block that at any time.

This guide covers version 0.0.3. Every name and number in the examples is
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
| `porchlight logout` | Removes the sign-in, cached status and saved pictures | none |
| `porchlight mcp` | Serves your agent over MCP (stdio) | as the tools are called |

`cameras`, `status`, `pictures`, `snapshot` and `demo` take `--json`.
`cameras` and `status` take `--fresh` to skip the 60-second cache.

### Sign in

    porchlight login

Run it in a terminal. It refuses to run from a script, a pipe or an agent,
because the password must be typed by a person. The password goes to
Blink's sign-in page once and is not saved. What is saved is a token, in
your operating system's secret store (the macOS Keychain, or the Secret
Service on a Linux desktop).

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
Camera names, armed state and battery levels do go to whatever AI model
your agent uses.

## Where things are kept

| What | Where |
|---|---|
| Sign-in token | the operating system's secret store |
| Cached status, call counter, saved pictures | macOS: `~/Library/Application Support/porchlight`; Linux: `~/.local/share/porchlight` |

Set `PORCHLIGHT_HOME` to use another folder. The folder and its files are
readable only by you.

## Errors

Every error names what went wrong and what fixes it. With `--json`, and
from the MCP tools, the same facts come back as `error`, `message` and
`fix`.

| Code | Meaning | Fix |
|---|---|---|
| `not_signed_in` | No usable sign-in on this machine | Run `porchlight login` yourself |
| `needs_a_person` | The step must be typed at a terminal | Run it yourself in a terminal |
| `pictures_off` | Saving pictures is off | Run `porchlight pictures on` yourself |
| `no_picture` | Blink holds no picture for that camera | Take one in the Blink app |
| `unknown_camera` | No camera by that name | Run `porchlight cameras` |
| `rate_limited` | The hourly call limit is spent | Wait for the time given |
| `blink_unreachable` | Blink's servers did not answer | Try again later |
| `blink_changed` | Blink answered in a shape porchlight does not know | Upgrade; open an issue if it persists |
| `wire_refused` | A request that is not on the list was stopped | It was not sent; report it as a bug |

## Limits it keeps

- **Five requests.** Signed in, porchlight can send exactly five kinds of
  request: refresh the token, look up the account's region, read the home
  screen, read a Sync Module's USB drive report, and fetch a camera's
  stored picture. The list is in
  [`src/porchlight/wire.py`](../src/porchlight/wire.py). Anything else is
  refused before a connection opens, so it cannot arm, disarm, delete or
  change a setting.
- **No background work.** Nothing runs unless you or your agent run it.
- **A call limit.** At least two seconds between calls and at most 120 an
  hour, across every porchlight process on the machine.

What it does not protect is in the
[README](../README.md#what-it-does-not-protect). To report a security
problem, see [SECURITY.md](../SECURITY.md).

## Not built yet

Asking a camera to take a new picture, listing and copying clips, a health
check command, and pictures over MCP.

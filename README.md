# porchlight

See your own Blink cameras, from the command line and from your AI agent.
Read-only unless you turn controls on yourself.

    $ porchlight cameras
    CAMERA                  KIND    MOTION  BATTERY  TEMP  LAST UPDATE
    maple-house/front-door  camera  on      ok       61 F  2026-01-10T18:00:00+00:00
    maple-house/back-yard   camera  on      low      58 F  2026-01-10T17:40:00+00:00
    (2 cameras, read just now from blink)

**Unofficial.** porchlight is not affiliated with, endorsed by or supported
by Blink or Amazon. Blink publishes no public API. porchlight uses the
private one the Blink app uses, through the open-source
[blinkpy](https://github.com/fronzbot/blinkpy) library. Blink can change or
block it at any time, and using it may be against Blink's terms: read them
and decide for yourself.

**Early.** Version 0.0.4 lists cameras, shows status (including how full a Sync
Module's USB drive is) and saves the latest
picture Blink holds for a camera. It can arm and disarm a system, and delete the
clips on a Sync Module's USB drive, once you turn that on (new in this
version, and tested only against the mock so far).
Clips are not built yet, and neither is
asking a camera to take a new picture. Every test runs against a mock of
Blink's servers; the author also uses it against one real account.

The full guide, with every command, error and limit, is in
[docs/guide.md](docs/guide.md).

## Try it with no account

    uvx --from git+https://github.com/AaronRoeF/porchlight porchlight demo

This serves invented cameras from your own machine. Nothing is sent to
Blink.

## Use it with your account

    uv tool install git+https://github.com/AaronRoeF/porchlight
    porchlight login       # you type your email, password and PIN
    porchlight cameras
    porchlight status
    porchlight pictures on                  # off until you turn it on
    porchlight snapshot house/front-door    # a name from `porchlight cameras`
    porchlight clips --person               # recent clips Blink marked as showing a person
    porchlight logout

To arm or disarm a system:

    porchlight controls on                              # off until you turn it on
    porchlight disarm maple-house                       # asks you to type the name again
    porchlight arm maple-house --confirm maple-house    # or name it twice up front

`snapshot` saves the picture Blink already has for that camera and prints
where it put it and when it was taken. It does not wake the camera, so the
picture can be hours or days old. Pictures are saved in porchlight's own
folder, readable only by you, and `logout` deletes them. Your agent cannot
turn pictures on, and the MCP server does not serve pictures yet.

`clips` lists what Blink recorded lately: when, which camera, how long, and
what Blink says it saw (for example `person`). It reads the list only. It
does not fetch, save or delete a clip, and the MCP server has no clip tool.

`clip-picture <id>` saves the one still picture Blink keeps for a clip, next
to your other saved pictures. It needs pictures on, like `snapshot`. That
command never fetches the clip's video.

`keep` saves the videos of your recent clips on your own machine, each one
once, so they stay yours for as long as you want them: `porchlight keep`
after `porchlight videos on`. `clip-video <id>` saves just one. Videos are
off until you turn them on, separately from pictures. The switch is a file,
not a lock: once it is on, any program running as you can run `keep` and
read what it saved.

## Give it to your agent

    porchlight mcp --print-config     # a block for your MCP client's config
    porchlight mcp --demo             # the same server, on invented cameras

Two tools, both read-only: `blink_list_cameras` and `blink_get_status`.
Every answer says how old it is.

## What it will not do

- **Arm or disarm unless you say so, twice.** Controls are off until you
  run `porchlight controls on` in a terminal. After that, `porchlight arm`
  and `porchlight disarm` still need the system named a second time. The
  MCP server has no arm or disarm tool.
- **Erase a USB drive's clips unless you say so, twice.** `porchlight
  erase-usb` needs controls on, and the system's name typed at a terminal
  every time. It never formats the drive.
- **Delete anything else or change a setting.** Every request is checked
  against a short list in [`src/porchlight/wire.py`](src/porchlight/wire.py)
  before a connection opens. Signed in, the list has five entries: refresh
  the token, look up the account's region, read the home screen, read a
  Sync Module's USB drive report, fetch a camera's stored picture. `clips`
  adds one that reads the clip list, `clip-picture` adds one that fetches a
  clip's still picture, `clip-video` and `keep` add one that fetches a
  clip's video, `arm`
  and `disarm` add the two arm and disarm requests, `erase-usb` adds one
  delete request, and nothing else holds them. `login`
  uses a second list of its own, the sign-in pages, which cannot read
  cameras. A test calls
  every request blinkpy can build and fails if one is not classified.
- **Keep your password.** `login` reads it from the keyboard, sends it to
  Blink's sign-in page once, and keeps it nowhere. It takes no password
  argument and refuses to read one from a pipe, and no MCP tool can start
  it. (A program that drives a terminal for you could still type it.) A
  test searches the saved record, every file, the output and the logs for
  the password.
- **Poll.** There is no background process. Calls are spaced at least two
  seconds apart and capped at 120 an hour across every porchlight process
  on the machine.

## What it does not protect

- The saved sign-in is a token for your whole Blink account. It lives in
  your operating system's secret store (the macOS Keychain, or the Secret
  Service on a Linux desktop). Any program running as you that can read
  that store can use the token for anything Blink's servers allow,
  including what porchlight refuses to do.
- The controls and pictures switches are files in porchlight's folder,
  not a lock. Once controls are on, any program that can run commands as
  you, including an agent with a shell, can arm and disarm. A program
  running as you could also turn the switch on itself. Turn controls off
  when you are done: `porchlight controls off`.
- What the tools return is sent to whatever AI model your agent uses:
  system, Sync Module and camera names, Blink's numeric ID for each,
  armed state, battery, temperature, WiFi strength, motion detection on
  or off, when each last checked in, and the USB drive report. Your
  account ID, email and picture addresses are not returned.
- Saved pictures are ordinary files. Any program running as you can read
  them.
- `logout` removes the sign-in from your machine. It does not yet end the
  session on Blink's side; remove the device in the Blink app to do that.

## Develop

    uv venv && uv pip install -e '.[dev]'
    .venv/bin/pytest

The tests run the real blinkpy against a mock on loopback and fail on any
connection that leaves the machine.

MIT licence.

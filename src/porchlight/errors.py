"""Typed errors. Each one names what went wrong and the command that fixes it."""

from __future__ import annotations


class PorchlightError(Exception):
    code = "error"
    fix = ""

    def __init__(self, message: str = "", *, fix: str | None = None, **extra):
        super().__init__(message or self.__doc__ or self.code)
        self.message = message or (self.__doc__ or self.code)
        if fix is not None:
            self.fix = fix
        self.extra = extra

    def as_dict(self) -> dict:
        return {"error": self.code, "message": self.message, "fix": self.fix, **self.extra}


class NotSignedIn(PorchlightError):
    """No usable Blink sign-in on this machine."""

    code = "not_signed_in"
    fix = "Run `porchlight login` yourself in a terminal."


class RateLimited(PorchlightError):
    """The hourly call budget is spent."""

    code = "rate_limited"
    fix = "Wait for the time given, then try again."


class UnknownCamera(PorchlightError):
    """No camera by that name."""

    code = "unknown_camera"
    fix = "Run `porchlight cameras` to list the names."


class PicturesOff(PorchlightError):
    """Pictures are off on this machine. The owner can turn them on by running `porchlight pictures on` in a terminal. I cannot change this."""

    code = "pictures_off"
    fix = "The owner runs `porchlight pictures on` in a terminal."


class VideosOff(PorchlightError):
    """Videos are off on this machine. The owner can turn them on by running `porchlight videos on` in a terminal. I cannot change this."""

    code = "videos_off"
    fix = "The owner runs `porchlight videos on` in a terminal."


class CannotSave(PorchlightError):
    """porchlight could not save into its own folder."""

    code = "cannot_save"
    fix = "Look at the folder named in the message; remove a link or a stray file there."


class ControlsOff(PorchlightError):
    """Controls are off on this machine, so porchlight cannot arm, disarm or erase a USB drive. The owner can turn them on by running `porchlight controls on` in a terminal. I cannot change this."""

    code = "controls_off"
    fix = "The owner runs `porchlight controls on` in a terminal."


class NeedsConfirmation(PorchlightError):
    """This command needs the system named a second time."""

    code = "needs_confirmation"
    fix = "Repeat the system's name with --confirm, exactly as `porchlight status --json` gives its key."


class UnknownSystem(PorchlightError):
    """No system by that name."""

    code = "unknown_system"
    fix = "Run `porchlight status --json` to see each system's key."


class SyncModuleOffline(PorchlightError):
    """That system's Sync Module is offline, so it cannot be told to do anything."""

    code = "sync_module_offline"
    fix = "Check its power and WiFi, then run `porchlight status --fresh`."


class NoUsbDrive(PorchlightError):
    """No Sync Module on that system reports a USB drive, so nothing was erased."""

    code = "no_usb_drive"
    fix = "Run `porchlight status --fresh` and check the USB drive line for that system."


class UnknownClip(PorchlightError):
    """No clip with that number in the time asked for."""

    code = "unknown_clip"
    fix = "Run `porchlight clips --json` and use an `id` from it; add --since to look further back."


class NoPicture(PorchlightError):
    """Blink holds no picture for this camera yet."""

    code = "no_picture"
    fix = "Take one in the Blink app, then try again."


class BlinkUnreachable(PorchlightError):
    """Blink's servers did not answer."""

    code = "blink_unreachable"
    fix = "Check the network and try again later."


class BlinkChanged(PorchlightError):
    """Blink answered in a shape porchlight does not recognise."""

    code = "blink_changed"
    fix = "Upgrade porchlight; if it persists, open an issue and include this message."


class WireRefused(PorchlightError):
    """A request that is not on the wire list was stopped before it was sent."""

    code = "wire_refused"
    fix = "This is a porchlight bug or an unsupported action; it was not sent."

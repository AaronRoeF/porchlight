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

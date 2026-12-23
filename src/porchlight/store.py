"""Where the sign-in record is kept: the operating system's secret store.

macOS Keychain, or the Secret Service on a Linux desktop, through the
`keyring` library. A machine with no secret store must opt in to a private
file by setting PORCHLIGHT_SECRETS=file; porchlight never falls back to a
file on its own.

The record holds tokens. It never holds a password.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .errors import PorchlightError
from .paths import ensure, write_private

SERVICE = "porchlight"
ACCOUNT = "blink-sign-in"


class NoSecretStore(PorchlightError):
    """This machine has no secret store porchlight can use."""

    code = "no_secret_store"
    fix = ("On a server with no keychain, set PORCHLIGHT_SECRETS=file to keep the "
           "sign-in in a file only your user can read.")


class MemoryStore:
    name = "memory (not saved)"

    def __init__(self, record: dict | None = None):
        self._record = record

    def load(self) -> dict | None:
        return self._record

    def save(self, record: dict) -> None:
        self._record = dict(record)

    def delete(self) -> bool:
        had, self._record = self._record is not None, None
        return had


class FileStore:
    def __init__(self, folder: Path):
        self._path = ensure(Path(folder)) / "sign-in.json"
        self.name = f"the file {self._path}"

    def load(self) -> dict | None:
        try:
            return json.loads(self._path.read_text())
        except (OSError, ValueError):
            return None

    def save(self, record: dict) -> None:
        write_private(self._path, json.dumps(record))

    def delete(self) -> bool:
        try:
            self._path.unlink()
            return True
        except FileNotFoundError:
            return False


# Backends known to keep secrets encrypted by the operating system. Anything
# else (plaintext files, third-party stores, an unknown wrapper) is refused.
_ENCRYPTED = ("keyring.backends.macOS", "keyring.backends.SecretService",
              "keyring.backends.libsecret", "keyring.backends.kwallet",
              "keyring.backends.Windows")


def _encrypted(backend) -> bool:
    module = type(backend).__module__
    if module == "keyring.backends.chainer":
        inner = list(getattr(backend, "backends", []) or [])
        return bool(inner) and all(_encrypted(one) for one in inner)
    return module.startswith(_ENCRYPTED)


class KeyringStore:
    def __init__(self, *, trust_backend: bool = False):
        try:
            import keyring
            from keyring.backends import fail
        except ImportError as error:  # pragma: no cover
            raise NoSecretStore() from error
        backend = keyring.get_keyring()
        kind = f"{type(backend).__module__}.{type(backend).__name__}".lower()
        if isinstance(backend, fail.Keyring) or not (trust_backend or _encrypted(backend)):
            raise NoSecretStore()
        self._keyring = keyring
        self.name = "the macOS Keychain" if "macos" in kind else "the system secret store"

    def load(self) -> dict | None:
        try:
            text = self._keyring.get_password(SERVICE, ACCOUNT)
            return json.loads(text) if text else None
        except ValueError:
            return None

    def save(self, record: dict) -> None:
        self._keyring.set_password(SERVICE, ACCOUNT, json.dumps(record))

    def delete(self) -> bool:
        if self._keyring.get_password(SERVICE, ACCOUNT) is None:
            return False
        self._keyring.delete_password(SERVICE, ACCOUNT)
        return True


def default_store(home: Path):
    choice = os.environ.get("PORCHLIGHT_SECRETS", "").strip().lower()
    if choice == "file":
        return FileStore(home)
    if choice not in ("", "keyring"):
        raise NoSecretStore(f"PORCHLIGHT_SECRETS={choice!r} is not a choice: use `file` or leave it unset.")
    return KeyringStore()

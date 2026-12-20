"""No test may reach the network. Any connection off this machine fails the test."""

import socket

import pytest

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _local(address) -> bool:
    return isinstance(address, (str, bytes)) or (
        isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1", "localhost"))


def _guard(real):
    def connect(self, address):
        if not _local(address):
            raise AssertionError(f"test tried to reach the network: {address!r}")
        return real(self, address)
    return connect


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    monkeypatch.setattr(socket.socket, "connect", _guard(_real_connect))
    monkeypatch.setattr(socket.socket, "connect_ex", _guard(_real_connect_ex))
    monkeypatch.setenv("PORCHLIGHT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PORCHLIGHT_SECRETS", "file")  # never the real keychain

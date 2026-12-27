import socket

import pytest


@pytest.fixture(autouse=True)
def reject_external_connections(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("Offline test attempted a socket connection")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)

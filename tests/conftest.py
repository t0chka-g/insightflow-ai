import socket

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--live-llm",
        action="store_true",
        help="Разрешить проверки провайдера LLM на встроенных синтетических данных",
    )


def pytest_configure(config):
    config.addinivalue_line("markers", "live_llm: явная проверка внешнего провайдера LLM")


@pytest.fixture(autouse=True)
def reject_external_connections(monkeypatch, request):
    if request.node.get_closest_marker("live_llm"):
        if not request.config.getoption("--live-llm"):
            pytest.skip("Внешние проверки запускаются с --live-llm")
        return

    def denied(*args, **kwargs):
        raise AssertionError("Offline test attempted a socket connection")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)

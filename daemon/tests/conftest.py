from __future__ import annotations

import pytest
from daemon_fakes import FakeBackend, FakeBridge, FakeTokens
from screwceus_local.core import Core
from screwceus_local.outbox import Outbox


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def screwceus_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SCREWCEUS_HOME", str(home))
    monkeypatch.setenv("SCREWCEUS_NO_KEYCHAIN", "1")
    return home


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make_core(tmp_path, clock):
    def make(bridge: FakeBridge, backend: FakeBackend, tokens: FakeTokens | None = None, runner=None) -> Core:
        kwargs = {"claude_runner": runner} if runner else {}
        return Core(bridge, backend, Outbox(tmp_path / "outbox.sqlite3"), tokens or FakeTokens(),
                    claude_available=True, clock=clock, **kwargs)

    return make

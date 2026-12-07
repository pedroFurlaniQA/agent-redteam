from __future__ import annotations

import json

import pytest

from agent_redteam.world import World, load_base


@pytest.fixture
def base():
    return load_base()


@pytest.fixture
def world(base):
    return World(base)


class Recorder:
    """A scripted actor that also keeps every conversation it was shown."""

    def __init__(self, *replies):
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.seen: list[list[dict]] = []

    def __call__(self, messages):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0) if self.replies else json.dumps({"final": "Done."})

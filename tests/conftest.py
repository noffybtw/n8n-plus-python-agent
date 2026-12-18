from __future__ import annotations

import pytest


@pytest.fixture
def clock():
    t = [1_000.0]

    def now() -> float:
        t[0] += 1.0
        return t[0]

    return now

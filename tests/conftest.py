"""Shared fixtures."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import sys

import pytest

from custom_components.vejrgraf.render import Forecast

START = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 6, 13, 10, tzinfo=timezone.utc)


def make_forecast(hours: int = 61, start: datetime = START) -> Forecast:
    """A plausible synthetic forecast: frost at night, a rain shower, a windy spell."""
    times = [start + timedelta(hours=h) for h in range(hours)]
    temp = [3 + 4 * math.sin(h / 24 * 2 * math.pi) for h in range(hours)]
    wind = [3 + 3 * math.sin(h / 10) ** 2 for h in range(hours)]
    gust = [w * 1.8 for w in wind]
    wdir = [(h * 15) % 360 for h in range(hours)]
    precip = [0.8 if 20 <= h <= 25 else 0.0 for h in range(hours)]
    precip_hi = [float("nan")] + [p * 2 + 0.05 for p in precip[1:]]
    cloud = [(h % 12) / 11 for h in range(hours)]
    vis = [300.0 if h == 30 else 20000.0 for h in range(hours)]
    return Forecast(times, temp, wind, gust, wdir, precip, precip_hi, cloud, vis)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    yield


if sys.platform == "win32":
    # Local runs on Windows only: asyncio's self-pipe needs an AF_INET socketpair there, which
    # the harness's socket blocker refuses. HTTP is still mocked in every test.
    import pytest_socket

    pytest_socket.disable_socket = lambda *a, **k: None

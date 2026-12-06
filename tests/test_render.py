"""Renderer tests (no Home Assistant needed)."""
from __future__ import annotations

import io
from datetime import timedelta

from PIL import Image
import pytest

from custom_components.vejrgraf import render

from .conftest import NOW, make_forecast


@pytest.mark.parametrize(("w", "h", "scale"), [(767, 432, 2), (767, 432, 1), (500, 400, 2), (1200, 500, 1.5)])
def test_render_size(w: int, h: int, scale: float) -> None:
    png = render.render(make_forecast(), 56.15, 10.21, width=w, height=h, scale=scale, now=NOW)
    img = Image.open(io.BytesIO(png))
    assert img.format == "PNG"
    assert img.size == (round(w * scale), round(h * scale))


def test_timeline_moves_with_the_hour() -> None:
    f = make_forecast()
    a = render.render(f, 56.15, 10.21, now=NOW)
    b = render.render(f, 56.15, 10.21, now=NOW + timedelta(hours=2))
    assert a != b


def test_too_low_and_too_short() -> None:
    with pytest.raises(ValueError):
        render.render(make_forecast(), 56.15, 10.21, height=299, now=NOW)
    with pytest.raises(RuntimeError):
        render.render(make_forecast(hours=4), 56.15, 10.21, now=NOW)


def test_label_rules() -> None:
    assert render.fit_scale(-2, 10, 158) == (-2, 10, 2)
    assert render.fit_scale(-2, 10, 70) == (-4, 12, 4)
    assert render.fit_scale(-2, 10, 60) == (-10, 10, 10)
    assert render.nice_range(-1.5, 7.8, 2, 8) == (-2, 8)
    assert render.day_label(NOW, NOW) == "I dag 6. december"
    assert render.day_label(NOW + timedelta(days=1), NOW) == "Mandag 7. december"


def test_classify() -> None:
    f = make_forecast()
    assert render.classify(f, 23) == "rain"
    assert render.classify(f, 19) == "snow"  # below 0.5 °C
    assert render.classify(f, 30) == "fog"
    assert render.classify(f, 0) == "clear"
    assert render.classify(f, 11) == "cloudy"

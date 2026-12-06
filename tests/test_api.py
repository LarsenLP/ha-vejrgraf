"""DMI/geocoder parsing with mocked HTTP."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.vejrgraf import api

from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

T = ["2026-12-06T12:00:00Z", "2026-12-06T13:00:00Z", "2026-12-06T14:00:00Z",
     "2026-12-06T15:00:00Z", "2026-12-06T16:00:00Z", "2026-12-06T17:00:00Z"]


def _cov(times, ranges):
    return {"domain": {"axes": {"t": {"values": times}}},
            "ranges": {k: {"values": v} for k, v in ranges.items()}}


SF = _cov(T, {"temperature-2m": [273.15, 274.15, None, 276.15, 277.15, 278.15],
              "wind-speed-10m": [1, 2, 3, 4, 5, 6], "gust-wind-speed-10m": [2, 3, 4, 5, 6, 7],
              "wind-dir-10m": [0, 90, 180, 270, 0, 90],
              "total-precipitation": [0, 0.5, 0.5, 1.5, None, 2.0],
              "fraction-of-cloud-cover": [0, 0.2, 0.4, 0.6, 0.8, 1], "visibility": [1e4] * 6})
EPS = _cov(T[1:], {"total-precipitation-1h-90percentile": [1, 2, 3, 4, 5]})


@pytest.fixture(autouse=True)
def no_gap():
    with patch.object(api, "REQUEST_GAP", 0):
        yield


async def test_fetch(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{api.DMI_API}/harmonie_dini_sf/position", json=SF)
    aioclient_mock.get(f"{api.DMI_API}/harmonie_dini_eps_percentiles/position", json=EPS)
    f = await api.fetch_forecast(async_get_clientsession(hass), 56.15, 10.21)
    assert len(f.times) == 6
    assert f.temp[0] == pytest.approx(0) and f.temp[2] != f.temp[2]  # None -> NaN
    assert f.precip == [0.0, 0.5, 0.0, 1.0, 0.0, 2.0]  # hourly from the accumulated total
    assert f.precip_hi[0] != f.precip_hi[0] and f.precip_hi[1:] == [1, 2, 3, 4, 5]
    assert aioclient_mock.call_count == 2


async def test_fetch_ensemble_optional(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{api.DMI_API}/harmonie_dini_sf/position", json=SF)
    aioclient_mock.get(f"{api.DMI_API}/harmonie_dini_eps_percentiles/position", status=500)
    f = await api.fetch_forecast(async_get_clientsession(hass), 56.15, 10.21)
    assert all(v != v for v in f.precip_hi)


async def test_fetch_429(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(f"{api.DMI_API}/harmonie_dini_sf/position", status=429)
    with pytest.raises(api.DmiRateLimited):
        await api.fetch_forecast(async_get_clientsession(hass), 56.15, 10.21)


async def test_search_denmark_only(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(api.GEOCODER, json={"results": [
        {"id": 1, "name": "Aarhus", "latitude": 1, "longitude": 2, "country_code": "US", "admin1": "X"},
        {"id": 2624652, "name": "Aarhus", "latitude": 56.15674, "longitude": 10.21076,
         "country_code": "DK", "admin1": "Region Midtjylland"}]})
    places = await api.search_places(async_get_clientsession(hass), "Aarhus")
    assert [p.geonames_id for p in places] == [2624652]  # the US match is dropped
    assert places[0].label == "Aarhus, Region Midtjylland, DK"
    assert aioclient_mock.mock_calls[0][1].query["countryCode"] == "DK"


async def test_search_none(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(api.GEOCODER, json={"generationtime_ms": 0.1})
    assert await api.search_places(async_get_clientsession(hass), "Xyzzy") == []

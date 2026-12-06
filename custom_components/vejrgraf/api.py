"""DMI Open Data (forecast EDR) and Open-Meteo geocoding clients."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiohttp

from .render import Forecast

_LOGGER = logging.getLogger(__name__)

DMI_API = "https://opendataapi.dmi.dk/v1/forecastedr/collections"
GEOCODER = "https://geocoding-api.open-meteo.com/v1/search"
USER_AGENT = "ha-dmi-forecast-image/0.1 (Home Assistant custom integration)"
REQUEST_GAP = 5.0  # seconds between DMI requests: DMI throttles back-to-back calls (fair use)
TIMEOUT = aiohttp.ClientTimeout(total=60)

SF_PARAMS = ["temperature-2m", "wind-speed-10m", "gust-wind-speed-10m", "wind-dir-10m",
             "total-precipitation", "fraction-of-cloud-cover", "visibility"]
EPS_PARAM = "total-precipitation-1h-90percentile"

# All config entries share one queue, so several places never hit DMI in a burst
_dmi_lock = asyncio.Lock()
_last_request = 0.0


class DmiError(Exception):
    """DMI request failed."""


class DmiRateLimited(DmiError):
    """DMI answered HTTP 429 (too many requests)."""


class GeocodeError(Exception):
    """The geocoding service could not be reached."""


@dataclass
class Place:
    """A geocoding match."""

    geonames_id: int
    name: str
    latitude: float
    longitude: float
    country_code: str
    admin1: str

    @property
    def label(self) -> str:
        """E.g. 'Galten, Region Midtjylland, DK'."""
        return ", ".join(p for p in (self.name, self.admin1, self.country_code) if p)


async def search_places(session: aiohttp.ClientSession, name: str) -> list[Place]:
    """Look up a place name in Denmark only (Open-Meteo `countryCode` filter)."""
    params = {"name": name, "count": 10, "language": "da", "format": "json", "countryCode": "DK"}
    try:
        async with session.get(GEOCODER, params=params, timeout=aiohttp.ClientTimeout(total=30),
                               headers={"User-Agent": USER_AGENT}) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise GeocodeError(str(err)) from err
    places = []
    for r in data.get("results") or []:
        if r.get("country_code") != "DK":  # belt and braces, should the filter be ignored
            continue
        try:
            places.append(Place(geonames_id=int(r["id"]), name=str(r["name"]),
                                latitude=float(r["latitude"]), longitude=float(r["longitude"]),
                                country_code=str(r.get("country_code") or ""),
                                admin1=str(r.get("admin1") or "")))
        except (KeyError, TypeError, ValueError):
            continue
    return places


async def _position(session: aiohttp.ClientSession, collection: str, lat: float, lon: float,
                    params: list[str]) -> dict[str, Any]:
    global _last_request  # noqa: PLW0603
    wait = _last_request + REQUEST_GAP - time.monotonic()
    if wait > 0:
        await asyncio.sleep(wait)
    query = {"coords": f"POINT({lon} {lat})", "crs": "crs84",
             "parameter-name": ",".join(params), "f": "CoverageJSON"}
    try:
        async with session.get(f"{DMI_API}/{collection}/position", params=query, timeout=TIMEOUT,
                               headers={"User-Agent": USER_AGENT}) as resp:
            if resp.status == 429:
                raise DmiRateLimited(f"DMI answered HTTP 429 for {collection}")
            resp.raise_for_status()
            return await resp.json(content_type=None)
    except DmiError:
        raise
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise DmiError(f"{collection}: {err}") from err
    finally:
        _last_request = time.monotonic()


def _series(cov: dict[str, Any]) -> tuple[list[datetime], dict[str, list[float]]]:
    times = [datetime.fromisoformat(v.replace("Z", "+00:00")) for v in cov["domain"]["axes"]["t"]["values"]]
    out = {k: [float("nan") if x is None else float(x) for x in v["values"]]
           for k, v in cov["ranges"].items()}
    return times, out


async def fetch_forecast(session: aiohttp.ClientSession, lat: float, lon: float) -> Forecast:
    """Fetch HARMONIE DINI (deterministic + ensemble 90th percentile precipitation)."""
    async with _dmi_lock:
        sf = await _position(session, "harmonie_dini_sf", lat, lon, SF_PARAMS)
        try:
            t, s = _series(sf)
            missing = [p for p in SF_PARAMS if p not in s]
        except (KeyError, TypeError, ValueError) as err:
            raise DmiError(f"Unexpected DMI response: {err}") from err
        if missing or len(t) < 6:
            raise DmiError(f"DMI response lacks {missing or 'times'}")

        hi = [float("nan")] * len(t)
        try:  # the ensemble is optional
            te, e = _series(await _position(session, "harmonie_dini_eps_percentiles", lat, lon, [EPS_PARAM]))
            idx = {tt: i for i, tt in enumerate(te)}
            vals = e[EPS_PARAM]
            hi = [vals[idx[tt]] if tt in idx else float("nan") for tt in t]
        except (DmiError, KeyError, TypeError, ValueError) as err:
            _LOGGER.warning("No ensemble precipitation from DMI: %s", err)

    acc = [0.0 if v != v else v for v in s["total-precipitation"]]
    precip = [0.0] + [max(0.0, b - a) for a, b in zip(acc, acc[1:])]
    return Forecast(times=t, temp=[v - 273.15 for v in s["temperature-2m"]], wind=s["wind-speed-10m"],
                    gust=s["gust-wind-speed-10m"], wdir=s["wind-dir-10m"], precip=precip,
                    precip_hi=hi, cloud=s["fraction-of-cloud-cover"], vis=s["visibility"])

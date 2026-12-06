"""DMI forecast fetch: checked hourly, fetched only when a new model run is due (fair use)."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import DmiError, DmiRateLimited, fetch_forecast
from .const import (
    DOMAIN,
    ERROR_RETRY,
    MODEL_RUN_INTERVAL,
    PUBLISH_DELAY,
    RATE_LIMIT_RETRY,
    UPDATE_INTERVAL,
)
from .render import Forecast

_LOGGER = logging.getLogger(__name__)

type DmiConfigEntry = ConfigEntry[DmiForecastCoordinator]


class DmiForecastCoordinator(DataUpdateCoordinator[Forecast]):
    """Checks every hour; fetches only once the next model run should be out (run time + 3 h +
    publishing delay), then hourly until it arrives. On failure the last data (and image) is kept.
    The camera redraws every hour regardless, so the timeline keeps moving."""

    config_entry: DmiConfigEntry

    def __init__(self, hass: HomeAssistant, entry: DmiConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {entry.title}",
                         update_interval=UPDATE_INTERVAL)
        self.latitude: float = entry.data[CONF_LATITUDE]
        self.longitude: float = entry.data[CONF_LONGITUDE]

    async def _async_update_data(self) -> Forecast:
        due = self.data.times[0] + MODEL_RUN_INTERVAL + PUBLISH_DELAY if self.data and self.data.times else None
        if due is not None and dt_util.utcnow() < due:
            return self.data  # the current run is still the newest: no request to DMI
        session = async_get_clientsession(self.hass)
        try:
            return await fetch_forecast(session, self.latitude, self.longitude)
        except DmiRateLimited as err:
            raise UpdateFailed(f"{err}; keeping the last image, retrying in "
                               f"{RATE_LIMIT_RETRY // 60} min", retry_after=RATE_LIMIT_RETRY) from err
        except DmiError as err:
            raise UpdateFailed(f"{err}; keeping the last image, retrying in {ERROR_RETRY // 60} min",
                               retry_after=ERROR_RETRY) from err

"""Camera entity serving the forecast image."""
from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from typing import Any

from homeassistant.components.camera import Camera
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import render
from .const import (
    ATTRIBUTION,
    CONF_COUNTRY_CODE,
    CONF_GEONAMES_ID,
    CONF_HEIGHT,
    CONF_HOURS,
    CONF_SCALE,
    CONF_WIDTH,
    DEFAULT_HEIGHT,
    DEFAULT_HOURS,
    DEFAULT_SCALE,
    DEFAULT_WIDTH,
    DOMAIN,
)
from .coordinator import DmiConfigEntry, DmiForecastCoordinator

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: DmiConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Add the forecast camera."""
    async_add_entities([DmiForecastCamera(entry.runtime_data, entry)])


def render_options(entry: ConfigEntry) -> dict[str, Any]:
    """Rendering options with defaults."""
    o = entry.options
    return {
        "hours": int(o.get(CONF_HOURS, DEFAULT_HOURS)),
        "width": int(o.get(CONF_WIDTH, DEFAULT_WIDTH)),
        "height": int(o.get(CONF_HEIGHT, DEFAULT_HEIGHT)),
        "scale": float(o.get(CONF_SCALE, DEFAULT_SCALE)),
    }


class DmiForecastCamera(CoordinatorEntity[DmiForecastCoordinator], Camera):
    """The forecast picture; re-drawn on new data, on the hour and when options change."""

    _attr_has_entity_name = True
    _attr_name = None  # the device name: the chosen place
    _attr_attribution = ATTRIBUTION

    def __init__(self, coordinator: DmiForecastCoordinator, entry: DmiConfigEntry) -> None:
        CoordinatorEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self.content_type = "image/png"  # Camera.__init__ sets the JPEG default
        self._entry = entry
        self._attr_unique_id = entry.unique_id or entry.entry_id
        gid, cc = entry.data.get(CONF_GEONAMES_ID), entry.data.get(CONF_COUNTRY_CODE)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            model="Vejrudsigt",  # no manufacturer: DMI supplies the data, not this integration
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=f"https://www.dmi.dk/lokation/show/{cc}/{gid}/" if gid and cc else None,
        )
        self._image: bytes | None = None
        self._rendered_key: tuple | None = None
        self._render_lock = asyncio.Lock()
        self._render_error: str | None = None

    @property
    def available(self) -> bool:
        """Stay available with the last image while DMI is failing."""
        return self._image is not None or super().available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Forecast period and fetch status."""
        data = self.coordinator.data
        attrs: dict[str, Any] = {
            "latitude": self.coordinator.latitude,
            "longitude": self.coordinator.longitude,
            "last_update_success": self.coordinator.last_update_success,
        }
        if data is not None and data.times:
            attrs["forecast_start"] = data.times[0].isoformat()
            attrs["forecast_end"] = data.times[-1].isoformat()
        if self._render_error:
            attrs["render_error"] = self._render_error
        return attrs

    async def async_added_to_hass(self) -> None:
        """Draw the first image and redraw at the top of every hour."""
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._hour_tick, minute=0, second=5))
        self.async_on_remove(self._entry.add_update_listener(self._options_updated))
        await self._async_render()

    def _key(self) -> tuple:
        now = dt_util.utcnow()
        return (id(self.coordinator.data), now.strftime("%Y%m%d%H"),
                tuple(sorted(render_options(self._entry).items())))

    async def _async_render(self) -> None:
        """Redraw if out of date (in the executor: CPU-bound), then update the state.

        On failure the previous image is kept."""
        async with self._render_lock:
            data = self.coordinator.data
            key = self._key()
            if data is not None and key != self._rendered_key:
                try:
                    image = await self.hass.async_add_executor_job(
                        _render, data, self.coordinator.latitude, self.coordinator.longitude,
                        render_options(self._entry))
                except Exception as err:  # noqa: BLE001 - keep serving the last image
                    if self._render_error != str(err):
                        _LOGGER.warning("Could not draw the forecast for %s: %s", self._entry.title, err)
                    self._render_error = str(err)
                else:
                    self._image, self._rendered_key, self._render_error = image, key, None
        if self.hass is not None and self.entity_id:
            self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        """New data (or a failed fetch): redraw if needed and update the state."""
        self.hass.async_create_task(self._async_render(), eager_start=True)

    @callback
    def _hour_tick(self, _now: datetime) -> None:
        """Move the timeline along."""
        self.hass.async_create_task(self._async_render(), eager_start=True)

    async def _options_updated(self, _hass: HomeAssistant, _entry: ConfigEntry) -> None:
        """Options changed: redraw without fetching or reloading."""
        await self._async_render()

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        """Return the PNG, redrawing first if it is out of date (e.g. the hour has changed)."""
        if self._key() != self._rendered_key:
            await self._async_render()
        return self._image


def _render(data: render.Forecast, lat: float, lon: float, opts: dict[str, Any]) -> bytes:
    return render.render(data, lat, lon, **opts)

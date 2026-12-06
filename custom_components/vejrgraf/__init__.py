"""Vejrgraf: a weather forecast chart (DMI open data) as a camera entity."""
from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import DmiConfigEntry, DmiForecastCoordinator

PLATFORMS = [Platform.CAMERA]


async def async_setup_entry(hass: HomeAssistant, entry: DmiConfigEntry) -> bool:
    """Fetch the first forecast, then set up the camera.

    A failed first fetch does not fail the setup: Home Assistant would then retry the whole setup
    after 5, 10, 20, 40 ... s, which keeps DMI's rate limit (HTTP 429) alive. The coordinator
    retries on its own schedule instead (15 min after a 429); the camera is unavailable until
    the first forecast arrives."""
    coordinator = DmiForecastCoordinator(hass, entry)
    await coordinator.async_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DmiConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

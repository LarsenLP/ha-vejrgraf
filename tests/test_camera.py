"""Set-up, camera image, options redraw and DMI failures (DMI mocked)."""
from __future__ import annotations

import io
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
from PIL import Image

from homeassistant.components.camera import async_get_image
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.vejrgraf.api import DmiRateLimited
from custom_components.vejrgraf.const import DOMAIN

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from .conftest import NOW, make_forecast

FETCH = "custom_components.vejrgraf.coordinator.fetch_forecast"
ENTITY = "camera.aarhus"


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="2624652", title="Aarhus", data={
        "place": "Aarhus", "latitude": 56.15674, "longitude": 10.21076,
        "geonames_id": 2624652, "country_code": "DK", "admin1": "Region Midtjylland"})
    entry.add_to_hass(hass)
    return entry


async def _size(hass: HomeAssistant) -> tuple[int, int]:
    image = await async_get_image(hass, ENTITY)
    assert image.content_type == "image/png"
    return Image.open(io.BytesIO(image.content)).size


async def test_setup_and_image(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)
    entry = _entry(hass)
    with patch(FETCH, AsyncMock(return_value=make_forecast())) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        fetch.assert_awaited_once()

        state = hass.states.get(ENTITY)
        assert state is not None and state.state == "idle"
        assert state.attributes["friendly_name"] == "Aarhus"
        assert await _size(hass) == (1534, 864)

        reg = er.async_get(hass).async_get(ENTITY)
        assert reg.unique_id == "2624652"
        device = dr.async_get(hass).async_get(reg.device_id)
        assert device.name == "Aarhus"
        assert device.configuration_url == "https://www.dmi.dk/lokation/show/DK/2624652/"

        # options change: redrawn at the new size, no new download, no reload
        hass.config_entries.async_update_entry(entry, options={"hours": 24, "width": 500, "height": 400, "scale": 1})
        await hass.async_block_till_done()
        assert await _size(hass) == (500, 400)
        fetch.assert_awaited_once()

        # a new hour moves the timeline: image changes without a download
        before = (await async_get_image(hass, ENTITY)).content
        freezer.tick(timedelta(hours=2))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert (await async_get_image(hass, ENTITY)).content != before

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_rate_limited_keeps_image(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(NOW)
    entry = _entry(hass)
    with patch(FETCH, AsyncMock(return_value=make_forecast())):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    freezer.tick(timedelta(hours=4, minutes=40))  # 17:50 UTC: the 15 UTC run is due -> fetch
    before = (await async_get_image(hass, ENTITY)).content

    with patch(FETCH, AsyncMock(side_effect=DmiRateLimited("HTTP 429"))) as fetch:
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        fetch.assert_awaited_once()
    state = hass.states.get(ENTITY)
    assert state.state == "idle"  # still available
    assert state.attributes["last_update_success"] is False
    assert (await async_get_image(hass, ENTITY)).content == before
    # the next attempt comes 15 minutes later, not after the usual hour
    with patch(FETCH, AsyncMock(return_value=make_forecast())) as fetch:
        freezer.tick(timedelta(minutes=14))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        fetch.assert_not_awaited()
        freezer.tick(timedelta(minutes=2))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        fetch.assert_awaited_once()
    assert hass.states.get(ENTITY).attributes["last_update_success"] is True


async def test_fetches_only_when_new_run_due(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run 12 UTC fetched at 13:10; the 15 UTC run is expected from 17:45, so no requests before."""
    freezer.move_to(NOW)
    entry = _entry(hass)
    with patch(FETCH, AsyncMock(return_value=make_forecast())):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    with patch(FETCH, AsyncMock(return_value=make_forecast())) as fetch:
        for _ in range(4):  # 14:10, 15:10, 16:10, 17:10
            freezer.tick(timedelta(hours=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
        fetch.assert_not_awaited()
        freezer.tick(timedelta(hours=1))  # 18:10 > 17:45
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        fetch.assert_awaited_once()


async def test_first_fetch_fails_waits_15_min(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """A 429 at setup: the entry still loads (no fast setup retries), the camera is unavailable,
    and the next request comes 15 min later."""
    freezer.move_to(NOW)
    entry = _entry(hass)
    with patch(FETCH, AsyncMock(side_effect=DmiRateLimited("HTTP 429"))) as fetch:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        fetch.assert_awaited_once()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ENTITY).state == "unavailable"
    with patch(FETCH, AsyncMock(return_value=make_forecast())) as fetch:
        for _ in range(14):  # nothing for 14 minutes
            freezer.tick(timedelta(minutes=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
        fetch.assert_not_awaited()
        freezer.tick(timedelta(minutes=2))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        fetch.assert_awaited_once()
    assert hass.states.get(ENTITY).state == "idle"
    assert (await async_get_image(hass, ENTITY)).content[1:4] == b"PNG"

"""Config and options flow tests (geocoder and DMI mocked)."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vejrgraf.api import GeocodeError, Place
from custom_components.vejrgraf.const import DOMAIN

from pytest_homeassistant_custom_component.common import MockConfigEntry

AARHUS = Place(2624652, "Aarhus", 56.15674, 10.21076, "DK", "Region Midtjylland")
AARHUS_FOREIGN = Place(9999999, "Aarhus", 1.0, 2.0, "US", "Somewhere")
FLOW = "custom_components.vejrgraf.config_flow"


@pytest.fixture(autouse=True)
def no_setup():
    with patch("custom_components.vejrgraf.async_setup_entry", return_value=True) as m:
        yield m


async def _start(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


async def test_search_and_pick(hass: HomeAssistant) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    with patch(f"{FLOW}.search_places", AsyncMock(return_value=[AARHUS, AARHUS_FOREIGN])) as search:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"town": " Aarhus "})
    search.assert_awaited_once()
    assert search.await_args.args[1] == "Aarhus"
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pick"
    opts = result["data_schema"].schema["place"].config["options"]
    assert opts[0] == {"value": "2624652", "label": "Aarhus, Region Midtjylland, DK"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"place": "2624652"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Vejrgraf Aarhus"
    assert result["data"] == {"place": "Aarhus", "latitude": 56.15674, "longitude": 10.21076,
                              "geonames_id": 2624652, "country_code": "DK", "admin1": "Region Midtjylland"}
    assert result["result"].unique_id == "2624652"


async def test_search_again(hass: HomeAssistant) -> None:
    result = await _start(hass)
    with patch(f"{FLOW}.search_places", AsyncMock(return_value=[AARHUS])):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"town": "Aarhus"})
    opts = result["data_schema"].schema["place"].config["options"]
    assert opts[-1]["value"] == "search_again"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"place": "search_again"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert not result["errors"]


async def test_no_matches(hass: HomeAssistant) -> None:
    result = await _start(hass)
    with patch(f"{FLOW}.search_places", AsyncMock(return_value=[])):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"town": "Xyzzy"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"town": "no_matches"}


async def test_cannot_connect(hass: HomeAssistant) -> None:
    result = await _start(hass)
    with patch(f"{FLOW}.search_places", AsyncMock(side_effect=GeocodeError("boom"))):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"town": "Aarhus"})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_duplicate_place(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id="2624652", title="Aarhus").add_to_hass(hass)
    result = await _start(hass)
    with patch(f"{FLOW}.search_places", AsyncMock(return_value=[AARHUS])):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"town": "Aarhus"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"place": "2624652"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_empty_uses_home(hass: HomeAssistant) -> None:
    hass.config.location_name = "Testhjem"
    result = await _start(hass)
    with patch(f"{FLOW}.search_places", AsyncMock()) as search:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"town": ""})
    search.assert_not_awaited()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Vejrgraf Testhjem"
    assert result["data"]["latitude"] == hass.config.latitude
    assert result["result"].unique_id == "home"


async def test_options(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="2624652", title="Aarhus",
                            data={"place": "Aarhus", "latitude": 56.15, "longitude": 10.21})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"hours": 36, "width": 600, "height": 400, "scale": 1.5})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"hours": 36, "width": 600, "height": 400, "scale": 1.5}

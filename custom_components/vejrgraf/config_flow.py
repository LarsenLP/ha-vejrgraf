"""Config flow: search a town, pick a match; options for the image."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .api import GeocodeError, Place, search_places
from .const import (
    CONF_ADMIN1,
    CONF_COUNTRY_CODE,
    CONF_GEONAMES_ID,
    CONF_HEIGHT,
    CONF_HOURS,
    CONF_PLACE,
    CONF_SCALE,
    CONF_TOWN,
    CONF_WIDTH,
    DEFAULT_HEIGHT,
    DEFAULT_HOURS,
    DEFAULT_SCALE,
    DEFAULT_WIDTH,
    DOMAIN,
    MAX_HEIGHT,
    MAX_HOURS,
    MAX_SCALE,
    MAX_WIDTH,
    MIN_HEIGHT,
    MIN_HOURS,
    MIN_SCALE,
    MIN_WIDTH,
)

HOME = "home"  # unique_id for an entry that uses Home Assistant's own location
SEARCH_AGAIN = "search_again"  # extra choice in the match list: back to the search field


def _title(place: str) -> str:
    """Entry title, which becomes the device name and the camera's entity_id."""
    return f"Vejrgraf {place}"


class DmiForecastImageConfigFlow(ConfigFlow, domain=DOMAIN):
    """Step 1 'user': town name (empty = HA's home location). Step 2 'pick': choose a match."""

    VERSION = 1

    def __init__(self) -> None:
        self._places: dict[str, Place] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> DmiForecastImageOptionsFlow:
        """Options: period and image size."""
        return DmiForecastImageOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Search for a town."""
        errors: dict[str, str] = {}
        if user_input is not None:
            town = (user_input.get(CONF_TOWN) or "").strip()
            if not town:
                return await self._async_create_home()
            try:
                places = await search_places(async_get_clientsession(self.hass), town)
            except GeocodeError:
                errors["base"] = "cannot_connect"
            else:
                if places:
                    self._places = {str(p.geonames_id): p for p in places}
                    return await self.async_step_pick()
                errors[CONF_TOWN] = "no_matches"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Optional(CONF_TOWN, default=(user_input or {}).get(CONF_TOWN, "")): TextSelector()}),
            description_placeholders={"home": self.hass.config.location_name},
            errors=errors,
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose one of the matches, or go back and search again."""
        if user_input is not None and user_input.get(CONF_PLACE) == SEARCH_AGAIN:
            return await self.async_step_user()
        if user_input is not None and user_input.get(CONF_PLACE) in self._places:
            p = self._places[user_input[CONF_PLACE]]
            await self.async_set_unique_id(str(p.geonames_id))
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title=_title(p.name), data={
                CONF_PLACE: p.name, CONF_LATITUDE: p.latitude, CONF_LONGITUDE: p.longitude,
                CONF_GEONAMES_ID: p.geonames_id, CONF_COUNTRY_CODE: p.country_code, CONF_ADMIN1: p.admin1,
            })

        options = [SelectOptionDict(value=k, label=p.label) for k, p in self._places.items()]
        back = "← Søg igen" if (self.hass.config.language or "").startswith("da") else "← Search again"
        options.append(SelectOptionDict(value=SEARCH_AGAIN, label=back))
        return self.async_show_form(
            step_id="pick",
            data_schema=vol.Schema({vol.Required(CONF_PLACE, default=options[0]["value"]): SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))}),
            description_placeholders={"count": str(len(options))},
        )

    async def _async_create_home(self) -> ConfigFlowResult:
        """Use Home Assistant's home location (no outside lookup)."""
        await self.async_set_unique_id(HOME)
        self._abort_if_unique_id_configured()
        name = self.hass.config.location_name or "Home"
        return self.async_create_entry(title=_title(name), data={
            CONF_PLACE: name, CONF_LATITUDE: self.hass.config.latitude,
            CONF_LONGITUDE: self.hass.config.longitude,
        })


def _number(lo: float, hi: float, step: float, unit: str | None = None) -> NumberSelector:
    return NumberSelector(NumberSelectorConfig(min=lo, max=hi, step=step, mode=NumberSelectorMode.BOX,
                                               unit_of_measurement=unit))


class DmiForecastImageOptionsFlow(OptionsFlow):
    """Period and image size; applied by redrawing (no reload, no new download)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(data={
                CONF_HOURS: int(user_input[CONF_HOURS]), CONF_WIDTH: int(user_input[CONF_WIDTH]),
                CONF_HEIGHT: int(user_input[CONF_HEIGHT]), CONF_SCALE: float(user_input[CONF_SCALE]),
            })
        o = self.config_entry.options
        schema = vol.Schema({
            vol.Required(CONF_HOURS, default=o.get(CONF_HOURS, DEFAULT_HOURS)): _number(MIN_HOURS, MAX_HOURS, 1, "h"),
            vol.Required(CONF_WIDTH, default=o.get(CONF_WIDTH, DEFAULT_WIDTH)): _number(MIN_WIDTH, MAX_WIDTH, 1, "px"),
            vol.Required(CONF_HEIGHT, default=o.get(CONF_HEIGHT, DEFAULT_HEIGHT)):
                _number(MIN_HEIGHT, MAX_HEIGHT, 1, "px"),
            vol.Required(CONF_SCALE, default=o.get(CONF_SCALE, DEFAULT_SCALE)): _number(MIN_SCALE, MAX_SCALE, 0.5, "x"),
        })
        return self.async_show_form(step_id="init", data_schema=schema)

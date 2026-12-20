"""Config flow for AMT-8000 integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback

from .const import (
    CONF_AWAY_PARTITIONS,
    CONF_HOST,
    CONF_NIGHT_PARTITIONS,
    CONF_NUM_PARTITIONS,
    CONF_NUM_ZONES,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_STAY_PARTITIONS,
    DEFAULT_NUM_PARTITIONS,
    DEFAULT_NUM_ZONES,
    DEFAULT_PORT,
    DOMAIN,
)
from .isec2 import MAX_PARTITIONS, MAX_ZONES, AuthError, CommunicationError, test_connection

_LOGGER = logging.getLogger(__name__)

PARTITION_LISTS = (CONF_AWAY_PARTITIONS, CONF_STAY_PARTITIONS, CONF_NIGHT_PARTITIONS)


def parse_partition_list(value: str) -> list[int]:
    """Parse "1, 2" into [1, 2]. Raises ValueError on anything else."""
    parts = [p.strip() for p in (value or "").split(",") if p.strip()]
    numbers = [int(p) for p in parts]
    if any(not 0 <= n <= MAX_PARTITIONS for n in numbers):
        raise ValueError("out of range")
    if 0 in numbers and len(numbers) > 1:
        raise ValueError("0 (all) can't be combined with other partitions")
    return sorted(set(numbers))


def _format_partition_list(numbers: list[int] | None) -> str:
    return ", ".join(str(n) for n in numbers or [])


def _modes_schema(defaults: dict[str, Any]) -> dict:
    return {
        vol.Optional(CONF_NUM_ZONES, default=defaults.get(CONF_NUM_ZONES, DEFAULT_NUM_ZONES)): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=MAX_ZONES)
        ),
        vol.Optional(
            CONF_NUM_PARTITIONS,
            default=defaults.get(CONF_NUM_PARTITIONS, DEFAULT_NUM_PARTITIONS),
        ): vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_PARTITIONS)),
        vol.Optional(
            CONF_AWAY_PARTITIONS,
            default=_format_partition_list(defaults.get(CONF_AWAY_PARTITIONS, [0])),
        ): str,
        vol.Optional(
            CONF_STAY_PARTITIONS,
            default=_format_partition_list(defaults.get(CONF_STAY_PARTITIONS)),
        ): str,
        vol.Optional(
            CONF_NIGHT_PARTITIONS,
            default=_format_partition_list(defaults.get(CONF_NIGHT_PARTITIONS)),
        ): str,
    }


def _parse_modes(user_input: dict[str, Any], errors: dict[str, str]) -> dict[str, Any]:
    """Turn the partition-list strings into lists, recording field errors."""
    parsed = dict(user_input)
    for key in PARTITION_LISTS:
        try:
            parsed[key] = parse_partition_list(user_input.get(key, ""))
        except ValueError:
            errors[key] = "invalid_partitions"
    if not errors and not parsed[CONF_AWAY_PARTITIONS]:
        errors[CONF_AWAY_PARTITIONS] = "away_required"
    return parsed


class AMTConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for AMT-8000."""

    VERSION = 3

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _parse_modes(user_input, errors)
            if not errors:
                await self.async_set_unique_id(f"amt8000_{data[CONF_HOST]}_{data[CONF_PORT]}")
                self._abort_if_unique_id_configured()
                try:
                    await test_connection(data[CONF_HOST], data[CONF_PORT], data[CONF_PASSWORD])
                except AuthError:
                    errors["base"] = "invalid_auth"
                except CommunicationError:
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error while testing the connection")
                    errors["base"] = "unknown"
                else:
                    return self.async_create_entry(title=f"AMT-8000 ({data[CONF_HOST]})", data=data)

        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
                vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.Coerce(int),
                vol.Required(CONF_PASSWORD): str,
                **_modes_schema({}),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AMTOptionsFlow()


class AMTOptionsFlow(OptionsFlow):
    """Zones, partitions and arm modes, editable after setup."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            options = _parse_modes(user_input, errors)
            if not errors:
                return self.async_create_entry(data=options)

        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(_modes_schema(current)), errors=errors
        )

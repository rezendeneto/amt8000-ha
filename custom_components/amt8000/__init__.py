"""The AMT-8000 integration."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_HOST, CONF_PASSWORD, CONF_PORT, DEFAULT_PORT
from .coordinator import AMTCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.SENSOR,
]


@dataclass
class AMTRuntimeData:
    """Per-entry runtime data."""

    coordinator: AMTCoordinator
    config: dict[str, Any]


type AMTConfigEntry = ConfigEntry[AMTRuntimeData]


def entry_config(entry: ConfigEntry) -> dict[str, Any]:
    """Setup data with options layered on top."""
    return {**entry.data, **entry.options}


async def async_setup_entry(hass: HomeAssistant, entry: AMTConfigEntry) -> bool:
    """Set up AMT-8000 from a config entry."""
    config = entry_config(entry)
    coordinator = AMTCoordinator(
        hass,
        host=config[CONF_HOST],
        port=config.get(CONF_PORT, DEFAULT_PORT),
        password=config[CONF_PASSWORD],
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = AMTRuntimeData(coordinator=coordinator, config=config)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_update))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload_on_update(hass: HomeAssistant, entry: AMTConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: AMTConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


_PARTITION_UID = re.compile(r"^(?P<prefix>.+_partition_)(?P<number>\d+)$")


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old entries.

    Version 2 -> 3: partition entities were numbered one too high. Status byte
    21 + N is partition N, but version 2 read byte 21 as partition 1, so its
    "Partition k" showed (and was named after) the panel's partition k - 1.
    Shift each unique ID down by one so entity names and IDs users gave a
    partition stay with that partition; the old "Partition 1" (byte 21, not a
    partition) is removed.
    """
    if entry.version > 3:
        return False
    if entry.version == 2:
        registry = er.async_get(hass)
        entries = [
            (e, m)
            for e in er.async_entries_for_config_entry(registry, entry.entry_id)
            if e.domain == "alarm_control_panel" and (m := _PARTITION_UID.match(e.unique_id))
        ]
        # Ascending order frees partition_k before partition_k+1 moves into it.
        for reg_entry, match in sorted(entries, key=lambda item: int(item[1]["number"])):
            number = int(match["number"])
            if number == 1:
                _LOGGER.info("Removing %s: it showed status byte 21, not a partition", reg_entry.entity_id)
                registry.async_remove(reg_entry.entity_id)
                continue
            new_uid = f"{match['prefix']}{number - 1}"
            _LOGGER.info(
                "Migrating %s: unique ID %s -> %s", reg_entry.entity_id, reg_entry.unique_id, new_uid
            )
            registry.async_update_entity(reg_entry.entity_id, new_unique_id=new_uid)
        hass.config_entries.async_update_entry(entry, version=3)
    return True

"""Binary sensors for AMT-8000."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AMTConfigEntry
from .const import CONF_NUM_ZONES, DEFAULT_NUM_ZONES
from .coordinator import AMTCoordinator
from .entity import AMTEntity
from .isec2 import AMTStatus, Zone


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AMTConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up zone and system binary sensors."""
    coordinator = entry.runtime_data.coordinator
    config = entry.runtime_data.config
    num_zones = config.get(CONF_NUM_ZONES, DEFAULT_NUM_ZONES)

    entities: list[BinarySensorEntity] = []
    for zone in coordinator.data.zones[:num_zones]:
        if zone.enabled:
            entities += [
                AMTZoneSensor(coordinator, config, zone.number),
                AMTZoneTamperSensor(coordinator, config, zone.number),
                AMTZoneBatterySensor(coordinator, config, zone.number),
            ]
    entities += [
        AMTSystemSensor(
            coordinator, config, "siren", "Siren", BinarySensorDeviceClass.SOUND, lambda s: s.siren
        ),
        AMTSystemSensor(
            coordinator,
            config,
            "tamper",
            "System Tamper",
            BinarySensorDeviceClass.TAMPER,
            lambda s: s.tamper,
            diagnostic=True,
        ),
        AMTSystemSensor(
            coordinator,
            config,
            "zones_firing",
            "Zones Firing",
            BinarySensorDeviceClass.PROBLEM,
            lambda s: s.zones_firing,
        ),
    ]
    async_add_entities(entities)


class _AMTZoneEntity(AMTEntity, BinarySensorEntity):
    """A per-zone binary sensor."""

    def __init__(self, coordinator: AMTCoordinator, config: dict[str, Any], number: int, suffix: str) -> None:
        super().__init__(coordinator, config, f"zone_{number}{suffix}")
        self._number = number

    @property
    def _zone(self) -> Zone | None:
        return self.coordinator.data.zone(self._number)

    @property
    def available(self) -> bool:
        return super().available and self._zone is not None


class AMTZoneSensor(_AMTZoneEntity):
    """Live zone state: on while the sensor detects motion or is open."""

    _attr_device_class = BinarySensorDeviceClass.MOTION

    def __init__(self, coordinator: AMTCoordinator, config: dict[str, Any], number: int) -> None:
        super().__init__(coordinator, config, number, "")
        self._attr_name = f"Zone {number}"

    @property
    def is_on(self) -> bool | None:
        zone = self._zone
        # Only the live "open" flag. "Violated" is alarm memory, which used to
        # keep a zone on for weeks after a single trigger.
        return zone.open if zone else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        zone = self._zone
        if zone is None:
            return {}
        return {
            "alarm_memory": zone.violated,
            "bypassed": zone.bypassed,
            "tamper": zone.tamper,
            "low_battery": zone.low_battery,
        }


class AMTZoneTamperSensor(_AMTZoneEntity):
    """On while the zone's tamper switch is open."""

    _attr_device_class = BinarySensorDeviceClass.TAMPER
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AMTCoordinator, config: dict[str, Any], number: int) -> None:
        super().__init__(coordinator, config, number, "_tamper")
        self._attr_name = f"Zone {number} Tamper"

    @property
    def is_on(self) -> bool | None:
        zone = self._zone
        return zone.tamper if zone else None


class AMTZoneBatterySensor(_AMTZoneEntity):
    """Battery device class: on means LOW."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AMTCoordinator, config: dict[str, Any], number: int) -> None:
        super().__init__(coordinator, config, number, "_battery")
        self._attr_name = f"Zone {number} Battery"

    @property
    def is_on(self) -> bool | None:
        zone = self._zone
        # Earlier versions returned `not low_battery`, so every healthy
        # battery showed as low.
        return zone.low_battery if zone else None


class AMTSystemSensor(AMTEntity, BinarySensorEntity):
    """A panel-wide flag."""

    def __init__(
        self,
        coordinator: AMTCoordinator,
        config: dict[str, Any],
        key: str,
        name: str,
        device_class: BinarySensorDeviceClass,
        value: Callable[[AMTStatus], bool],
        diagnostic: bool = False,
    ) -> None:
        super().__init__(coordinator, config, key)
        self._attr_name = name
        self._attr_device_class = device_class
        self._value = value
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        return self._value(self.coordinator.data)

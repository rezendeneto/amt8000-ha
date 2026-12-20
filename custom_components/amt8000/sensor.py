"""Sensors for AMT-8000."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AMTConfigEntry
from .entity import AMTEntity
from .isec2 import BatteryStatus


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AMTConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up panel sensors."""
    coordinator = entry.runtime_data.coordinator
    config = entry.runtime_data.config
    async_add_entities(
        [
            AMTBatteryLevelSensor(coordinator, config, "battery_level"),
            AMTBatteryStatusSensor(coordinator, config, "battery_status"),
            AMTModelSensor(coordinator, config, "model"),
            AMTVersionSensor(coordinator, config, "version"),
        ]
    )


class AMTBatteryLevelSensor(AMTEntity, SensorEntity):
    """Main battery charge, approximated from its status."""

    _attr_name = "Battery Level"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> int:
        return self.coordinator.data.battery.level


class AMTBatteryStatusSensor(AMTEntity, SensorEntity):
    """Main battery status."""

    _attr_name = "Battery Status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [s.value for s in BatteryStatus if s is not BatteryStatus.UNKNOWN]
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str | None:
        battery = self.coordinator.data.battery
        return None if battery is BatteryStatus.UNKNOWN else battery.value

    @property
    def icon(self) -> str:
        battery = self.coordinator.data.battery
        if battery in (BatteryStatus.MISSING, BatteryStatus.SHORT_CIRCUITED, BatteryStatus.DEAD):
            return "mdi:battery-alert"
        return {
            BatteryStatus.LOW: "mdi:battery-low",
            BatteryStatus.MIDDLE: "mdi:battery-medium",
            BatteryStatus.FULL: "mdi:battery-high",
        }.get(battery, "mdi:battery-unknown")


class AMTModelSensor(AMTEntity, SensorEntity):
    """Panel model."""

    _attr_name = "Model"
    _attr_icon = "mdi:alarm-panel"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str:
        return self.coordinator.data.model


class AMTVersionSensor(AMTEntity, SensorEntity):
    """Panel firmware version."""

    _attr_name = "Firmware Version"
    _attr_icon = "mdi:information-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> str:
        return self.coordinator.data.version

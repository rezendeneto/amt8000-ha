"""Alarm control panels for AMT-8000."""

from __future__ import annotations

from typing import Any

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AMTConfigEntry
from .const import (
    ALL,
    CONF_AWAY_PARTITIONS,
    CONF_NIGHT_PARTITIONS,
    CONF_NUM_PARTITIONS,
    CONF_STAY_PARTITIONS,
    DEFAULT_NUM_PARTITIONS,
)
from .coordinator import AMTCoordinator
from .entity import AMTEntity
from .isec2 import AlarmState, AMTStatus


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AMTConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the main panel and one panel per enabled partition."""
    coordinator = entry.runtime_data.coordinator
    config = entry.runtime_data.config
    num_partitions = config.get(CONF_NUM_PARTITIONS, DEFAULT_NUM_PARTITIONS)

    entities: list[AlarmControlPanelEntity] = [AMTAlarmPanel(coordinator, config)]
    entities.extend(
        AMTPartitionPanel(coordinator, config, partition.number)
        for partition in coordinator.data.partitions[:num_partitions]
        if partition.enabled
    )
    async_add_entities(entities)


def _covers_all(partitions: list[int]) -> bool:
    return partitions == [ALL]


class AMTAlarmPanel(AMTEntity, AlarmControlPanelEntity):
    """The whole panel, armed in away/home/night modes made of partition sets."""

    _attr_code_arm_required = False
    _attr_name = "Alarm"

    def __init__(self, coordinator: AMTCoordinator, config: dict[str, Any]) -> None:
        super().__init__(coordinator, config, "alarm")
        self._away = list(config.get(CONF_AWAY_PARTITIONS) or [ALL])
        self._stay = list(config.get(CONF_STAY_PARTITIONS) or [])
        self._night = list(config.get(CONF_NIGHT_PARTITIONS) or [])

        features = AlarmControlPanelEntityFeature.ARM_AWAY | AlarmControlPanelEntityFeature.TRIGGER
        if self._stay:
            features |= AlarmControlPanelEntityFeature.ARM_HOME
        if self._night:
            features |= AlarmControlPanelEntityFeature.ARM_NIGHT
        self._attr_supported_features = features

    def _mode_for(self, status: AMTStatus) -> AlarmControlPanelState:
        """Name the armed state after the configured mode it matches."""
        armed = status.armed_partitions
        everything = status.state == AlarmState.ARMED or armed == status.enabled_partitions
        for partitions, state in (
            (self._night, AlarmControlPanelState.ARMED_NIGHT),
            (self._stay, AlarmControlPanelState.ARMED_HOME),
            (self._away, AlarmControlPanelState.ARMED_AWAY),
        ):
            if partitions and (partitions == armed or (_covers_all(partitions) and everything)):
                return state
        # Armed in a combination no mode describes (e.g. from the keypad).
        return AlarmControlPanelState.ARMED_CUSTOM_BYPASS

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        status = self.coordinator.data
        if status.siren or any(p.firing for p in status.partitions if p.enabled):
            return AlarmControlPanelState.TRIGGERED
        if status.state == AlarmState.DISARMED:
            return AlarmControlPanelState.DISARMED
        return self._mode_for(status)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Only attributes that change with the alarm itself: live motion and
        # the panel clock would rewrite this entity on every poll.
        status = self.coordinator.data
        zones = [z for z in status.zones if z.enabled]
        return {
            "armed_partitions": status.armed_partitions,
            "alarm_memory_zones": [z.number for z in zones if z.violated],
            "bypassed_zones": [z.number for z in zones if z.bypassed],
        }

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        await self.coordinator.async_disarm()

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        await self.coordinator.async_set_mode(self._away)

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self.coordinator.async_set_mode(self._stay)

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        await self.coordinator.async_set_mode(self._night)

    async def async_alarm_trigger(self, code: str | None = None) -> None:
        await self.coordinator.async_trigger_panic()


class AMTPartitionPanel(AMTEntity, AlarmControlPanelEntity):
    """One partition. Arming or disarming it leaves the other partitions alone."""

    _attr_code_arm_required = False
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_AWAY | AlarmControlPanelEntityFeature.ARM_HOME
    )

    def __init__(self, coordinator: AMTCoordinator, config: dict[str, Any], number: int) -> None:
        super().__init__(coordinator, config, f"partition_{number}")
        self._number = number
        self._attr_name = f"Partition {number}"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.partition(self._number) is not None

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        partition = self.coordinator.data.partition(self._number)
        if partition is None:
            return None
        if partition.firing:
            return AlarmControlPanelState.TRIGGERED
        if partition.armed:
            return AlarmControlPanelState.ARMED_HOME if partition.stay else AlarmControlPanelState.ARMED_AWAY
        return AlarmControlPanelState.DISARMED

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        partition = self.coordinator.data.partition(self._number)
        return {"alarm_memory": partition.fired} if partition else {}

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        await self.coordinator.async_disarm(self._number)

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        await self.coordinator.async_arm_partition(self._number)

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self.coordinator.async_arm_partition(self._number, stay=True)

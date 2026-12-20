"""Home Assistant level tests: setup, entity states, commands and migration."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.amt8000.const import DOMAIN

from .fake_panel import STATUS_MEMORY, FakePanel

PASSWORD = "123456"


def _data(port: int) -> dict:
    return {
        "host": "127.0.0.1",
        "port": port,
        "password": PASSWORD,
        "num_zones": 9,
        "num_partitions": 2,
        "away_partitions": [0],
        "stay_partitions": [1],
        "night_partitions": [],
    }


async def _setup(hass: HomeAssistant, panel: FakePanel, version: int = 3) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=_data(panel.port),
        version=version,
        unique_id=f"amt8000_127.0.0.1_{panel.port}",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture(autouse=True)
def _fast_retry():
    with patch("custom_components.amt8000.coordinator.RETRY_DELAY", 0):
        yield


async def test_entity_states(hass: HomeAssistant):
    async with FakePanel(status=STATUS_MEMORY) as panel:
        entry = await _setup(hass, panel)
        assert entry.state is ConfigEntryState.LOADED
        states = {s.entity_id: s for s in hass.states.async_all()}

        # Healthy batteries are off (battery device class: on = low).
        battery = [e for e in states if e.endswith("_battery") and "zone" in e]
        assert len(battery) == 9
        assert all(states[e].state == "off" for e in battery)

        # Zone 3 carries alarm memory but no live motion.
        zone3 = states["binary_sensor.intelbras_amt_8000_zone_3"]
        assert zone3.state == "off"
        assert zone3.attributes["alarm_memory"] is True

        # Partitions 1 and 2, not the old off-by-one "Partition 1" = byte 21.
        panels = sorted(e for e in states if e.startswith("alarm_control_panel."))
        assert panels == [
            "alarm_control_panel.intelbras_amt_8000_alarm",
            "alarm_control_panel.intelbras_amt_8000_partition_1",
            "alarm_control_panel.intelbras_amt_8000_partition_2",
        ]
        assert states["alarm_control_panel.intelbras_amt_8000_partition_2"].attributes["alarm_memory"] is True
        assert states["sensor.intelbras_amt_8000_model"].state == "AMT-8000 (0x8a)"
        assert states["sensor.intelbras_amt_8000_battery_status"].state == "full"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_home_mode_arms_partition_1_and_partition_panel_disarms_only_itself(hass: HomeAssistant):
    async with FakePanel() as panel:
        entry = await _setup(hass, panel)
        alarm = "alarm_control_panel.intelbras_amt_8000_alarm"

        await hass.services.async_call(
            "alarm_control_panel", "alarm_arm_home", {"entity_id": alarm}, blocking=True
        )
        await hass.async_block_till_done()
        assert hass.states.get(alarm).state == "armed_home"
        assert hass.states.get(alarm).attributes["armed_partitions"] == [1]

        await hass.services.async_call(
            "alarm_control_panel",
            "alarm_arm_away",
            {"entity_id": "alarm_control_panel.intelbras_amt_8000_partition_2"},
            blocking=True,
        )
        await hass.services.async_call(
            "alarm_control_panel",
            "alarm_disarm",
            {"entity_id": "alarm_control_panel.intelbras_amt_8000_partition_1"},
            blocking=True,
        )
        await hass.async_block_till_done()
        # Disarming partition 1 left partition 2 armed.
        assert hass.states.get("alarm_control_panel.intelbras_amt_8000_partition_1").state == "disarmed"
        assert hass.states.get("alarm_control_panel.intelbras_amt_8000_partition_2").state == "armed_away"
        arm_cmds = [p for cmd, p in panel.received if cmd == 0x401E]
        assert bytes([1, 0]) in arm_cmds
        await hass.config_entries.async_unload(entry.entry_id)


async def test_refused_arm_raises_and_disarms_again(hass: HomeAssistant):
    async with FakePanel() as panel:
        entry = await _setup(hass, panel)
        panel.refuse_arm = {0xFF}
        with pytest.raises(HomeAssistantError, match="refused"):
            await hass.services.async_call(
                "alarm_control_panel",
                "alarm_arm_away",
                {"entity_id": "alarm_control_panel.intelbras_amt_8000_alarm"},
                blocking=True,
            )
        await hass.async_block_till_done()
        assert hass.states.get("alarm_control_panel.intelbras_amt_8000_alarm").state == "disarmed"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_one_failed_poll_keeps_entities_available(hass: HomeAssistant):
    async with FakePanel() as panel:
        entry = await _setup(hass, panel)
        coordinator = entry.runtime_data.coordinator
        panel.drop_connections = 2  # the poll and its retry both fail
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.last_update_success
        assert hass.states.get("alarm_control_panel.intelbras_amt_8000_alarm").state == "disarmed"

        panel.drop_connections = 6  # three polls in a row: now it's real
        for _ in range(3):
            await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get("alarm_control_panel.intelbras_amt_8000_alarm").state == "unavailable"
        await hass.config_entries.async_unload(entry.entry_id)


async def test_migration_shifts_partition_unique_ids(hass: HomeAssistant):
    async with FakePanel() as panel:
        prefix = f"amt8000_127.0.0.1_{panel.port}"
        entry = MockConfigEntry(domain=DOMAIN, data=_data(panel.port), version=2, unique_id=prefix)
        entry.add_to_hass(hass)
        registry = er.async_get(hass)
        # What version 2 left behind, renamed by the user after what each showed.
        byte21 = registry.async_get_or_create(
            "alarm_control_panel",
            DOMAIN,
            f"{prefix}_partition_1",
            config_entry=entry,
            suggested_object_id="interna",
        )
        real_p1 = registry.async_get_or_create(
            "alarm_control_panel",
            DOMAIN,
            f"{prefix}_partition_2",
            config_entry=entry,
            suggested_object_id="externa",
        )
        registry.async_update_entity(real_p1.entity_id, name="Partição Externa")

        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert entry.version == 3
        assert registry.async_get(byte21.entity_id) is None
        migrated = registry.async_get(real_p1.entity_id)
        assert migrated.unique_id == f"{prefix}_partition_1"
        assert migrated.name == "Partição Externa"
        assert registry.async_get_entity_id("alarm_control_panel", DOMAIN, f"{prefix}_partition_2")
        await hass.config_entries.async_unload(entry.entry_id)

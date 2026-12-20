"""Base entity for AMT-8000."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_HOST, CONF_PORT, DEFAULT_PORT, DOMAIN
from .coordinator import AMTCoordinator


class AMTEntity(CoordinatorEntity[AMTCoordinator]):
    """An entity of the AMT-8000 panel device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AMTCoordinator, config: dict[str, Any], key: str) -> None:
        super().__init__(coordinator)
        host = config.get(CONF_HOST, "unknown")
        port = config.get(CONF_PORT, DEFAULT_PORT)
        # Unchanged from earlier versions so existing entities keep their IDs.
        self._attr_unique_id = f"amt8000_{host}_{port}_{key}"
        status = coordinator.data
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{host}:{port}")},
            name="Intelbras AMT-8000",
            manufacturer="Intelbras",
            model=status.model if status else "AMT-8000",
            sw_version=status.version if status else None,
        )

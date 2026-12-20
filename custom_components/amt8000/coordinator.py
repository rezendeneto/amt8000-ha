"""Data coordinator for AMT-8000."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import TypeVar

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .isec2 import (
    ALL_PARTITIONS,
    AMTStatus,
    AsyncClient,
    AuthError,
    CommandRefused,
    CommunicationError,
)

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL = timedelta(seconds=15)
# Keep serving the last good status through this many failed polls in a row
# before marking entities unavailable. The panel drops a TCP connect a few
# times a day; without this every drop made all entities flap.
TOLERATED_FAILURES = 2
# Pause before the single retry of a failed session.
RETRY_DELAY = 1.0

T = TypeVar("T")


class AMTCoordinator(DataUpdateCoordinator[AMTStatus]):
    """Polls the panel and serializes every command sent to it."""

    def __init__(self, hass: HomeAssistant, host: str, port: int, password: str) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="AMT-8000",
            update_interval=UPDATE_INTERVAL,
            always_update=False,
        )
        self.host = host
        self.port = port
        self.password = password
        self._failures = 0
        # One session at a time: a poll and a command used to open parallel
        # connections to the panel.
        self._lock = asyncio.Lock()

    async def _session(self, operation: Callable[[AsyncClient], Awaitable[T]]) -> T:
        """Run `operation` in an authenticated session, retrying once on a communication error."""
        async with self._lock:
            for attempt in (1, 2):
                client = AsyncClient(self.host, self.port)
                try:
                    await client.connect()
                    await client.auth(self.password)
                    return await operation(client)
                except CommunicationError as err:
                    if attempt == 2:
                        raise
                    _LOGGER.debug("Session failed (%s); retrying once", err)
                finally:
                    await client.disconnect()
                await asyncio.sleep(RETRY_DELAY)
        raise AssertionError("unreachable")

    async def _async_update_data(self) -> AMTStatus:
        try:
            status = await self._session(lambda client: client.status())
        except AuthError as err:
            raise UpdateFailed(f"Authentication failed: {err}") from err
        except CommunicationError as err:
            self._failures += 1
            if self.data is not None and self._failures <= TOLERATED_FAILURES:
                _LOGGER.debug(
                    "Poll failed (%d/%d tolerated), keeping last status: %s",
                    self._failures,
                    TOLERATED_FAILURES,
                    err,
                )
                return self.data
            raise UpdateFailed(f"Communication error: {err}") from err
        if self._failures:
            _LOGGER.debug("Poll recovered after %d failure(s)", self._failures)
        self._failures = 0
        return status

    async def _command(self, description: str, operation: Callable[[AsyncClient], Awaitable[None]]) -> None:
        """Run a command, refresh state, and surface failures to the caller."""
        try:
            await self._session(operation)
        except CommandRefused as err:
            raise HomeAssistantError(f"AMT-8000 refused to {description}: {err}") from err
        except (CommunicationError, AuthError) as err:
            raise HomeAssistantError(f"Could not {description}: {err}") from err
        finally:
            # Not async_request_refresh(): its debouncer delays a second
            # refresh by 10 s, so back-to-back commands showed stale state.
            await self.async_refresh()

    async def async_set_mode(self, partitions: list[int], stay: bool = False) -> None:
        """Disarm everything, then arm exactly `partitions` (0 or ALL_PARTITIONS = all).

        If any partition refuses, everything is disarmed again so the panel
        never stays half-armed in a state nobody asked for.
        """
        targets = [ALL_PARTITIONS if p in (0, ALL_PARTITIONS) else p for p in partitions]

        async def run(client: AsyncClient) -> None:
            await client.disarm(ALL_PARTITIONS)
            try:
                for partition in targets:
                    await client.arm(partition, stay=stay)
            except (CommandRefused, CommunicationError):
                try:
                    await client.disarm(ALL_PARTITIONS)
                except (CommandRefused, CommunicationError) as err:
                    _LOGGER.error("Could not disarm after a failed arm: %s", err)
                raise

        await self._command(f"arm partitions {partitions}", run)

    async def async_arm_partition(self, partition: int, stay: bool = False) -> None:
        """Arm one partition, leaving the others as they are."""
        await self._command(f"arm partition {partition}", lambda client: client.arm(partition, stay=stay))

    async def async_disarm(self, partition: int = ALL_PARTITIONS) -> None:
        """Disarm one partition, or all of them."""
        what = "all partitions" if partition == ALL_PARTITIONS else f"partition {partition}"
        await self._command(f"disarm {what}", lambda client: client.disarm(partition))

    async def async_trigger_panic(self) -> None:
        """Trigger the panic alarm."""
        await self._command("trigger panic", lambda client: client.panic())

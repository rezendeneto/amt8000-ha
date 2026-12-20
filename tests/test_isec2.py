"""Protocol tests against frames captured from a real AMT-8000."""

from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.amt8000.isec2 import (
    ALL_PARTITIONS,
    AlarmState,
    AsyncClient,
    AuthError,
    BatteryStatus,
    CommandRefused,
    CommunicationError,
    _contact_id_encode,
    make_auth_frame,
    make_frame,
    parse_frame,
    parse_status,
)

from .fake_panel import STATUS_CLEAR, STATUS_MEMORY, FakePanel


def test_frame_round_trip_and_checksum():
    frame = make_frame(0x401E, [1, 1])
    assert frame.hex(" ") == "00 00 8f e0 00 04 40 1e 01 01 ca"
    assert parse_frame(frame) == (0x401E, bytes([1, 1]))
    with pytest.raises(CommunicationError, match="checksum"):
        parse_frame(frame[:-1] + bytes([frame[-1] ^ 0x01]))
    with pytest.raises(CommunicationError, match="length"):
        parse_frame(frame[:-2])


def test_captured_frames_are_valid():
    for frame in (STATUS_MEMORY, STATUS_CLEAR):
        cmd, payload = parse_frame(frame)
        assert cmd == 0x0B4A
        assert len(payload) == 143


def test_contact_id_encoding():
    assert _contact_id_encode("102030") == [1, 0x0A, 2, 0x0A, 3, 0x0A]
    assert _contact_id_encode("1234") == [0x0A, 0x0A, 1, 2, 3, 4]
    assert make_auth_frame("123456")[8:16] == bytes([0x00, 1, 2, 3, 4, 5, 6, 0x10])


def test_status_identity_and_battery():
    status = parse_status(parse_frame(STATUS_CLEAR)[1])
    assert status.model_code == 0x8A
    assert status.model == "AMT-8000 (0x8a)"
    assert status.version == "3.2.51"
    assert status.state == AlarmState.DISARMED
    assert status.battery == BatteryStatus.FULL
    assert status.panel_time == datetime(2026, 12, 20, 16, 55, 23)
    assert not status.siren
    assert not status.tamper


def test_partitions_are_numbered_like_the_arm_command():
    """Byte 21 + N is partition N; byte 21 itself is not a partition."""
    status = parse_status(parse_frame(STATUS_MEMORY)[1])
    assert status.enabled_partitions == [1, 2]
    assert status.partition(1).fired is False
    # Partition 2 holds the memory of an old trigger (byte 23 = 0x98).
    assert status.partition(2).fired is True
    assert status.partition(0) is None
    assert status.partition(17) is None


def test_zones():
    status = parse_status(parse_frame(STATUS_MEMORY)[1])
    enabled = [z.number for z in status.zones if z.enabled]
    assert enabled == list(range(1, 10))
    # Zone 3 is alarm memory ("violated"), not live motion.
    assert status.zone(3).violated is True
    assert status.zone(3).open is False
    assert [z.number for z in status.zones if z.tamper] == [7, 8, 9]
    assert not any(z.low_battery for z in status.zones)
    cleared = parse_status(parse_frame(STATUS_CLEAR)[1])
    assert not any(z.violated for z in cleared.zones)


def test_short_status_raises_instead_of_reporting_disarmed():
    payload = parse_frame(STATUS_CLEAR)[1]
    with pytest.raises(CommunicationError, match="expected 143"):
        parse_status(payload[:135])


async def _session(panel: FakePanel, password: str = "123456") -> AsyncClient:
    client = AsyncClient("127.0.0.1", panel.port, timeout=2)
    await client.connect()
    await client.auth(password)
    return client


async def test_status_over_tcp_with_fragmented_frames():
    async with FakePanel() as panel:
        panel.split_writes = True
        client = await _session(panel)
        try:
            status = await client.status()
        finally:
            await client.disconnect()
    assert status.version == "3.2.51"


async def test_wrong_password():
    async with FakePanel(password="111111") as panel:
        with pytest.raises(AuthError, match="Invalid password"):
            await _session(panel, "123456")


async def test_arm_and_disarm_check_the_reply():
    async with FakePanel() as panel:
        client = await _session(panel)
        try:
            await client.arm(1)
            assert (await client.status()).armed_partitions == [1]
            await client.disarm(1)
            assert (await client.status()).armed_partitions == []
            await client.arm(ALL_PARTITIONS)
            assert (await client.status()).state == AlarmState.ARMED
        finally:
            await client.disconnect()


async def test_refused_arm_raises():
    async with FakePanel() as panel:
        panel.refuse_arm = {2}
        client = await _session(panel)
        try:
            with pytest.raises(CommandRefused, match="refused"):
                await client.arm(2)
        finally:
            await client.disconnect()


async def test_invalid_partition_is_rejected_locally():
    client = AsyncClient("127.0.0.1", 1)
    with pytest.raises(ValueError):
        await client.arm(0)
    with pytest.raises(ValueError):
        await client.disarm(17)


async def test_connect_failure_message_names_the_error():
    async with FakePanel() as panel:
        port = panel.port
    client = AsyncClient("127.0.0.1", port, timeout=1)
    with pytest.raises(CommunicationError, match=r"Cannot connect .*: \w+"):
        await client.connect()

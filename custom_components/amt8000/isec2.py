"""Intelbras AMT-8000 iSec2 (ISECNet v2) protocol client.

Frame layout, both directions:

    dst(2) src(2) length(2) cmd(2) payload(length - 2) checksum(1)

`length` counts the command and the payload. The checksum is the XOR of every
preceding byte, inverted. Offsets below are into the payload of a STATUS reply
(143 bytes) and were checked against a live panel on firmware 3.2.51.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum, StrEnum

_LOGGER = logging.getLogger(__name__)

DST_ID = 0x0000
SRC_ID = 0x8FE0
DEVICE_TYPE = 0x00
SOFTWARE_VERSION = 0x10

TIMEOUT = 5.0
# Commands whose reply format isn't known yet: wait this long for one, but
# don't fail when none arrives.
OPTIONAL_REPLY_TIMEOUT = 1.5

ALL_PARTITIONS = 0xFF
MAX_PARTITIONS = 16
MAX_ZONES = 64
STATUS_PAYLOAD_LEN = 143

HEADER_LEN = 8


class Command(IntEnum):
    """iSec2 commands."""

    AUTH = 0xF0F0
    DISCONNECT = 0xF0F1
    STATUS = 0x0B4A
    PANIC = 0x401A
    ARM_DISARM = 0x401E
    TURN_OFF_SIREN = 0x4019
    CLEAN_FIRING = 0x4013
    BYPASS = 0x401F


class ArmMode(IntEnum):
    """Sub-command of ARM_DISARM."""

    DISARM = 0x00
    ARM = 0x01
    STAY = 0x02


class AlarmState(IntEnum):
    """Global state, bits 5-6 of payload byte 20."""

    DISARMED = 0x00
    PARTIAL = 0x01
    ARMED = 0x03


class BatteryStatus(StrEnum):
    """Main battery status."""

    UNKNOWN = "unknown"
    MISSING = "missing"
    SHORT_CIRCUITED = "short_circuited"
    DEAD = "dead"
    LOW = "low"
    MIDDLE = "middle"
    FULL = "full"

    @property
    def level(self) -> int:
        """Approximate charge percentage."""
        return {BatteryStatus.LOW: 20, BatteryStatus.MIDDLE: 50, BatteryStatus.FULL: 100}.get(self, 0)


# Partition flag bits (payload byte 21 + partition number).
PART_ARMED = 0x01
PART_FIRING = 0x04
PART_FIRED = 0x08
PART_STAY = 0x40
PART_ENABLED = 0x80


@dataclass
class Zone:
    """A zone (sensor)."""

    number: int
    enabled: bool = False
    # Live: the sensor currently detects motion / is open.
    open: bool = False
    # Alarm memory: the zone triggered while armed. The panel clears it on
    # disarm, so it isn't live state (a zone stayed "violated" for 60+ days
    # until the next disarm of its partition).
    violated: bool = False
    bypassed: bool = False
    tamper: bool = False
    low_battery: bool = False


@dataclass
class Partition:
    """A partition, numbered 1-16 as the panel and the ARM command number them."""

    number: int
    enabled: bool = False
    armed: bool = False
    firing: bool = False
    fired: bool = False
    stay: bool = False


@dataclass
class SirenInfo:
    """A wireless siren."""

    number: int
    tamper: bool = False
    low_battery: bool = False


@dataclass
class RepeaterInfo:
    """A wireless repeater."""

    number: int
    tamper: bool = False
    low_battery: bool = False


@dataclass
class AMTStatus:
    """Decoded STATUS reply."""

    model_code: int = 0
    version: str = "0.0.0"
    state: AlarmState = AlarmState.DISARMED
    zones_firing: bool = False
    zones_closed: bool = False
    siren: bool = False
    tamper: bool = False
    battery: BatteryStatus = BatteryStatus.UNKNOWN
    panel_time: datetime | None = None
    partitions: list[Partition] = field(default_factory=list)
    zones: list[Zone] = field(default_factory=list)
    sirens: list[SirenInfo] = field(default_factory=list)
    repeaters: list[RepeaterInfo] = field(default_factory=list)

    @property
    def model(self) -> str:
        """Model name. Code 0x01 is the classic AMT-8000; others are reported raw."""
        return "AMT-8000" if self.model_code == 0x01 else f"AMT-8000 (0x{self.model_code:02x})"

    def partition(self, number: int) -> Partition | None:
        """Return partition `number` (1-16)."""
        if 1 <= number <= len(self.partitions):
            return self.partitions[number - 1]
        return None

    def zone(self, number: int) -> Zone | None:
        """Return zone `number` (1-64)."""
        if 1 <= number <= len(self.zones):
            return self.zones[number - 1]
        return None

    @property
    def armed_partitions(self) -> list[int]:
        """Numbers of the armed partitions."""
        return [p.number for p in self.partitions if p.enabled and p.armed]

    @property
    def enabled_partitions(self) -> list[int]:
        """Numbers of the enabled partitions."""
        return [p.number for p in self.partitions if p.enabled]


class CommunicationError(Exception):
    """The panel could not be reached or replied with something unusable."""


class AuthError(Exception):
    """The panel rejected the authentication."""


class CommandRefused(Exception):
    """The panel refused a command (for arming, usually open zones)."""


def _split_into_octets(n: int) -> bytes:
    return bytes([(n >> 8) & 0xFF, n & 0xFF])


def _merge_octets(buf: bytes | bytearray) -> int:
    return buf[0] * 256 + buf[1]


def _checksum(buf: bytes | bytearray) -> int:
    check = 0
    for b in buf:
        check ^= b
    return (check ^ 0xFF) & 0xFF


def _contact_id_encode(password: str) -> list[int]:
    """Encode a password as ContactID digits (0 is sent as 0x0A)."""
    buf = [(int(char) % 10) or 0x0A for char in password]
    if len(password) == 4:
        buf = [0x0A, 0x0A] + buf
    return buf


def make_frame(cmd: int, data: bytes | list[int] | None = None) -> bytes:
    """Build a request frame."""
    data = list(data or [])
    body = (
        _split_into_octets(DST_ID)
        + _split_into_octets(SRC_ID)
        + _split_into_octets(len(data) + 2)
        + _split_into_octets(cmd)
        + bytes(data)
    )
    return body + bytes([_checksum(body)])


def make_auth_frame(password: str) -> bytes:
    """Build the AUTH request."""
    data = [DEVICE_TYPE, *_contact_id_encode(password), SOFTWARE_VERSION]
    return make_frame(Command.AUTH, data)


def parse_frame(frame: bytes | bytearray) -> tuple[int, bytes]:
    """Validate a complete frame and return (command, payload)."""
    if len(frame) < HEADER_LEN + 1:
        raise CommunicationError(f"Frame too short: {len(frame)} bytes")
    length = _merge_octets(frame[4:6])
    if length < 2 or len(frame) != HEADER_LEN + length - 2 + 1:
        raise CommunicationError(f"Frame length mismatch: header says {length}, got {len(frame)}")
    if _checksum(frame[:-1]) != frame[-1]:
        raise CommunicationError("Frame checksum mismatch")
    return _merge_octets(frame[6:8]), bytes(frame[HEADER_LEN:-1])


def _bits(payload: bytes, start: int, count: int) -> list[bool]:
    """Little-endian bitmap: bit j of byte start+i is item i*8+j."""
    return [bool(payload[start + i] & (1 << j)) for i in range(count) for j in range(8)]


def _bcd(b: int) -> int:
    return (b >> 4) * 10 + (b & 0x0F)


def _panel_time(payload: bytes) -> datetime | None:
    """Panel clock, BCD day-month-year-hour-minute-second at bytes 64-69."""
    try:
        day, month, year, hour, minute, second = (_bcd(b) for b in payload[64:70])
        return datetime(2000 + year, month, day, hour, minute, second)
    except ValueError:
        return None


def _battery(payload: bytes) -> BatteryStatus:
    troubles = payload[71]
    if troubles & (1 << 2):
        return BatteryStatus.SHORT_CIRCUITED
    if troubles & (1 << 3):
        return BatteryStatus.MISSING
    return {
        0x01: BatteryStatus.DEAD,
        0x02: BatteryStatus.LOW,
        0x03: BatteryStatus.MIDDLE,
        0x04: BatteryStatus.FULL,
    }.get(payload[134], BatteryStatus.UNKNOWN)


def parse_status(payload: bytes) -> AMTStatus:
    """Decode a STATUS reply payload.

    Raises CommunicationError on a payload of the wrong size rather than
    returning defaults: a default status reads as "disarmed, all zones
    closed", which is the most dangerous possible wrong answer.
    """
    if len(payload) != STATUS_PAYLOAD_LEN:
        raise CommunicationError(f"Status payload is {len(payload)} bytes, expected {STATUS_PAYLOAD_LEN}")

    state_byte = payload[20]
    try:
        state = AlarmState((state_byte >> 5) & 0x03)
    except ValueError as err:
        raise CommunicationError(f"Unknown alarm state in byte 0x{state_byte:02x}") from err

    # Byte 21 + N is partition N. Byte 21 itself is not a partition: arming
    # partition 1 flips byte 22 on a live panel, and byte 21 never changes.
    partitions = []
    for number in range(1, MAX_PARTITIONS + 1):
        octet = payload[21 + number]
        partitions.append(
            Partition(
                number=number,
                enabled=bool(octet & PART_ENABLED),
                armed=bool(octet & PART_ARMED),
                firing=bool(octet & PART_FIRING),
                fired=bool(octet & PART_FIRED),
                stay=bool(octet & PART_STAY),
            )
        )

    enabled = _bits(payload, 12, 8)
    open_ = _bits(payload, 38, 8)
    violated = _bits(payload, 46, 8)
    bypassed = _bits(payload, 54, 8)
    # Tamper and low-battery maps are only known for the first 56 zones.
    tamper = _bits(payload, 89, 7) + [False] * 8
    low_battery = _bits(payload, 105, 7) + [False] * 8
    zones = [
        Zone(
            number=i + 1,
            enabled=enabled[i],
            open=open_[i],
            violated=violated[i],
            bypassed=bypassed[i],
            tamper=tamper[i],
            low_battery=low_battery[i],
        )
        for i in range(MAX_ZONES)
    ]

    sirens = [
        SirenInfo(
            number=i + 1,
            tamper=bool(payload[99 + i] & 0x01),
            low_battery=bool(payload[115 + i] & 0x01),
        )
        for i in range(2)
    ]
    repeaters = [
        RepeaterInfo(
            number=i + 1,
            tamper=bool(payload[101 + i] & 0x01),
            low_battery=bool(payload[117 + i] & 0x01),
        )
        for i in range(2)
    ]

    return AMTStatus(
        model_code=payload[0],
        version=f"{payload[1]}.{payload[2]}.{payload[3]}",
        state=state,
        zones_firing=bool(state_byte & 0x08),
        zones_closed=bool(state_byte & 0x04),
        siren=bool(state_byte & 0x02),
        tamper=bool(payload[71] & (1 << 1)),
        battery=_battery(payload),
        panel_time=_panel_time(payload),
        partitions=partitions,
        zones=zones,
        sirens=sirens,
        repeaters=repeaters,
    )


def _describe(err: BaseException) -> str:
    """str() of a timeout is empty; always name the exception."""
    return f"{type(err).__name__}: {err}" if str(err) else type(err).__name__


def _is_nack(cmd: int) -> bool:
    return (cmd & 0xFF00) == 0xF000 and cmd not in (Command.AUTH, Command.DISCONNECT)


class AsyncClient:
    """One TCP session with the panel. Not safe for concurrent use; callers serialize."""

    def __init__(self, host: str, port: int, timeout: float = TIMEOUT) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self) -> None:
        """Open the TCP connection."""
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=self.timeout
            )
        except (TimeoutError, OSError) as err:
            raise CommunicationError(f"Cannot connect to {self.host}:{self.port}: {_describe(err)}") from err

    async def close(self) -> None:
        """Close the TCP connection."""
        writer, self._writer, self._reader = self._writer, None, None
        if writer is None:
            return
        try:
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), timeout=self.timeout)
        except (TimeoutError, OSError):
            pass

    async def disconnect(self) -> None:
        """Say goodbye, then close."""
        if self._writer is not None:
            try:
                self._writer.write(make_frame(Command.DISCONNECT))
                await asyncio.wait_for(self._writer.drain(), timeout=self.timeout)
            except (TimeoutError, OSError):
                pass
        await self.close()

    async def _send(self, frame: bytes) -> None:
        if self._writer is None:
            raise CommunicationError("Not connected")
        try:
            self._writer.write(frame)
            await asyncio.wait_for(self._writer.drain(), timeout=self.timeout)
        except (TimeoutError, OSError) as err:
            raise CommunicationError(f"Send failed: {_describe(err)}") from err

    async def _read_frame(self, wait: float) -> tuple[int, bytes]:
        if self._reader is None:
            raise CommunicationError("Not connected")
        try:
            header = await asyncio.wait_for(self._reader.readexactly(HEADER_LEN), wait)
            rest = await asyncio.wait_for(self._reader.readexactly(_merge_octets(header[4:6]) - 2 + 1), wait)
        except asyncio.IncompleteReadError as err:
            raise CommunicationError("Connection closed by the panel") from err
        except (TimeoutError, OSError) as err:
            raise CommunicationError(f"Read failed: {_describe(err)}") from err
        return parse_frame(header + rest)

    async def _request(self, cmd: int, data: list[int] | None = None) -> bytes:
        """Send a command and return the payload of its reply.

        Frames for other commands are skipped. A NACK frame raises
        CommandRefused with the panel's code.
        """
        await self._send(make_frame(cmd, data))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout
        while (left := deadline - loop.time()) > 0:
            reply_cmd, payload = await self._read_frame(left)
            if reply_cmd == cmd:
                return payload
            if _is_nack(reply_cmd):
                code = payload.hex(" ") or "none"
                raise CommandRefused(
                    f"Panel refused command 0x{cmd:04x} (reply 0x{reply_cmd:04x}, code {code})"
                )
            _LOGGER.debug("Skipping unexpected frame 0x%04x: %s", reply_cmd, payload.hex(" "))
        raise CommunicationError(f"No reply to command 0x{cmd:04x}")

    async def _request_optional_reply(self, cmd: int, data: list[int] | None = None) -> None:
        """Send a command whose reply isn't characterized; tolerate silence."""
        saved, self.timeout = self.timeout, OPTIONAL_REPLY_TIMEOUT
        try:
            payload = await self._request(cmd, data)
            _LOGGER.debug("Reply to 0x%04x: %s", cmd, payload.hex(" "))
        except CommunicationError as err:
            if self._reader is None:
                raise
            _LOGGER.debug("No reply to 0x%04x (%s); assuming accepted", cmd, err)
        finally:
            self.timeout = saved

    async def auth(self, password: str) -> None:
        """Authenticate the session."""
        if len(password) not in (4, 6) or not password.isdigit():
            raise AuthError("Password must be 4 or 6 digits")
        await self._send(make_auth_frame(password))
        cmd, payload = await self._read_frame(self.timeout)
        if cmd != Command.AUTH or not payload:
            raise CommunicationError(f"Unexpected auth reply 0x{cmd:04x} {payload.hex(' ')}")
        result = payload[0]
        if result == 0:
            return
        messages = {
            1: "Invalid password",
            2: "Incorrect software version",
            3: "Alarm panel will call back",
            4: "Waiting for user permission",
        }
        raise AuthError(messages.get(result, f"Authentication failed with code {result}"))

    async def status(self) -> AMTStatus:
        """Read the full panel status."""
        return parse_status(await self._request(Command.STATUS))

    async def _arm_disarm(self, partition: int, mode: ArmMode) -> int | None:
        """Send ARM_DISARM and return the partition flags the panel reports back.

        A live panel replies 0x401E with [partition, flags], e.g. `01 91` after
        arming partition 1 and `01 90` after disarming it.
        """
        if partition != ALL_PARTITIONS and not 1 <= partition <= MAX_PARTITIONS:
            raise ValueError(f"Partition must be 1-{MAX_PARTITIONS} or ALL_PARTITIONS")
        payload = await self._request(Command.ARM_DISARM, [partition, mode])
        if len(payload) < 2:
            raise CommunicationError(f"Short ARM_DISARM reply: {payload.hex(' ')}")
        if payload[0] != partition:
            raise CommunicationError(f"ARM_DISARM reply is for partition {payload[0]}, not {partition}")
        return payload[1]

    async def arm(self, partition: int, stay: bool = False) -> None:
        """Arm one partition (1-16) or ALL_PARTITIONS."""
        flags = await self._arm_disarm(partition, ArmMode.STAY if stay else ArmMode.ARM)
        if partition != ALL_PARTITIONS and flags is not None and not flags & PART_ARMED:
            raise CommandRefused(f"Partition {partition} did not arm (flags 0x{flags:02x})")

    async def disarm(self, partition: int = ALL_PARTITIONS) -> None:
        """Disarm one partition (1-16) or ALL_PARTITIONS."""
        flags = await self._arm_disarm(partition, ArmMode.DISARM)
        if partition != ALL_PARTITIONS and flags is not None and flags & PART_ARMED:
            raise CommandRefused(f"Partition {partition} is still armed (flags 0x{flags:02x})")

    async def panic(self, panic_type: int = 0x01) -> None:
        """Trigger a panic alarm."""
        await self._request_optional_reply(Command.PANIC, [panic_type, 0xA5])

    async def turn_off_siren(self, partition: int = ALL_PARTITIONS) -> None:
        """Silence the siren."""
        await self._request_optional_reply(Command.TURN_OFF_SIREN, [partition])

    async def clean_firings(self) -> None:
        """Clear alarm memory."""
        await self._request_optional_reply(Command.CLEAN_FIRING)

    async def bypass_zone(self, zone: int, bypass: bool = True) -> None:
        """Bypass (or restore) zone 1-64."""
        if not 1 <= zone <= MAX_ZONES:
            raise ValueError(f"Zone must be 1-{MAX_ZONES}")
        await self._request_optional_reply(Command.BYPASS, [zone - 1, 0x01 if bypass else 0x00])


async def test_connection(host: str, port: int, password: str) -> AMTStatus:
    """Connect, authenticate and read status once."""
    client = AsyncClient(host, port)
    try:
        await client.connect()
        await client.auth(password)
        return await client.status()
    finally:
        await client.disconnect()

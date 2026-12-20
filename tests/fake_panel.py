"""A fake AMT-8000 on a local TCP port, replaying frames captured from a real panel."""

from __future__ import annotations

import asyncio
from pathlib import Path

from custom_components.amt8000.isec2 import Command, make_frame, parse_frame

PANEL_SRC = 0x8FE0

# STATUS replies captured from a live panel (firmware 3.2.51, model code 0x8a),
# zones 1-9 and partitions 1-2 enabled. MEMORY has zone 3 "violated" and
# partition 2 "fired"; CLEAR is the same panel after a disarm cleared them.
FIXTURES = Path(__file__).parent / "fixtures"
STATUS_MEMORY = bytes.fromhex((FIXTURES / "status_memory.hex").read_text().strip())
STATUS_CLEAR = bytes.fromhex((FIXTURES / "status_clear.hex").read_text().strip())


def reply(cmd: int, payload: bytes = b"") -> bytes:
    """A panel->client frame (the panel addresses replies to our SRC_ID)."""
    frame = bytearray(make_frame(cmd, payload))
    frame[0:4] = bytes([PANEL_SRC >> 8, PANEL_SRC & 0xFF, 0, 0])
    frame[-1] = 0
    check = 0
    for b in frame[:-1]:
        check ^= b
    frame[-1] = (check ^ 0xFF) & 0xFF
    return bytes(frame)


class FakePanel:
    """Serves AUTH, STATUS and ARM_DISARM like the real panel."""

    def __init__(self, password: str = "123456", status: bytes = STATUS_CLEAR) -> None:
        self.password = password
        self.status = status
        self.partition_flags = {n: 0x90 for n in range(1, 17)}
        self.refuse_arm: set[int] = set()
        self.split_writes = False
        self.received: list[tuple[int, bytes]] = []
        self.connections = 0
        self.drop_connections = 0
        self._server: asyncio.Server | None = None
        self.port = 0

    async def __aenter__(self) -> FakePanel:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc) -> None:
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    async def _send(self, writer: asyncio.StreamWriter, frame: bytes) -> None:
        if self.split_writes:
            # Real TCP can deliver a frame in pieces.
            for i in range(0, len(frame), 7):
                writer.write(frame[i : i + 7])
                await writer.drain()
                await asyncio.sleep(0)
        else:
            writer.write(frame)
            await writer.drain()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        if self.drop_connections:
            self.drop_connections -= 1
            writer.close()
            return
        try:
            while True:
                header = await reader.readexactly(8)
                rest = await reader.readexactly(int.from_bytes(header[4:6], "big") - 2 + 1)
                cmd, payload = parse_frame(header + rest)
                self.received.append((cmd, payload))
                if cmd == Command.AUTH:
                    digits = "".join(str(d % 10) for d in payload[1:7])
                    await self._send(
                        writer, reply(Command.AUTH, bytes([0 if digits == self.password else 1]))
                    )
                elif cmd == Command.STATUS:
                    await self._send(writer, self._status_frame())
                elif cmd == Command.ARM_DISARM:
                    await self._send(writer, self._arm(payload[0], payload[1]))
                elif cmd == Command.DISCONNECT:
                    break
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()

    def _arm(self, partition: int, mode: int) -> bytes:
        targets = range(1, 17) if partition == 0xFF else [partition]
        if mode and partition in self.refuse_arm:
            return reply(0xF0FD, bytes([0x01]))
        for n in targets:
            if mode == 0:
                self.partition_flags[n] = self.partition_flags[n] & ~0x09
            else:
                self.partition_flags[n] |= 0x01 | (0x40 if mode == 2 else 0)
        flags = self.partition_flags[targets[0] if partition != 0xFF else 1]
        return reply(Command.ARM_DISARM, bytes([partition, flags]))

    def _status_frame(self) -> bytes:
        _, payload = parse_frame(self.status)
        payload = bytearray(payload)
        armed = []
        for n in (1, 2):
            payload[21 + n] = (payload[21 + n] & ~0x41) | (self.partition_flags[n] & 0x41)
            if payload[21 + n] & 0x01:
                armed.append(n)
        state = 0 if not armed else (3 if armed == [1, 2] else 1)
        payload[20] = (payload[20] & ~0x60) | (state << 5)
        return reply(Command.STATUS, bytes(payload))

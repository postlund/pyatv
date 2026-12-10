"""Unit tests for pyatv.protocols.raop.protocols."""

import asyncio
import plistlib
from typing import Any, Dict, Optional, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from pyatv.protocols.raop.packets import TimingPacket
from pyatv.protocols.raop.protocols import (
    TIMING_REQUEST,
    TIMING_RESPONSE,
    StreamContext,
    TimingServer,
    airplayv2,
)
from pyatv.support.http import HttpResponse

pytestmark = pytest.mark.asyncio

LOCALHOST = "127.0.0.1"


class UdpSink(asyncio.DatagramProtocol):
    """Receive datagrams and hand them over via a queue."""

    def __init__(self) -> None:
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.received: asyncio.Queue = asyncio.Queue()

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr: Tuple[str, int]) -> None:
        self.received.put_nowait((data, addr))

    @property
    def port(self) -> int:
        return self.transport.get_extra_info("socket").getsockname()[1]

    async def next(self) -> Tuple[bytes, Tuple[str, int]]:
        return await asyncio.wait_for(self.received.get(), timeout=5.0)


@pytest_asyncio.fixture(name="timing_server")
async def timing_server_fixture():
    _, server = await asyncio.get_running_loop().create_datagram_endpoint(
        TimingServer, local_addr=(LOCALHOST, 0)
    )
    yield server
    server.close()


@pytest_asyncio.fixture(name="receiver")
async def receiver_fixture():
    _, sink = await asyncio.get_running_loop().create_datagram_endpoint(
        UdpSink, local_addr=(LOCALHOST, 0)
    )
    yield sink
    sink.transport.close()


def timing_packet(packet_type: int, sendtime_sec: int, sendtime_frac: int) -> bytes:
    return TimingPacket.encode(
        0x80, packet_type | 0x80, 7, 0, 0, 0, 0, 0, sendtime_sec, sendtime_frac
    )


async def test_send_timing_request(timing_server, receiver):
    timing_server.send_timing_request((LOCALHOST, receiver.port))

    data, addr = await receiver.next()
    packet = TimingPacket.decode(data)

    assert addr == (LOCALHOST, timing_server.port)
    assert packet.type == TIMING_REQUEST | 0x80
    assert packet.sendtime_sec != 0


async def test_send_timing_request_when_closed(timing_server):
    timing_server.close()
    timing_server.send_timing_request((LOCALHOST, 1234))


async def test_timing_server_responds_to_request(timing_server, receiver):
    receiver.transport.sendto(
        timing_packet(TIMING_REQUEST, 1, 2), (LOCALHOST, timing_server.port)
    )

    data, _ = await receiver.next()
    packet = TimingPacket.decode(data)

    assert packet.type == TIMING_RESPONSE | 0x80
    assert packet.reftime_sec == 1
    assert packet.reftime_frac == 2


async def test_timing_server_ignores_response(timing_server, receiver):
    receiver.transport.sendto(
        timing_packet(TIMING_RESPONSE, 3, 4), (LOCALHOST, timing_server.port)
    )
    receiver.transport.sendto(
        timing_packet(TIMING_REQUEST, 1, 2), (LOCALHOST, timing_server.port)
    )

    # The response is not answered, so the first packet received is the answer to
    # the request (which carries the request's send time as reference time)
    data, _ = await receiver.next()
    packet = TimingPacket.decode(data)
    assert packet.type == TIMING_RESPONSE | 0x80
    assert (packet.reftime_sec, packet.reftime_frac) == (1, 2)


def setup_response(body: Dict[str, Any]) -> HttpResponse:
    return HttpResponse(
        "RTSP", "1.0", 200, "OK", {}, plistlib.dumps(body, fmt=plistlib.FMT_BINARY)
    )


async def setup_base(timing_server: TimingServer, response_body: Dict[str, Any]):
    rtsp = MagicMock()
    rtsp.connection.remote_ip = LOCALHOST
    rtsp.setup = AsyncMock(return_value=setup_response(response_body))

    protocol = airplayv2.AirPlayV2(StreamContext(), rtsp)
    with (
        patch.object(airplayv2, "verify_connection", AsyncMock()),
        patch.object(
            airplayv2, "setup_channel", AsyncMock(return_value=(MagicMock(), None))
        ),
    ):
        await protocol._setup_base(timing_server)

    return rtsp


async def test_airplayv2_setup_primes_timing_port(timing_server, receiver):
    rtsp = await setup_base(
        timing_server, {"eventPort": 1234, "timingPort": receiver.port}
    )

    assert rtsp.setup.call_args.kwargs["body"]["timingPort"] == timing_server.port

    data, addr = await receiver.next()
    assert addr == (LOCALHOST, timing_server.port)
    assert TimingPacket.decode(data).type == TIMING_REQUEST | 0x80


@pytest.mark.parametrize("timing_port", [None, 0, -1, 70000, "7000", 7000.0])
async def test_airplayv2_setup_without_valid_timing_port(timing_server, timing_port):
    body: Dict[str, Any] = {"eventPort": 1234}
    if timing_port is not None:
        body["timingPort"] = timing_port

    with patch.object(timing_server, "send_timing_request") as send_timing_request:
        await setup_base(timing_server, body)

    send_timing_request.assert_not_called()

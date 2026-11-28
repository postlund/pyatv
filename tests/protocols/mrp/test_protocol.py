"""Unittests for pyatv.protocols.mrp.protocol."""

import asyncio
import logging
from unittest.mock import MagicMock, patch

import pytest
import pytest_asyncio

from pyatv.auth.hap_srp import SRPAuthHandler
from pyatv.conf import ManualService
from pyatv.const import Protocol
from pyatv.protocols.mrp.connection import MrpConnection
from pyatv.protocols.mrp.protocol import (
    HEARTBEAT_INTERVAL,
    HEARTBEAT_RETRIES,
    MrpProtocol,
    ProtocolState,
    heartbeat_loop,
)
from pyatv.settings import InfoSettings

from tests.fake_device import FakeAppleTV
from tests.utils import total_sleep_time, until


@pytest_asyncio.fixture
async def mrp_atv():
    atv = FakeAppleTV(asyncio.get_running_loop())
    atv.add_service(Protocol.MRP)
    await atv.start()
    yield atv
    await atv.stop()


@pytest_asyncio.fixture
async def mrp_protocol(mrp_atv):
    port = mrp_atv.get_port(Protocol.MRP)
    service = ManualService("mrp_id", Protocol.MRP, port, {})
    connection = MrpConnection("127.0.0.1", port, asyncio.get_running_loop())
    protocol = MrpProtocol(connection, SRPAuthHandler(), service, InfoSettings())
    yield protocol
    protocol.stop()


@pytest.mark.asyncio
@pytest.mark.use_heartbeat
async def test_heartbeat_loop(mrp_atv, mrp_protocol):
    await mrp_protocol.start()
    mrp_protocol.enable_heartbeat()

    mrp_state = mrp_atv.get_state(Protocol.MRP)
    await until(lambda: mrp_state.heartbeat_count >= 3)


@pytest.mark.asyncio
async def test_heartbeat_fail_closes_connection(stub_sleep):
    protocol = MagicMock()
    protocol.send_and_receive.side_effect = Exception()

    await heartbeat_loop(protocol)
    assert protocol.send_and_receive.call_count == 1 + HEARTBEAT_RETRIES
    assert total_sleep_time() == HEARTBEAT_INTERVAL

    protocol.connection.close.assert_called_once()


MONOTONIC = "pyatv.protocols.mrp.protocol.time.monotonic"


def _messages(caplog):
    """Return the formatted log messages captured so far."""
    return [record.getMessage() for record in caplog.records]


@pytest.mark.asyncio
async def test_stop_logs_time_since_last_message(mrp_atv, mrp_protocol, caplog):
    """Stopping a used connection logs how many seconds ago the last message arrived."""
    caplog.set_level(logging.DEBUG, logger="pyatv.protocols.mrp.protocol")

    with patch(MONOTONIC, return_value=1_000.0):
        await mrp_protocol.start()
    with patch(MONOTONIC, return_value=1_010.0):
        mrp_protocol.stop()

    assert "Last message received from device 10 seconds before closing" in _messages(
        caplog
    )


@pytest.mark.asyncio
async def test_stop_reports_the_age_only_once(mrp_atv, mrp_protocol, caplog):
    """Both connection close paths call stop(); only the first one reports."""
    caplog.set_level(logging.DEBUG, logger="pyatv.protocols.mrp.protocol")

    with patch(MONOTONIC, return_value=1_000.0):
        await mrp_protocol.start()
    with patch(MONOTONIC, return_value=1_010.0):
        # MrpConnection.connection_lost calls stop() on the listener, and
        # closing the protocol calls it again; the second line would say that
        # the last message arrived 0 seconds ago.
        mrp_protocol.stop()
        mrp_protocol.stop()

    assert (
        len([msg for msg in _messages(caplog) if "Last message received" in msg]) == 1
    )


@pytest.mark.asyncio
async def test_stop_without_messages_logs_that(caplog):
    """Stopping a connection that never received anything says so."""
    caplog.set_level(logging.DEBUG, logger="pyatv.protocols.mrp.protocol")

    connection = MagicMock()
    protocol = MrpProtocol(connection, SRPAuthHandler(), MagicMock(), InfoSettings())
    protocol.stop()

    assert "Closing connection without having received any message" in _messages(caplog)


@pytest.mark.asyncio
async def test_restart_does_not_report_the_previous_connection(
    mrp_atv, mrp_protocol, caplog
):
    """A reused protocol object reports the age of the current connection only."""
    caplog.set_level(logging.DEBUG, logger="pyatv.protocols.mrp.protocol")

    with patch(MONOTONIC, return_value=1_000.0):
        await mrp_protocol.start()
    with patch(MONOTONIC, return_value=4_600.0):
        mrp_protocol.stop()

    # The proxy starts the same protocol object again, so the age of the last
    # message from the previous connection must not leak into the new one.
    # pylint: disable-next=protected-access
    mrp_protocol._state = ProtocolState.NOT_CONNECTED
    with patch(MONOTONIC, return_value=10_000.0):
        await mrp_protocol.start()
    with patch(MONOTONIC, return_value=10_005.0):
        mrp_protocol.stop()

    messages = _messages(caplog)
    assert "Last message received from device 3600 seconds before closing" in messages
    assert "Last message received from device 5 seconds before closing" in messages

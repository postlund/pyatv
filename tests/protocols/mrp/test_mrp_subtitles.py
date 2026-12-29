"""Tests for subtitle metadata and MRP commands."""

from plistlib import loads
from unittest.mock import AsyncMock, Mock

import pytest

from pyatv import exceptions
from pyatv.const import FeatureName, FeatureState, Protocol
from pyatv.core.facade import FacadeMetadata
from pyatv.interface import SubtitleTrack
from pyatv.protocols.mrp import MrpFeatures, MrpMetadata, messages
from pyatv.protocols.mrp import player_state as ps
from pyatv.protocols.mrp import protobuf
from pyatv.protocols.mrp.protobuf import CommandInfo_pb2 as commands

pytestmark = pytest.mark.asyncio


@pytest.fixture
def player():
    """Create a player advertising subtitle options and commands."""
    state = ps.PlayerState(
        ps.Client(protobuf.NowPlayingClient()), protobuf.NowPlayingPlayer()
    )
    item = protobuf.ContentItem(identifier="playing-item")
    item.metadata.languageOptionsAvailable = True
    state.items = [item]
    state.supported_commands = [
        protobuf.CommandInfo(command=commands.EnableLanguageOption, enabled=True),
        protobuf.CommandInfo(command=commands.DisableLanguageOption, enabled=True),
    ]
    return state


@pytest.fixture
def manager(player):
    """Provide the current playing item."""
    return Mock(playing=player)


@pytest.fixture
def queue_response():
    """Provide subtitle and audio options in an on-demand queue response."""
    response = messages.create(protobuf.SET_STATE_MESSAGE)
    content = protobuf.extract_inner(response).playbackQueue.contentItems.add(
        identifier="playing-item"
    )
    subtitles = content.availableLanguageOptions.add(allowEmptySelection=True)
    subtitles.languageOptions.add(type=1, identifier="en-main", languageTag="en")
    subtitles.languageOptions.add(
        type=1, identifier="en-sdh", languageTag="en", displayName="English SDH"
    )
    subtitles.languageOptions.add(type=1, languageTag="__AUTO__")
    audio = content.availableLanguageOptions.add()
    audio.languageOptions.add(type=0, identifier="en-audio", languageTag="en")
    content.currentLanguageOptions.add(type=0, identifier="en-audio", languageTag="en")
    content.currentLanguageOptions.add(type=1, identifier="en-main", languageTag="en")
    return response


@pytest.fixture
def protocol(queue_response):
    """Stub MRP reads and writes."""
    return Mock(
        send_and_receive=AsyncMock(
            side_effect=[queue_response, messages.command_result("request")]
        )
    )


@pytest.fixture
def metadata(manager, protocol):
    """Expose the MRP implementation via the public metadata façade."""
    facade = FacadeMetadata()
    facade.register(MrpMetadata(protocol, manager, None, Mock()), Protocol.MRP)
    return facade


async def test_subtitle_state(metadata, protocol):
    result = await metadata.subtitle_state()

    assert result.tracks == (
        SubtitleTrack("en-main", "en", None),
        SubtitleTrack("en-sdh", "en", "English SDH"),
        SubtitleTrack(None, "__AUTO__", None),
    )
    assert result.selected == (SubtitleTrack("en-main", "en", None),)
    assert result.can_select
    assert result.can_disable
    (request,) = protocol.send_and_receive.await_args.args
    assert request.type == protobuf.PLAYBACK_QUEUE_REQUEST_MESSAGE
    assert protobuf.extract_inner(request).includeLanguageOptions


async def test_no_reported_subtitle_selection(metadata, queue_response):
    item = protobuf.extract_inner(queue_response).playbackQueue.contentItems[0]
    del item.currentLanguageOptions[:]

    state = await metadata.subtitle_state()

    assert state.tracks
    assert state.selected == ()


@pytest.mark.parametrize(
    "identifier,command,expected",
    [
        (
            "en-sdh",
            commands.EnableLanguageOption,
            protobuf.LanguageOption(type=1, identifier="en-sdh", languageTag="en"),
        ),
        (None, commands.DisableLanguageOption, protobuf.LanguageOption(type=1)),
    ],
)
async def test_set_subtitle(metadata, protocol, identifier, command, expected):
    await metadata.set_subtitle(identifier)

    assert protocol.send_and_receive.await_count == 2
    (request,) = protocol.send_and_receive.await_args.args
    payload = protobuf.extract_inner(request)
    assert payload.command == command
    archive = loads(payload.options.languageOption)
    assert archive["$archiver"] == "NSKeyedArchiver"
    objects = archive["$objects"]
    root = objects[archive["$top"]["root"].data]
    assert objects[root["$class"].data]["$classname"] == "_MRLanguageOptionProtobuf"
    option = protobuf.LanguageOption.FromString(objects[root["data"].data]["NS.data"])
    assert option == expected


async def test_subtitle_options_unavailable(metadata, protocol, manager, player):
    player.items[0].metadata.languageOptionsAvailable = False

    features = MrpFeatures(Mock(), manager, Mock())
    assert features.get_feature(FeatureName.Subtitles).state == FeatureState.Unavailable
    with pytest.raises(exceptions.NotSupportedError):
        await metadata.subtitle_state()
    protocol.send_and_receive.assert_not_awaited()


async def test_subtitles_feature_available(manager):
    features = MrpFeatures(Mock(), manager, Mock())
    assert features.get_feature(FeatureName.Subtitles).state == FeatureState.Available


async def test_missing_current_item(metadata, protocol):
    protocol.send_and_receive.side_effect = [
        messages.create(protobuf.SET_STATE_MESSAGE)
    ]
    with pytest.raises(exceptions.ProtocolError):
        await metadata.subtitle_state()


async def test_changed_item(metadata, player, protocol, queue_response):
    async def read_then_change(_):
        player.items[0].identifier = "new-item"
        return queue_response

    protocol.send_and_receive.side_effect = read_then_change
    with pytest.raises(exceptions.InvalidStateError):
        await metadata.set_subtitle("en-main")
    protocol.send_and_receive.assert_awaited_once()


@pytest.mark.parametrize("identifier", ["missing", "en-audio", "__AUTO__"])
async def test_reject_unselectable_track(metadata, protocol, identifier):
    with pytest.raises(exceptions.InvalidStateError):
        await metadata.set_subtitle(identifier)
    protocol.send_and_receive.assert_awaited_once()


async def test_reject_unsupported_off(metadata, protocol, queue_response):
    item = protobuf.extract_inner(queue_response).playbackQueue.contentItems[0]
    item.availableLanguageOptions[0].allowEmptySelection = False
    with pytest.raises(exceptions.NotSupportedError):
        await metadata.set_subtitle(None)
    protocol.send_and_receive.assert_awaited_once()


async def test_reject_disabled_command(metadata, protocol, player):
    player.supported_commands[0].enabled = False
    with pytest.raises(exceptions.NotSupportedError):
        await metadata.set_subtitle("en-main")
    protocol.send_and_receive.assert_awaited_once()


async def test_report_command_rejection(metadata, protocol, queue_response):
    response = messages.command_result(
        "request", send_error=protobuf.SendError.NoCommandHandlers
    )
    protocol.send_and_receive.side_effect = [queue_response, response]
    with pytest.raises(exceptions.CommandError):
        await metadata.set_subtitle(None)

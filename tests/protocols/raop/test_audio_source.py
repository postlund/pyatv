"""Unit tests for pyatv.protocols.raop.audio_source."""

import array
import asyncio
import time
from unittest.mock import MagicMock

import pytest

from pyatv.interface import MediaMetadata
from pyatv.protocols.raop.audio_source import AudioSource, InternetSource


@pytest.mark.asyncio
async def test_internet_source_readframes_does_not_block_event_loop():
    def slow_generator():
        time.sleep(0.15)
        yield array.array("h", [1, 2, 3, 4])

    source = InternetSource(
        source=MagicMock(),
        stream_generator=slow_generator(),
        metadata=MediaMetadata(),
        sample_rate=44100,
        channels=2,
        sample_size=2,
    )

    ticks = 0

    async def ticker():
        nonlocal ticks
        for _ in range(3):
            await asyncio.sleep(0.02)
            ticks += 1

    ticker_task = asyncio.create_task(ticker())
    frames = await source.readframes(2)
    await ticker_task

    assert ticks == 3
    assert frames == b"\x00\x01\x00\x02\x00\x03\x00\x04"

    eof_frames = await source.readframes(2)
    assert eof_frames == AudioSource.NO_FRAMES

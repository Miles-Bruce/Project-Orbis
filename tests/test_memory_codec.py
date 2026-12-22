"""M3 step 0: the zstd wrapper (orbis.memory.codec)."""

from __future__ import annotations

import sys

import pytest

from orbis.errors import MemoryCorruption
from orbis.memory import codec

# Made once with backports.zstd on Python 3.13; every Python from 3.11 to 3.14 must read it back.
FIXED_FRAME = bytes.fromhex(
    "28b52ffd207c350100f84f52424953206d656d6f72792073746f7265207465737420766563746f720a0100ab989413"
)
FIXED_TEXT = b"ORBIS memory store test vector\n" * 4


def test_uses_the_standard_library_on_314_and_the_backport_before() -> None:
    expected = "compression.zstd" if sys.version_info >= (3, 14) else "backports.zstd"
    assert codec._zstd.__name__ == expected
    assert codec.ZSTD_VERSION


def test_a_frame_written_elsewhere_reads_back_exactly() -> None:
    assert codec.decompress(FIXED_FRAME, len(FIXED_TEXT)) == FIXED_TEXT


@pytest.mark.parametrize("level", [1, 3, 9, 19])
@pytest.mark.parametrize("data", [b"", b"x", b"hello world " * 5000, bytes(range(256)) * 40])
def test_round_trip(level: int, data: bytes) -> None:
    assert codec.decompress(codec.compress(data, level), len(data)) == data


def test_repetitive_text_gets_smaller() -> None:
    data = b"the agent wrote the report and the verifier checked it\n" * 200
    assert len(codec.compress(data)) < len(data) // 10


def test_dictionary_round_trip_and_helps_small_items() -> None:
    samples = [
        f"note {i}: the agent checked the policy and wrote the summary of run {i}\n".encode() * 3
        for i in range(400)
    ]
    dictionary = codec.train_dictionary(samples, 4096)
    assert 0 < len(dictionary) <= 4096
    assert codec.dictionary_id(dictionary) > 0
    item = b"note 9999: the agent checked the policy and wrote the summary of run 9999\n"
    with_dict = codec.compress(item, dictionary=dictionary)
    assert codec.decompress(with_dict, len(item), dictionary=dictionary) == item
    assert len(with_dict) < len(codec.compress(item))
    with pytest.raises(MemoryCorruption):  # needs its dictionary
        codec.decompress(with_dict, len(item))


def test_a_decompression_bomb_is_stopped_at_the_recorded_size() -> None:
    bomb = codec.compress(bytes(50_000_000))
    assert len(bomb) < 10_000
    with pytest.raises(MemoryCorruption, match="more than its recorded 1000 bytes"):
        codec.decompress(bomb, 1000)


def test_wrong_sizes_cut_frames_extra_bytes_and_junk_are_refused() -> None:
    frame = codec.compress(b"abc" * 1000)
    with pytest.raises(MemoryCorruption, match="not its recorded"):
        codec.decompress(frame, 3001)
    with pytest.raises(MemoryCorruption, match="more than"):
        codec.decompress(frame, 2999)
    with pytest.raises(MemoryCorruption, match="cut off"):
        codec.decompress(frame[:-4], 3000)
    with pytest.raises(MemoryCorruption, match="extra bytes"):
        codec.decompress(frame + frame, 3000)
    with pytest.raises(MemoryCorruption, match="not valid zstd"):
        codec.decompress(b"definitely not zstd", 10)

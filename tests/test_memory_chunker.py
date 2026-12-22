"""M3 step 1: the content-defined chunker (orbis.memory.chunker)."""

from __future__ import annotations

import hashlib
import io

import pytest

from orbis.memory.chunker import (
    ALGORITHM,
    DEFAULT_PARAMS,
    GEAR,
    ChunkerParams,
    cut_points,
    fixed_cut_points,
    iter_chunks,
    iter_stream_chunks,
)

SMALL = ChunkerParams(min_size=256, avg_size=1024, max_size=4096)


def pseudo_random(size: int, label: bytes = b"orbis-test") -> bytes:
    """Deterministic bytes on every platform and Python version (SHA-256 in counter mode)."""
    blocks = (hashlib.sha256(label + i.to_bytes(8, "big")).digest() for i in range((size + 31) // 32))
    return b"".join(blocks)[:size]


def text_like(size: int) -> bytes:
    """Deterministic text with repeated words, closer to what memory will mostly hold."""
    words = [b"agent", b"harness", b"memory", b"trace", b"verifier", b"policy", b"the", b"a", b"of", b"run"]
    seed = pseudo_random(size // 4 + 16, b"words")
    out = bytearray()
    for i, value in enumerate(seed):
        out += words[value % len(words)]
        out += b"\n" if i % 13 == 12 else b" "
        if len(out) >= size:
            break
    return bytes(out[:size])


def digests(chunks: list[bytes]) -> list[str]:
    return [hashlib.sha256(c).hexdigest() for c in chunks]


# --- fixed test vectors: these pin the exact behaviour, so stored pieces stay valid across versions ---


def test_gear_table_is_fixed() -> None:
    assert len(GEAR) == 256 and len(set(GEAR)) == 256
    assert all(0 <= g < 1 << 64 for g in GEAR)
    table = b"".join(g.to_bytes(8, "big") for g in GEAR)
    assert hashlib.sha256(table).hexdigest() == GEAR_TABLE_SHA256


def test_cut_points_match_the_fixed_test_vectors() -> None:
    data = pseudo_random(1 << 20)
    cuts = list(cut_points(data))
    assert cuts[:8] == DEFAULT_VECTOR_FIRST_CUTS
    assert len(cuts) == DEFAULT_VECTOR_COUNT
    assert hashlib.sha256(repr(cuts).encode()).hexdigest() == DEFAULT_VECTOR_SHA256
    small = list(cut_points(text_like(200_000), SMALL))
    assert hashlib.sha256(repr(small).encode()).hexdigest() == SMALL_TEXT_VECTOR_SHA256


def reference_cut_points(data: bytes, params: ChunkerParams) -> list[int]:
    """FastCDC written the plain, slow way, straight from the definition, to check the fast loop against."""
    bits = params.avg_size.bit_length() - 1
    hard = ((1 << (bits + params.normalization)) - 1) << (64 - bits - params.normalization)
    easy = ((1 << (bits - params.normalization)) - 1) << (64 - bits + params.normalization)
    out: list[int] = []
    start = 0
    while start < len(data):
        n = len(data) - start
        if n <= params.min_size:
            start = len(data)
            out.append(start)
            continue
        n = min(n, params.max_size)
        fp, cut = 0, n
        for i in range(params.min_size, n):
            fp = ((fp << 1) + GEAR[data[start + i]]) % (1 << 64)
            if fp & (hard if i < min(n, params.avg_size) else easy) == 0:
                cut = i + 1
                break
        start += cut
        out.append(start)
    return out


@pytest.mark.parametrize("params", [DEFAULT_PARAMS, SMALL, ChunkerParams(64, 128, 256, 0)])
def test_matches_the_plain_reference_implementation(params: ChunkerParams) -> None:
    for data in (pseudo_random(300_000), text_like(150_000), bytes(10_000)):
        assert list(cut_points(data, params)) == reference_cut_points(data, params)


def test_describe_names_the_algorithm_and_sizes() -> None:
    assert DEFAULT_PARAMS.describe() == {
        "algorithm": ALGORITHM,
        "min_size": 2048,
        "avg_size": 8192,
        "max_size": 65536,
        "normalization": 2,
    }


# --- the properties the plan promises ---


@pytest.mark.parametrize("params", [DEFAULT_PARAMS, SMALL, ChunkerParams(64, 128, 256, 0)])
@pytest.mark.parametrize("size", [0, 1, 63, 255, 256, 257, 4096, 100_000, 300_001])
def test_pieces_join_back_exactly_and_respect_the_sizes(params: ChunkerParams, size: int) -> None:
    data = pseudo_random(size)
    chunks = list(iter_chunks(data, params))
    assert b"".join(chunks) == data
    assert all(len(c) <= params.max_size for c in chunks)
    assert all(len(c) >= params.min_size for c in chunks[:-1])  # only the last piece may be short
    assert all(chunks)  # never an empty piece
    ends = list(cut_points(data, params))
    assert ends == sorted(set(ends)) and (ends[-1] == size if size else ends == [])


def test_same_input_gives_the_same_pieces() -> None:
    data = text_like(150_000)
    assert list(cut_points(data, SMALL)) == list(cut_points(bytes(data), SMALL))
    assert list(cut_points(bytearray(data), SMALL)) == list(cut_points(data, SMALL))
    assert list(cut_points(memoryview(data), SMALL)) == list(cut_points(data, SMALL))


def test_memoryview_of_another_format_is_read_as_bytes() -> None:
    import array

    numbers = array.array("I", range(10_000))
    raw = numbers.tobytes()
    assert list(iter_chunks(memoryview(numbers), SMALL)) == list(iter_chunks(raw, SMALL))


def test_data_that_never_triggers_a_cut_is_cut_at_max_size() -> None:
    data = bytes(20_000)  # all zeros: the hash settles on one value whose top bits are not zero
    chunks = list(iter_chunks(data, SMALL))
    assert [len(c) for c in chunks] == [4096] * 4 + [20_000 - 4 * 4096]


def test_average_piece_size_is_near_the_target() -> None:
    data = pseudo_random(2_000_000)
    for params in (DEFAULT_PARAMS, SMALL):
        lengths = [len(c) for c in iter_chunks(data, params)]
        mean = sum(lengths) / len(lengths)
        assert 0.7 * params.avg_size <= mean <= 1.6 * params.avg_size, (params, mean)


@pytest.mark.parametrize("where", ["start", "middle"])
def test_an_insertion_changes_only_the_nearby_pieces(where: str) -> None:
    original = text_like(400_000)
    at = 0 if where == "start" else len(original) // 2
    edited = original[:at] + b"one small inserted sentence. " + original[at:]
    before = set(digests(list(iter_chunks(original, SMALL))))
    after = digests(list(iter_chunks(edited, SMALL)))
    new = [d for d in after if d not in before]
    assert len(new) <= 3, f"{len(new)} new pieces out of {len(after)}"
    # Fixed-size pieces, for contrast: an insertion shifts every later piece.
    fixed_before = {hashlib.sha256(original[i : i + 1024]).hexdigest() for i in range(0, len(original), 1024)}
    fixed_after = [hashlib.sha256(edited[i : i + 1024]).hexdigest() for i in range(at, len(edited), 1024)]
    assert sum(d not in fixed_before for d in fixed_after) > 0.9 * len(fixed_after)


def test_a_deletion_changes_only_the_nearby_pieces() -> None:
    original = text_like(400_000)
    edited = original[:200_000] + original[200_500:]
    before = set(digests(list(iter_chunks(original, SMALL))))
    assert sum(d not in before for d in digests(list(iter_chunks(edited, SMALL)))) <= 3


@pytest.mark.parametrize("read_size", [1, 7, 4095, 4096, 4097, 65_536, 1 << 20])
def test_streaming_gives_the_same_pieces_as_in_memory(read_size: int) -> None:
    data = text_like(60_000) if read_size < 100 else pseudo_random(700_000)
    expected = list(iter_chunks(data, SMALL))
    assert list(iter_stream_chunks(io.BytesIO(data), SMALL, read_size=read_size)) == expected
    if read_size >= 100:
        assert list(iter_stream_chunks(io.BytesIO(data), read_size=read_size)) == list(iter_chunks(data))


def test_streaming_an_empty_file_gives_nothing() -> None:
    assert list(iter_stream_chunks(io.BytesIO(b""))) == []


def test_streaming_rejects_a_bad_read_size() -> None:
    with pytest.raises(ValueError, match="read_size"):
        list(iter_stream_chunks(io.BytesIO(b"x"), read_size=0))


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"min_size": 32, "avg_size": 128, "max_size": 256}, "chunk sizes"),
        ({"min_size": 4096, "avg_size": 4096, "max_size": 8192}, "chunk sizes"),
        ({"min_size": 1024, "avg_size": 8192, "max_size": 8192}, "chunk sizes"),
        ({"max_size": (1 << 24) + 1}, "chunk sizes"),
        ({"avg_size": 6000}, "power of two"),
        ({"normalization": 4}, "normalization"),
        ({"normalization": -1}, "normalization"),
        ({"min_size": 2048.0}, "whole number"),
        ({"normalization": True}, "whole number"),
    ],
)
def test_bad_sizes_are_refused(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        ChunkerParams(**kwargs)  # type: ignore[arg-type]


def test_fixed_cut_points() -> None:
    assert list(fixed_cut_points(0, 4)) == []
    assert list(fixed_cut_points(3, 4)) == [3]
    assert list(fixed_cut_points(8, 4)) == [4, 8]
    assert list(fixed_cut_points(10, 4)) == [4, 8, 10]
    with pytest.raises(ValueError):
        list(fixed_cut_points(10, 0))


GEAR_TABLE_SHA256 = "9e94ef405ca203c29083ecc9bf7299b199b9b0fc01a9d581b168f1d01314bb3b"
DEFAULT_VECTOR_FIRST_CUTS = [11698, 26532, 29836, 40551, 50273, 58673, 67244, 74226]
DEFAULT_VECTOR_COUNT = 109
DEFAULT_VECTOR_SHA256 = "0fb24b62440e1b7555cf63ec190b0b0bd003b839898a0a8d18dcf3393d543154"
SMALL_TEXT_VECTOR_SHA256 = "23887951ec863f72849d59bab6791d02f53a8cb7b59835fc549d19aae1907be1"

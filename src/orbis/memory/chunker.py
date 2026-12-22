"""Content-defined chunking for the memory store (M3 step 1, docs/memory-store.md §3).

The chunker cuts bytes into pieces at places chosen by the content itself, so inserting or deleting a few
bytes changes only the pieces next to the edit, and every other piece deduplicates against the old
version. Fixed-size pieces can't do that: one inserted byte shifts every later piece.

The method is FastCDC (Xia et al., USENIX ATC 2016), written in plain Python (owner decision 6, D-020):

- A *gear* rolling hash: ``fp = (fp << 1) + GEAR[byte]``, kept to 64 bits. Each bit of ``fp`` depends on
  the bytes before it, and the top bit on the last 64 bytes.
- A piece ends after a byte where the top bits of ``fp`` selected by a mask are all zero. With ``b`` mask
  bits that happens on average once every ``2**b`` bytes.
- **Cut-point skipping:** no cut before ``min_size``, so the first ``min_size`` bytes of each piece are not
  hashed at all; a cut is forced at ``max_size``.
- **Normalized chunking:** before ``avg_size`` the mask has more bits (cutting is harder), after it fewer
  (cutting is easier), so piece sizes cluster around ``avg_size``.

Everything here is deterministic and the same on every platform: the gear table comes from SHA-256 of a
fixed label, and fixed test vectors in the test suite pin the exact cut points. If the algorithm ever
changes, ``ALGORITHM`` changes too, and manifests record which one made their pieces.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO

ALGORITHM = "fastcdc-gear64-v1"
_MASK64 = (1 << 64) - 1
# 256 pseudo-random 64-bit values: the first 8 bytes of SHA-256("orbis-fastcdc-gear-v1" + one byte).
GEAR: tuple[int, ...] = tuple(
    int.from_bytes(hashlib.sha256(b"orbis-fastcdc-gear-v1" + bytes([i])).digest()[:8], "big")
    for i in range(256)
)

# The hash only "sees" the last 64 bytes, so a piece shorter than that would have too little content to
# cut on; a piece longer than this would make a single read or decompression needlessly large.
MIN_ALLOWED = 64
MAX_ALLOWED = 1 << 24  # 16 MiB

Buffer = bytes | bytearray | memoryview


def _top_bits_mask(bits: int) -> int:
    return ((1 << bits) - 1) << (64 - bits)


@dataclass(frozen=True)
class ChunkerParams:
    """Piece sizes in bytes. ``avg_size`` must be a power of two; ``normalization`` is 0 to 3."""

    min_size: int = 2 * 1024
    avg_size: int = 8 * 1024
    max_size: int = 64 * 1024
    normalization: int = 2

    def __post_init__(self) -> None:
        for name in ("min_size", "avg_size", "max_size", "normalization"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"{name} must be a whole number, got {value!r}")
        if not MIN_ALLOWED <= self.min_size < self.avg_size < self.max_size <= MAX_ALLOWED:
            raise ValueError(
                f"chunk sizes must satisfy {MIN_ALLOWED} <= min_size < avg_size < max_size <= {MAX_ALLOWED}, "
                f"got min {self.min_size}, avg {self.avg_size}, max {self.max_size}"
            )
        if self.avg_size & (self.avg_size - 1):
            raise ValueError(f"avg_size must be a power of two, got {self.avg_size}")
        if not 0 <= self.normalization <= 3:
            raise ValueError(f"normalization must be 0 to 3, got {self.normalization}")

    @property
    def bits(self) -> int:
        return self.avg_size.bit_length() - 1

    @property
    def mask_small(self) -> int:
        """The harder mask, used before ``avg_size``."""
        return _top_bits_mask(self.bits + self.normalization)

    @property
    def mask_large(self) -> int:
        """The easier mask, used from ``avg_size`` on."""
        return _top_bits_mask(self.bits - self.normalization)

    def describe(self) -> dict[str, Any]:
        """What a manifest records, so the pieces can be explained (and re-made) later."""
        return {
            "algorithm": ALGORITHM,
            "min_size": self.min_size,
            "avg_size": self.avg_size,
            "max_size": self.max_size,
            "normalization": self.normalization,
        }


DEFAULT_PARAMS = ChunkerParams()


def _cut(data: Buffer, start: int, end: int, params: ChunkerParams) -> int:
    """The end offset of the piece that starts at ``start``, looking no further than ``end``."""
    available = end - start
    if available <= params.min_size:
        return end
    limit = start + min(available, params.max_size)
    normal = start + min(available, params.avg_size)
    gear, mask64 = GEAR, _MASK64
    fp = 0
    position = start + params.min_size
    # Two plain loops, one per mask: iterating over a slice is the fastest byte loop in pure Python.
    mask = params.mask_small
    for byte in data[position:normal]:
        position += 1
        fp = ((fp << 1) + gear[byte]) & mask64
        if not fp & mask:
            return position
    mask = params.mask_large
    for byte in data[position:limit]:
        position += 1
        fp = ((fp << 1) + gear[byte]) & mask64
        if not fp & mask:
            return position
    return limit


def _as_buffer(data: Buffer) -> Buffer:
    if isinstance(data, bytes | bytearray):
        return data
    view = memoryview(data)
    return view if view.format == "B" and view.ndim == 1 else view.cast("B")


def cut_points(data: Buffer, params: ChunkerParams = DEFAULT_PARAMS) -> Iterator[int]:
    """Yield the end offset of each piece, in order. The last one is ``len(data)``; nothing for empty data."""
    buffer = _as_buffer(data)
    start, end = 0, len(buffer)
    while start < end:
        start = _cut(buffer, start, end, params)
        yield start


def iter_chunks(data: Buffer, params: ChunkerParams = DEFAULT_PARAMS) -> Iterator[bytes]:
    """Yield the pieces of ``data`` as bytes. Joined together they are exactly ``data``."""
    buffer = _as_buffer(data)
    start = 0
    for end in cut_points(buffer, params):
        yield bytes(buffer[start:end])
        start = end


def iter_stream_chunks(
    stream: BinaryIO, params: ChunkerParams = DEFAULT_PARAMS, read_size: int = 1 << 20
) -> Iterator[bytes]:
    """Like ``iter_chunks`` for a file opened in binary mode, without reading it all into memory.

    Gives exactly the same pieces as ``iter_chunks`` on the whole content, whatever ``read_size`` is.
    """
    if read_size < 1:
        raise ValueError(f"read_size must be at least 1, got {read_size}")
    buffer = bytearray()
    position = 0
    at_end = False
    while True:
        while not at_end and len(buffer) - position < params.max_size:
            block = stream.read(read_size)
            if not block:
                at_end = True
            else:
                buffer += block
        if position >= len(buffer):
            return
        end = _cut(buffer, position, len(buffer), params)
        yield bytes(buffer[position:end])
        position = end
        if position >= read_size:  # drop what has been handed out, so memory stays bounded
            del buffer[:position]
            position = 0


def fixed_cut_points(length: int, size: int) -> Iterator[int]:
    """Cut points for fixed-size pieces: the baseline the benchmark compares content-defined chunking with."""
    if size < 1:
        raise ValueError(f"size must be at least 1, got {size}")
    yield from range(size, length, size)
    if length:
        yield length


FIXED_ALGORITHM = "fixed-v1"


@dataclass(frozen=True)
class FixedParams:
    """Fixed-size pieces of ``size`` bytes (the last one shorter). Only for comparison: one inserted byte
    shifts every later piece, which is what content-defined chunking avoids."""

    size: int = 8 * 1024

    def __post_init__(self) -> None:
        if not isinstance(self.size, int) or isinstance(self.size, bool):
            raise ValueError(f"size must be a whole number, got {self.size!r}")
        if not MIN_ALLOWED <= self.size <= MAX_ALLOWED:
            raise ValueError(f"size must be {MIN_ALLOWED} to {MAX_ALLOWED}, got {self.size}")

    def describe(self) -> dict[str, Any]:
        return {"algorithm": FIXED_ALGORITHM, "size": self.size}


Chunking = ChunkerParams | FixedParams


def iter_pieces(data: Buffer, params: Chunking = DEFAULT_PARAMS) -> Iterator[bytes]:
    """The pieces of ``data`` under either kind of chunking. Joined together they are exactly ``data``."""
    if isinstance(params, ChunkerParams):
        yield from iter_chunks(data, params)
        return
    buffer = _as_buffer(data)
    start = 0
    for end in fixed_cut_points(len(buffer), params.size):
        yield bytes(buffer[start:end])
        start = end

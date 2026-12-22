"""zstd compression for the memory store (M3 step 0, D-019).

Python 3.14 has zstd in the standard library (``compression.zstd``, PEP 784); on 3.11 to 3.13 the same API
comes from the ``backports.zstd`` package. Both read and write the standard zstd format, so a store made on
one Python version reads on any other.

Decompression is always capped (threat T43): a piece must decompress to exactly the size recorded for it,
in exactly one frame. More output (a "decompression bomb"), less output, a cut-off frame or extra bytes
after the frame all raise ``MemoryCorruption``, and decompression stops one byte past the recorded size, so a
bomb never gets to allocate its full size.
"""

from __future__ import annotations

import sys
from typing import Any

from ..errors import MemoryCorruption

if sys.version_info >= (3, 14):
    from compression import zstd as _zstd
else:
    from backports import zstd as _zstd

ZSTD_VERSION: str = _zstd.zstd_version
DEFAULT_LEVEL = 3
MAX_LEVEL = 22


# Results are given explicit types: on Python 3.14 mypy (which checks as 3.11) can't see the backport, so
# without them its return values would be untyped.


def _dict(dictionary: bytes | None) -> Any:
    return _zstd.ZstdDict(dictionary) if dictionary else None


def compress(data: bytes, level: int = DEFAULT_LEVEL, dictionary: bytes | None = None) -> bytes:
    """One zstd frame holding ``data``. The frame records the original size."""
    frame: bytes = _zstd.compress(data, level=level, zstd_dict=_dict(dictionary))
    return frame


def decompress(data: bytes, raw_len: int, dictionary: bytes | None = None) -> bytes:
    """The original bytes, which must be exactly ``raw_len`` long; anything else is ``MemoryCorruption``."""
    decompressor = _zstd.ZstdDecompressor(zstd_dict=_dict(dictionary))
    try:
        out: bytes = decompressor.decompress(data, max_length=raw_len + 1)
    except _zstd.ZstdError as exc:
        raise MemoryCorruption(f"a stored piece is not valid zstd data ({exc})") from None
    if len(out) > raw_len:
        raise MemoryCorruption(f"a stored piece decompresses to more than its recorded {raw_len} bytes")
    if not decompressor.eof:
        raise MemoryCorruption("a stored piece is cut off (its zstd frame does not end)")
    if decompressor.unused_data:
        raise MemoryCorruption("a stored piece has extra bytes after its zstd frame")
    if len(out) != raw_len:
        raise MemoryCorruption(f"a stored piece decompresses to {len(out)} bytes, not its recorded {raw_len}")
    return out


def train_dictionary(samples: list[bytes], size: int) -> bytes:
    """A zstd dictionary of at most ``size`` bytes, trained on ``samples`` (used by the benchmark sweep)."""
    content: bytes = _zstd.train_dict(samples, size).dict_content
    return content


def dictionary_id(dictionary: bytes) -> int:
    """The ID zstd writes into frames compressed with this dictionary."""
    dict_id: int = _zstd.ZstdDict(dictionary).dict_id
    return dict_id

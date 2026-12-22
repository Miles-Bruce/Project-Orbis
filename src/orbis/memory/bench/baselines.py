"""What the store is compared with (docs/milestone-3.md, "Baselines"). Every number is a size in bytes."""

from __future__ import annotations

import gzip
import io
import sys
import tarfile
from pathlib import Path
from typing import Any

from .corpora import CORPUS_TAG, Corpus, git

if sys.version_info >= (3, 14):
    from compression import zstd as _zstd
else:
    from backports import zstd as _zstd

LONG_WINDOW_LOG = 27  # 128 MiB: long-distance matching sees repeats that far apart

DESCRIPTIONS = {
    "raw": "The input as it is",
    "gzip-per-file": "Each item gzipped on its own (level 6)",
    "zstd3-per-file": "Each item compressed with zstd level 3 on its own",
    "zstd19-per-file": "Each item compressed with zstd level 19 on its own",
    "tar-gzip": "One tar archive of every item, gzipped (level 6)",
    "tar-zstd3": "One tar archive of every item, zstd level 3",
    "tar-zstd19": "One tar archive of every item, zstd level 19",
    "tar-zstd19-long": "One tar archive, zstd level 19 with long-distance matching (128 MiB window)",
    "git-pack": f"git's own packed size of the commits up to {CORPUS_TAG} (git pack-objects, defaults)",
}


def _zstd_bytes(data: bytes, level: int) -> int:
    return len(_zstd.compress(data, level=level))


def _zstd_long_bytes(data: bytes) -> int:
    options: Any = {
        _zstd.CompressionParameter.compression_level: 19,
        _zstd.CompressionParameter.enable_long_distance_matching: 1,
        _zstd.CompressionParameter.window_log: LONG_WINDOW_LOG,
    }
    return len(_zstd.compress(data, options=options))


def tar_of(corpus: Corpus) -> bytes:
    """A tar archive of every item and version, in storing order, with fixed metadata."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for index, (name, data) in enumerate(corpus.items):
            info = tarfile.TarInfo(f"{index:06d}/{name}")
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def git_pack_bytes(repo: Path, last_commit: str) -> int:
    return len(git(repo, "pack-objects", "--stdout", "--revs", "-q", data=f"{last_commit}\n".encode()))


def baselines(corpus: Corpus, repo: Path | None = None) -> dict[str, int]:
    items = [data for _, data in corpus.items]
    tar = tar_of(corpus)
    out = {
        "raw": corpus.logical_bytes,
        "gzip-per-file": sum(len(gzip.compress(d, compresslevel=6, mtime=0)) for d in items),
        "zstd3-per-file": sum(_zstd_bytes(d, 3) for d in items),
        "zstd19-per-file": sum(_zstd_bytes(d, 19) for d in items),
        "tar-gzip": len(gzip.compress(tar, compresslevel=6, mtime=0)),
        "tar-zstd3": _zstd_bytes(tar, 3),
        "tar-zstd19": _zstd_bytes(tar, 19),
        "tar-zstd19-long": _zstd_long_bytes(tar),
    }
    if corpus.name == "orbis-history" and repo is not None:
        out["git-pack"] = git_pack_bytes(repo, str(corpus.params["last_full"]))
    return out

"""``python -m orbis.memory.bench``: run the memory store benchmark and write the results files."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from .suite import run_suite


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m orbis.memory.bench", description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."), help="this repository's top folder")
    parser.add_argument("--out", type=Path, default=None, help="default: <repo>/evaluations/memory/results")
    parser.add_argument(
        "--machine", default="local", help="a short label for this machine (never the host name is used)"
    )
    parser.add_argument("--smoke", action="store_true", help="tiny corpora and a small sweep (for CI)")
    parser.add_argument("--workers", type=int, default=None, help="parallel workers for the size runs")
    parser.add_argument("--repeats", type=int, default=3, help="runs per timed job (the median is kept)")
    parser.add_argument(
        "--search",
        action="store_true",
        help="run the keyword search questions (evaluations/memory/search-questions.yaml) instead",
    )
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", args.machine):
        parser.error("--machine must be lower-case letters, digits and dashes (up to 40)")
    out = args.out or args.repo / "evaluations" / "memory" / "results"
    if args.search:
        from .search_eval import run

        run(args.repo, out, args.machine)
        return 0
    _json, _md, ok = run_suite(
        args.repo,
        out,
        smoke=args.smoke,
        workers=args.workers,
        repeats=max(1, args.repeats),
        machine=args.machine,
    )
    if not ok:
        print("exact rebuild FAILED for some items; see the report", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

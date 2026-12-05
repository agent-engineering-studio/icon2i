"""The command line: ``icon2i runs``, ``icon2i fetch``, ``icon2i rain LON LAT``, ``icon2i inspect``.

icon2i runs                     the runs MeteoHub keeps, the newest first
icon2i fetch [--folder DIR]     download the newest TOT_PREC, checked, print its path
icon2i rain 15.29 37.08         the rain of every hour of the newest run there, as CSV
icon2i inspect FILE             what a GRIB file holds, checked, as JSON
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import httpx

from icon2i.errors import Icon2iError
from icon2i.grib import ANY, inspect
from icon2i.manifest import Manifest
from icon2i.meteohub import CREDIT, MeteoHub
from icon2i.run import HOUR, Run


def _hub() -> MeteoHub:
    return MeteoHub()


def _time(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise argparse.ArgumentTypeError("a time with its zone, such as 2026-12-02T18:00Z")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="icon2i", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("runs", help="the runs MeteoHub keeps, the newest first")
    fetch = sub.add_parser("fetch", help="download the newest TOT_PREC and print its path")
    fetch.add_argument("--folder", type=Path, help="where to keep it (default: the library's)")
    rain = sub.add_parser("rain", help="the rain of every hour at a point, as CSV")
    rain.add_argument("lon", type=float)
    rain.add_argument("lat", type=float)
    rain.add_argument("--file", type=Path, help="a TOT_PREC file; default: the newest run")
    rain.add_argument("--folder", type=Path, help="where to keep the newest run")
    rain.add_argument("--start", type=_time, help="from this time (default: the start of the run)")
    rain.add_argument("--hours", type=int, default=72, help="how many hours (default 72)")
    rain.add_argument(
        "--unverified",
        action="store_true",
        help="read a file that does not say its times or that it is TOT_PREC",
    )
    look = sub.add_parser("inspect", help="what a GRIB file holds, checked, as JSON")
    look.add_argument("file", type=Path)
    return parser


async def _newest(folder: Path | None) -> Path:
    async with _hub() as hub:
        found = await hub.newest(folder=folder)
    if found is None:
        raise Icon2iError("MeteoHub lists no run with TOT_PREC right now")
    return found


async def _run(args: argparse.Namespace) -> int:
    if args.command == "runs":
        async with _hub() as hub:
            for one in await hub.runs():
                print(f"{one:%Y-%m-%dT%H:%MZ}")
        return 0
    if args.command == "fetch":
        print(await _newest(args.folder))
        return 0
    if args.command == "inspect":
        found = inspect(args.file, ANY).to_dict()
        manifest = Manifest.read(args.file)
        found["manifest"] = manifest.to_dict() if manifest is not None else None
        print(json.dumps(found, indent=2))
        return 0
    run = Run(args.file if args.file else await _newest(args.folder), unverified=args.unverified)
    start = args.start or run.start
    rows = run.hourly([(args.lon, args.lat)], start, start + HOUR * args.hours)
    out = csv.writer(sys.stdout)
    out.writerow(["time", "rain_mm"])
    for time, (mm,) in rows.items():
        out.writerow([f"{time:%Y-%m-%dT%H:%MZ}", "" if mm is None else f"{mm:.2f}"])
    print(f"# run {run.start:%Y-%m-%dT%H}Z · {CREDIT}", file=sys.stderr)
    if run.status != "complete":
        print(f"# partial run: {len(run.missing)} hours missing", file=sys.stderr)
    if not run.verified:
        print("# unverified: times or variable not stated by the file", file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except (Icon2iError, httpx.HTTPError) as exc:
        print(f"icon2i: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

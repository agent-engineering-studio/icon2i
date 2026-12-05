"""Benchmark: the rain of every hour at Limen's nodes, as ``Run.hourly`` gives it.

    uv run python benchmarks/hourly.py FILE [--nodes 1 100 1446 8538] [--hours 72]

FILE is a ``TOT_PREC`` file of ICON-2I (``icon2i fetch`` prints one). The nodes
are random lon/lat points over Italy, seeded, so two runs of the benchmark ask
the same: 1 446 (the FWI nodes of Limen's incident #142) and 8 538 (its flood
grid) are the stress cases. Each count is measured with the batch reader
(``Run.hourly``) and with the reader of 0.1 (``Run.fields`` then
``Field.sample`` for each hour), checked equal, and printed as one row of
Markdown: wall time, CPU time, peak of the memory Python allocates
(tracemalloc, numpy included), bands read and bytes decoded.
"""

from __future__ import annotations

import argparse
import math
import random
import time
import tracemalloc
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import rasterio

from icon2i import Run


def nodes(count: int, seed: int = 850) -> list[tuple[float, float]]:
    """Random lon/lat points in the box of Italy."""
    rng = random.Random(seed)
    return [(rng.uniform(6.6, 18.5), rng.uniform(36.6, 47.1)) for _ in range(count)]


def legacy(run: Run, points: list[tuple[float, float]], start: Any, end: Any) -> Any:
    """The reader of icon2i 0.1: every hour a field, two bands read, then sampled."""
    return {f.time: f.sample(points) for f in run.fields(start, end)}


class Counting:
    """Counts the bands rasterio reads, by wrapping ``DatasetReader.read``."""

    def __init__(self) -> None:
        self.bands = 0
        self._real: Callable[..., Any] = rasterio.io.DatasetReader.read

    def __enter__(self) -> Counting:
        real = self._real

        def read(src: Any, *args: Any, **kwargs: Any) -> Any:
            out = real(src, *args, **kwargs)
            self.bands += 1 if out.ndim == 2 else out.shape[0]
            return out

        rasterio.io.DatasetReader.read = read  # type: ignore[method-assign]
        return self

    def __exit__(self, *exc: object) -> None:
        rasterio.io.DatasetReader.read = self._real  # type: ignore[method-assign]


def measure(call: Callable[[], Any]) -> tuple[Any, float, float, int, int]:
    tracemalloc.start()
    wall, cpu = time.perf_counter(), time.process_time()
    with Counting() as counter:
        out = call()
    wall, cpu = time.perf_counter() - wall, time.process_time() - cpu
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return out, wall, cpu, peak, counter.bands


def same(a: dict[Any, list[float | None]], b: dict[Any, list[float | None]]) -> bool:
    if list(a) != list(b):
        return False
    for x, y in zip(a.values(), b.values(), strict=True):
        for p, q in zip(x, y, strict=True):
            if (p is None) != (q is None) or (p is not None and not math.isclose(p, q)):  # type: ignore[arg-type]
                return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("--nodes", type=int, nargs="+", default=[1, 100, 1446, 8538])
    parser.add_argument("--hours", type=int, default=72)
    args = parser.parse_args()
    run = Run(args.file)
    band_bytes = run.shape[0] * run.shape[1] * 8  # GDAL decodes GRIB to float64
    start, end = run.start, run.start + timedelta(hours=args.hours)
    print(f"{run!r}, {run.shape[0]}x{run.shape[1]}, {args.hours} hours\n")
    print("| nodes | reader | wall s | CPU s | peak MiB | bands read | MiB decoded | equal |")
    print("|---:|---|---:|---:|---:|---:|---:|---|")
    for count in args.nodes:
        points = nodes(count)
        new, *batch = measure(lambda: run.hourly(points, start, end))  # noqa: B023
        old, *before = measure(lambda: legacy(run, points, start, end))  # noqa: B023
        ok = same(new, old)
        for name, (wall, cpu, peak, bands) in (("batch", batch), ("0.1", before)):
            print(
                f"| {count} | {name} | {wall:.2f} | {cpu:.2f} | {peak / 2**20:.1f} "
                f"| {bands} | {bands * band_bytes / 2**20:.0f} | {ok} |"
            )


if __name__ == "__main__":
    main()

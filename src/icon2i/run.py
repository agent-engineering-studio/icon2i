"""One run of ICON-2I on disk: the rain of its hours, as grids and at points.

The ``TOT_PREC`` file of a run holds, one band an hour, the precipitation
since the start of the run (kg/m², which is mm), from the start (0) to the
last hour (72 for ICON-2I). The rain of a window is the difference of two of
its totals: :meth:`Run.rain` for one window, :meth:`Run.fields` for every hour
of a span, :meth:`Run.hourly` for the same at points, with the signature of
``dpc_radar``'s readers (``hourly(points, start, end)``) so the two can be
swapped.

The file is read with rasterio, the GRIB driver of GDAL: no eccodes. What it
holds is read from the file and checked (:func:`icon2i.grib.inspect`): one
run, one time a band, in order, and an accumulation since the start of the
run (template 4.8, process 1). A file that does not say its times is refused,
unless the caller asks for it with ``unverified=True``: then its times are read
from the run in its name, one band an hour, and :attr:`Run.verified` is
``False``.

A run may be partial: the hours it does not hold are not invented
(:attr:`Run.missing`, :attr:`Run.status`).

``None`` means "the run does not say": a time before its start or after its
last hour, a point outside its grid. Never zero, which is "no rain".
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import numpy as np
import rasterio
from affine import Affine
from rasterio.warp import transform as warp_points
from rasterio.windows import Window

from icon2i.errors import Icon2iError
from icon2i.grib import (
    HOUR,
    Band,
    Expected,
    Inventory,
    Status,
    band_from_tags,
    check,
    is_accumulation,
    read_tags,
)

_STAMP = re.compile(r"(\d{10})")
#: How far a total may go down from one hour to the next and still be read as
#: no rain: the packing of the GRIB file rounds. On MeteoHub (run 2026-12-05 12
#: UTC) the step of the packing was at most 2⁻⁷ mm (0.0078) and the largest fall
#: 0.0039 mm. A larger fall is not rounding: that hour is not known (NaN).
TOLERANCE_MM: Final = 0.01
#: The run in the eye of :class:`Run`: ICON-2I's 72 hours, on any grid.
EXPECTED: Final = Expected(shape=None, transform=None)


@dataclass(frozen=True)
class Field:
    """Rain on the grid of the model, in mm.

    ``window`` is the span it fell in, ending at ``time``; ``None`` for the
    total since the start of the run. ``NaN`` is "not known". ``resets`` counts
    the pixels where the total went down by more than rounding: they are NaN.
    """

    start: datetime
    time: datetime
    window: timedelta | None
    data: np.ndarray
    transform: Affine
    crs: Any
    resets: int = 0

    @property
    def lead(self) -> timedelta:
        """How long after the start of the run ``time`` is."""
        return self.time - self.start

    def sample(self, points: list[tuple[float, float]]) -> list[float | None]:
        """The value at each lon/lat point: the pixel it falls in; ``None`` outside or not known."""
        return _sample(self.data, self.transform, self.crs, points)


def pixels(
    shape: tuple[int, int], transform: Affine, crs: Any, points: list[tuple[float, float]]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The row and column of each lon/lat point, and whether it falls in the grid."""
    lons = np.array([p[0] for p in points], dtype="float64")
    lats = np.array([p[1] for p in points], dtype="float64")
    if crs is not None and not crs.is_geographic and len(points):
        xs, ys = warp_points("EPSG:4326", crs, lons.tolist(), lats.tolist())
        lons, lats = np.asarray(xs, dtype="float64"), np.asarray(ys, dtype="float64")
    inv = ~transform
    cols = np.floor(inv.a * lons + inv.b * lats + inv.c)
    rows = np.floor(inv.d * lons + inv.e * lats + inv.f)
    inside = (rows >= 0) & (rows < shape[0]) & (cols >= 0) & (cols < shape[1])
    inside &= np.isfinite(rows) & np.isfinite(cols)
    return (
        np.where(inside, rows, 0).astype("int64"),
        np.where(inside, cols, 0).astype("int64"),
        inside,
    )


def values(found: np.ndarray, inside: np.ndarray) -> list[float | None]:
    """Sampled values as the library answers: ``None`` outside the grid and where not finite."""
    out: list[float | None] = []
    for value, ok in zip(found.tolist(), inside.tolist(), strict=True):
        out.append(float(value) if ok and math.isfinite(value) else None)
    return out


def _sample(
    data: np.ndarray, transform: Affine, crs: Any, points: list[tuple[float, float]]
) -> list[float | None]:
    if not points:
        return []
    rows, cols, inside = pixels(data.shape, transform, crs, points)
    return values(data[rows, cols], inside)


def aware(time: datetime) -> datetime:
    """``time`` if it has its zone; :class:`Icon2iError` if it is naive."""
    if time.tzinfo is None or time.utcoffset() is None:
        raise Icon2iError(f"a time with its zone (UTC), not the naive {time.isoformat()}")
    return time


def difference(after: np.ndarray, before: np.ndarray, tolerance: float) -> tuple[np.ndarray, int]:
    """``after - before`` as rain: a fall within ``tolerance`` is 0, a larger one NaN."""
    rain = after - before
    material = rain < -tolerance
    rain[(rain < 0) & ~material] = 0.0
    rain[material] = np.nan
    return rain, int(material.sum())


class Run:
    """The ``TOT_PREC`` file of one run, read band by band when asked."""

    def __init__(
        self,
        path: Path,
        *,
        unverified: bool = False,
        tolerance_mm: float = TOLERANCE_MM,
        expected: Expected = EXPECTED,
    ) -> None:
        self.path = Path(path)
        if tolerance_mm < 0:
            raise Icon2iError(f"a tolerance is zero or more, not {tolerance_mm}")
        #: How far a total may fall and still be no rain (mm).
        self.tolerance_mm = tolerance_mm
        tags, shape, transform, crs, nodata = read_tags(self.path)
        if not tags:
            raise Icon2iError(f"{self.path.name} holds no band")
        bands = [band_from_tags(k + 1, t) for k, t in enumerate(tags)]
        if all(b is not None for b in bands):
            inventory = check(
                self.path,
                [b for b in bands if b is not None],
                shape,
                transform,
                crs,
                nodata,
                expected,
            )
            self.verified: bool = is_accumulation(inventory)
            if not self.verified and not unverified:
                raise Icon2iError(
                    f"{self.path.name} does not say it is TOT_PREC, the accumulation since "
                    "the start of the run (template 4.8, process 1); Run(path, unverified=True) "
                    "reads it anyway"
                )
        elif unverified:
            inventory = _from_name(self.path, len(tags), shape, transform, crs, nodata, expected)
            self.verified = False
        else:
            raise Icon2iError(
                f"{self.path.name}: a band without its reference or valid time; "
                "Run(path, unverified=True) reads the run from the name, one band an hour"
            )
        #: What the file holds, checked.
        self.inventory: Inventory = inventory
        self.transform: Affine = inventory.transform
        self.crs: Any = inventory.crs
        self.shape: tuple[int, int] = inventory.shape
        #: The start of the run.
        self.start: datetime = inventory.start
        #: The time of each band, in order: the total since the start, at that time.
        self.times: list[datetime] = list(inventory.times)
        self._band = {b.valid: b.index for b in inventory.bands}

    def __repr__(self) -> str:
        return f"Run({self.start:%Y-%m-%dT%H}Z, {len(self.times)} hours, {self.path.name})"

    @property
    def last(self) -> datetime:
        """The last time the run reaches."""
        return self.times[-1]

    @property
    def status(self) -> Status:
        """``complete`` if the file holds every hour of the run, else ``partial``."""
        return self.inventory.status

    @property
    def missing(self) -> list[datetime]:
        """The hours of the run the file does not hold."""
        return [self.start + lead for lead in self.inventory.missing]

    def _total(self, time: datetime) -> np.ndarray | None:
        band = self._band.get(aware(time))
        if band is None:
            return None
        with rasterio.open(self.path) as src:
            data: np.ndarray = src.read(band).astype("float32")
            nodata = src.nodatavals[band - 1]
        if nodata is not None:
            data[data == nodata] = np.nan
        data[~np.isfinite(data)] = np.nan
        return data

    def total(self, time: datetime) -> Field | None:
        """The precipitation from the start of the run to ``time``; ``None`` if not a band of it."""
        data = self._total(time)
        if data is None:
            return None
        return Field(self.start, time, None, data, self.transform, self.crs)

    def rain(self, end: datetime, window: timedelta = HOUR) -> Field | None:
        """The rain of ``(end - window, end]``.

        ``None`` if the run does not hold both ends: before its start, after
        its last hour, an hour the file lacks, or not on a band (whole hours).
        A total that went down by no more than :attr:`tolerance_mm` (the
        rounding of the file) is no rain; one that went down by more is not
        known (NaN) and counted in :attr:`Field.resets`, never read as zero.
        """
        if window <= timedelta(0):
            raise Icon2iError(f"a window is longer than zero, not {window}")
        after, before = self._total(end), self._total(end - window)
        if after is None or before is None:
            return None
        data, resets = difference(after, before, self.tolerance_mm)
        return Field(self.start, end, window, data, self.transform, self.crs, resets)

    def hours(self, start: datetime, end: datetime) -> list[datetime]:
        """The ends of the hours ``(h-1, h]`` in ``(start, end]`` that the run holds whole."""
        start, end = aware(start), aware(end)
        return [t for t in self.times if start < t <= end and (t - HOUR) in self._band]

    def fields(self, start: datetime, end: datetime) -> list[Field]:
        """The rain of every hour ``(h-1, h]`` in ``(start, end]``, oldest first."""
        out = []
        for hour in self.hours(start, end):
            field = self.rain(hour)
            if field is not None:
                out.append(field)
        return out

    def hourly(
        self, points: list[tuple[float, float]], start: datetime, end: datetime
    ) -> dict[datetime, list[float | None]]:
        """Rain of every hour ``(h-1, h]`` in ``(start, end]``, per lon/lat point (mm).

        The same signature as ``dpc_radar``'s ``MergingArchive.hourly``: the
        radar for the hours gone, the model for the hours to come.
        """
        hours = self.hours(start, end)
        if not hours:
            return {}
        totals = self.totals_at(points, sorted({h - HOUR for h in hours} | set(hours)))
        out: dict[datetime, list[float | None]] = {}
        for hour in hours:
            rain, _ = difference(totals[hour], totals[hour - HOUR], self.tolerance_mm)
            out[hour] = [None if math.isnan(v) else v for v in rain.tolist()]
        return out

    def totals_at(
        self, points: list[tuple[float, float]], times: list[datetime]
    ) -> dict[datetime, np.ndarray]:
        """The total since the start at each point, at each of ``times`` (NaN where not known).

        The batch reader behind :meth:`hourly`: the file is opened once, each
        band read once, and only the window that holds the points; no field
        of the whole grid is kept. Memory grows with points by times, not with
        the grid. A point outside the grid is NaN.
        """
        rows, cols, inside = pixels(self.shape, self.transform, self.crs, points)
        return read_points(
            self.path, [self._band[aware(t)] for t in times], times, rows, cols, inside
        )


def read_points(
    path: Path,
    bands: list[int],
    times: list[datetime],
    rows: np.ndarray,
    cols: np.ndarray,
    inside: np.ndarray,
    dtype: str = "float32",
) -> dict[datetime, np.ndarray]:
    """The value of ``bands`` at the pixels ``rows, cols`` (NaN outside and not known).

    Reads, for each band, the window that bounds the pixels inside the grid,
    as :meth:`Run.total` would read the band: ``dtype`` (float32 for the
    rain, float64 for the surface fields), nodata and non-finite values NaN.
    """
    out: dict[datetime, np.ndarray] = {}
    if not inside.any():
        return {t: np.full(len(rows), np.nan, dtype=dtype) for t in times}
    r0, r1 = int(rows[inside].min()), int(rows[inside].max()) + 1
    c0, c1 = int(cols[inside].min()), int(cols[inside].max()) + 1
    window = Window.from_slices((r0, r1), (c0, c1))
    local_r, local_c = np.where(inside, rows - r0, 0), np.where(inside, cols - c0, 0)
    with rasterio.open(path) as src:
        for band, time in zip(bands, times, strict=True):
            data: np.ndarray = src.read(band, window=window).astype(dtype)
            nodata = src.nodatavals[band - 1]
            found = data[local_r, local_c]
            if nodata is not None:
                found[found == nodata] = np.nan
            found[~np.isfinite(found) | ~inside] = np.nan
            out[time] = found
    return out


def _from_name(
    path: Path,
    count: int,
    shape: tuple[int, int],
    transform: Affine,
    crs: Any,
    nodata: float | None,
    expected: Expected,
) -> Inventory:
    start = _start_from_name(path)
    bands = [
        Band(
            index=k + 1,
            reference=start,
            valid=start + HOUR * k,
            parameter=None,
            level="",
            unit="",
            template=None,
        )
        for k in range(count)
    ]
    return check(path, bands, shape, transform, crs, nodata, expected)


def _start_from_name(path: Path) -> datetime:
    found = _STAMP.search(path.name)
    if found is None:
        raise Icon2iError(f"{path.name}: no run time in the file nor in its name (YYYYMMDDHH)")
    return datetime.strptime(found.group(1), "%Y%m%d%H").replace(tzinfo=UTC)


__all__ = [
    "EXPECTED",
    "HOUR",
    "TOLERANCE_MM",
    "Field",
    "Run",
    "aware",
    "difference",
    "pixels",
    "read_points",
]

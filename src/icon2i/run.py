"""One run of ICON-2I on disk: the rain of its hours, as grids and at points.

The ``TOT_PREC`` file of a run holds, one band an hour, the precipitation
since the start of the run (kg/m², which is mm), from the start (0) to the
last hour (72 for ICON-2I). The rain of a window is the difference of two of
its totals: :meth:`Run.rain` for one window, :meth:`Run.fields` for every hour
of a span, :meth:`Run.hourly` for the same at points, with the signature of
``dpc_radar``'s readers (``hourly(points, start, end)``) so the two can be
swapped.

The file is read with rasterio, the GRIB driver of GDAL: no eccodes. The time
of each band is read from the file (``GRIB_REF_TIME``, ``GRIB_VALID_TIME``);
a file without them is read as one band an hour from the run in its name.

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
import rasterio.errors
from affine import Affine
from rasterio.warp import transform as warp_points

from icon2i.errors import Icon2iError

HOUR: Final = timedelta(hours=1)
_STAMP = re.compile(r"(\d{10})")


@dataclass(frozen=True)
class Field:
    """Rain on the grid of the model, in mm.

    ``window`` is the span it fell in, ending at ``time``; ``None`` for the
    total since the start of the run. ``NaN`` is "not known".
    """

    start: datetime
    time: datetime
    window: timedelta | None
    data: np.ndarray
    transform: Affine
    crs: Any

    @property
    def lead(self) -> timedelta:
        """How long after the start of the run ``time`` is."""
        return self.time - self.start

    def sample(self, points: list[tuple[float, float]]) -> list[float | None]:
        """The value at each lon/lat point: the pixel it falls in; ``None`` outside the grid."""
        return _sample(self.data, self.transform, self.crs, points)


def _sample(
    data: np.ndarray, transform: Affine, crs: Any, points: list[tuple[float, float]]
) -> list[float | None]:
    if not points:
        return []
    lons, lats = [p[0] for p in points], [p[1] for p in points]
    if crs is not None and not crs.is_geographic:
        lons, lats = warp_points("EPSG:4326", crs, lons, lats)
    inv = ~transform
    out: list[float | None] = []
    for x, y in zip(lons, lats, strict=True):
        col, row = inv.a * x + inv.b * y + inv.c, inv.d * x + inv.e * y + inv.f
        r, c = math.floor(row), math.floor(col)
        if not (0 <= r < data.shape[0] and 0 <= c < data.shape[1]):
            out.append(None)
            continue
        value = float(data[r, c])
        out.append(None if math.isnan(value) else value)
    return out


def _epoch(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value.split()[0]), UTC)
    except (ValueError, IndexError):
        return None


class Run:
    """The ``TOT_PREC`` file of one run, read band by band when asked."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        try:
            with rasterio.open(self.path) as src:
                tags = [src.tags(b) for b in range(1, src.count + 1)]
                self.transform: Affine = src.transform
                self.crs: Any = src.crs
                self.shape: tuple[int, int] = (src.height, src.width)
        except rasterio.errors.RasterioError as exc:
            raise Icon2iError(f"{self.path.name} is not a readable GRIB file: {exc}") from exc
        if not tags:
            raise Icon2iError(f"{self.path.name} holds no band")
        start = _epoch(tags[0].get("GRIB_REF_TIME"))
        valid = [_epoch(t.get("GRIB_VALID_TIME")) for t in tags]
        if start is None or any(v is None for v in valid):
            start = _start_from_name(self.path)
            valid = [start + HOUR * k for k in range(len(tags))]
        #: The start of the run.
        self.start: datetime = start
        #: The time of each band, in order: the total since the start, at that time.
        self.times: list[datetime] = [v for v in valid if v is not None]
        self._band = {t: k + 1 for k, t in enumerate(self.times)}

    def __repr__(self) -> str:
        return f"Run({self.start:%Y-%m-%dT%H}Z, {len(self.times)} hours, {self.path.name})"

    @property
    def last(self) -> datetime:
        """The last time the run reaches."""
        return self.times[-1]

    def _total(self, time: datetime) -> np.ndarray | None:
        band = self._band.get(time)
        if band is None:
            return None
        with rasterio.open(self.path) as src:
            data: np.ndarray = src.read(band).astype("float32")
            nodata = src.nodatavals[band - 1]
        if nodata is not None:
            data[data == nodata] = np.nan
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
        its last hour, or not on a band (whole hours). A total that went down
        by rounding is read as zero, not as negative rain.
        """
        if window <= timedelta(0):
            raise Icon2iError(f"a window is longer than zero, not {window}")
        after, before = self._total(end), self._total(end - window)
        if after is None or before is None:
            return None
        data = np.clip(after - before, 0.0, None)
        return Field(self.start, end, window, data, self.transform, self.crs)

    def hours(self, start: datetime, end: datetime) -> list[datetime]:
        """The ends of the hours ``(h-1, h]`` in ``(start, end]`` that the run holds."""
        return [t for t in self.times[1:] if start < t <= end]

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
        return {f.time: f.sample(points) for f in self.fields(start, end)}


def _start_from_name(path: Path) -> datetime:
    found = _STAMP.search(path.name)
    if found is None:
        raise Icon2iError(f"{path.name}: no run time in the file nor in its name (YYYYMMDDHH)")
    return datetime.strptime(found.group(1), "%Y%m%d%H").replace(tzinfo=UTC)


__all__ = ["HOUR", "Field", "Run"]

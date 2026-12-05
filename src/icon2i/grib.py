"""What a GRIB file of ICON-2I holds, read from its own tags, and checked.

rasterio (the GRIB driver of GDAL) gives every band its tags: the reference
time of the run (``GRIB_REF_TIME``), the time the band is valid at
(``GRIB_VALID_TIME``), the product definition template
(``GRIB_PDS_PDTN``) and its decoded values
(``GRIB_PDS_TEMPLATE_ASSEMBLED_VALUES``), the discipline, the level. From
them :func:`inspect` builds an :class:`Inventory` and checks that the file is
one run of one variable:

* one reference time for every band, with its zone (UTC);
* one parameter (discipline, category, number) and, for each level, one band
  a time: two bands at the same time and level are a mixed or duplicated file;
* bands in the order of their time, never back;
* one grid (every band of a raster shares it).

What it does not reject but says: the leads the run should hold and does not
(:attr:`Inventory.missing`), so a file is ``complete`` or ``partial``, never
padded with hours it does not have.

The parameter is identified by its numbers, not by GDAL's names: GDAL calls the
precipitation of ICON-2I ``TPRATE`` in ``kg/(m^2*s)`` while the template says an
accumulation since the start of the run (template 4.8, statistical process 1).
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

import rasterio
import rasterio.errors
from affine import Affine

from icon2i.errors import Icon2iError

HOUR: Final = timedelta(hours=1)
#: The grid of ICON-2I on MeteoHub, as GDAL reads it: 761 x 761 points, 0.025° of
#: longitude by 0.02° of latitude, the centre of the first point at 3°E, 48.9°N.
GRID_SHAPE: Final = (761, 761)
GRID_TRANSFORM: Final = Affine(0.025, 0.0, 2.9875, 0.0, -0.02, 48.91)
#: How far ahead ICON-2I runs: 72 hours, one field an hour (73 with the start).
LEADS: Final = 72

#: Seconds of the units of time of GRIB2 code table 4.4.
_UNIT_S: Final = {0: 60, 1: 3600, 2: 86400, 10: 3 * 3600, 11: 6 * 3600, 12: 12 * 3600, 13: 1}
#: Statistical process of code table 4.10 that the precipitation uses.
ACCUMULATION: Final = 1
#: The parameters audited on MeteoHub (run 2026-12-05 12 UTC), by their GRIB2
#: numbers ``(discipline, category, number)``: a downloaded file must say the one
#: of its folder.
PARAMETERS: Final[dict[str, tuple[int, int, int]]] = {
    "TOT_PREC": (0, 1, 52),
    "T_2M": (0, 0, 0),
    "TD_2M": (0, 0, 6),
    "U_10M": (0, 2, 2),
    "V_10M": (0, 2, 3),
    "W_SO": (2, 3, 20),
}
_DISCIPLINE = re.compile(r"^\s*(\d+)")

Status = Literal["complete", "partial"]


@dataclass(frozen=True)
class Band:
    """One band of the file: one time, one level of one parameter."""

    #: Its number in the file, from 1.
    index: int
    reference: datetime
    valid: datetime
    #: ``(discipline, category, number)``: what the band is, in GRIB2 numbers.
    parameter: tuple[int, int, int] | None
    #: The level as GDAL writes it: ``2-HTGL``, ``0-SFC``, ``0.81-2.43-DBLL``.
    level: str
    #: The unit as GDAL gives the values (``C`` for temperatures: GDAL converts K).
    unit: str
    #: The product definition template: 0 an instant, 8 a statistic over an interval.
    template: int | None
    #: For a statistic: the process (1 is an accumulation) and its interval.
    statistic: int | None = None
    interval_start: datetime | None = None

    @property
    def lead(self) -> timedelta:
        """How long after the start of the run the band is valid."""
        return self.valid - self.reference


@dataclass(frozen=True)
class Expected:
    """What a file of ICON-2I should hold; ``None`` is "do not check"."""

    leads: int | None = LEADS
    step: timedelta = HOUR
    shape: tuple[int, int] | None = GRID_SHAPE
    transform: Affine | None = GRID_TRANSFORM


#: No expectation: what the file says, checked only for consistency.
ANY: Final = Expected(leads=None, shape=None, transform=None)


@dataclass(frozen=True)
class Inventory:
    """What a file holds, checked: see the module."""

    path: Path
    bands: tuple[Band, ...]
    start: datetime
    shape: tuple[int, int]
    transform: Affine
    crs: Any
    nodata: float | None
    #: The times of the file, oldest first, one each (several levels share a time).
    times: tuple[datetime, ...]
    #: The levels of the file, in the order of the first time.
    levels: tuple[str, ...]
    #: The leads the expectation asks and the file does not hold.
    missing: tuple[timedelta, ...] = field(default=())

    @property
    def status(self) -> Status:
        """``complete`` when no expected lead is missing."""
        return "partial" if self.missing else "complete"

    @property
    def parameter(self) -> tuple[int, int, int] | None:
        """The one parameter of every band."""
        return self.bands[0].parameter

    @property
    def leads(self) -> list[int]:
        """The leads of the file, in whole hours."""
        return [int((t - self.start) / HOUR) for t in self.times]

    def band(self, time: datetime, level: str | None = None) -> int | None:
        """The number of the band at ``time`` (and ``level``, if several); ``None`` if absent."""
        for b in self.bands:
            if b.valid == time and (level is None or b.level == level):
                return b.index
        return None

    def to_dict(self) -> dict[str, Any]:
        """A plain summary, for a manifest or the command line."""
        return {
            "file": self.path.name,
            "run": self.start.isoformat().replace("+00:00", "Z"),
            "parameter": list(self.parameter) if self.parameter else None,
            "levels": list(self.levels),
            "bands": len(self.bands),
            "leads": self.leads,
            "missing": [int(m / HOUR) for m in self.missing],
            "status": self.status,
            "shape": list(self.shape),
            "transform": list(self.transform)[:6],
            "crs": self.crs.to_string() if self.crs is not None else None,
            "unit": self.bands[0].unit,
        }


def _epoch(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value.split()[0]), UTC)
    except (ValueError, IndexError, OverflowError):
        return None


def _ints(text: str | None) -> list[int]:
    if not text:
        return []
    try:
        return [int(v) for v in text.split()]
    except ValueError:
        return []


def band_from_tags(index: int, tags: dict[str, str]) -> Band | None:
    reference, valid = _epoch(tags.get("GRIB_REF_TIME")), _epoch(tags.get("GRIB_VALID_TIME"))
    if reference is None or valid is None:
        return None
    values = _ints(tags.get("GRIB_PDS_TEMPLATE_ASSEMBLED_VALUES"))
    template = int(tags["GRIB_PDS_PDTN"]) if tags.get("GRIB_PDS_PDTN", "").isdigit() else None
    discipline = _DISCIPLINE.match(tags.get("GRIB_DISCIPLINE", ""))
    parameter = (
        (int(discipline.group(1)), values[0], values[1])
        if discipline is not None and len(values) >= 2
        else None
    )
    statistic: int | None = None
    interval_start: datetime | None = None
    # Template 4.8: after the 15 values of template 4.0, the end of the interval
    # (6), the number of ranges and of missing values (2), then for the range:
    # the process, the increment type, the unit and the length.
    if template == 8 and len(values) >= 27:
        statistic = values[23]
        unit_s = _UNIT_S.get(values[7])
        if unit_s is not None:
            interval_start = reference + timedelta(seconds=values[8] * unit_s)
    return Band(
        index=index,
        reference=reference,
        valid=valid,
        parameter=parameter,
        level=tags.get("GRIB_SHORT_NAME", ""),
        unit=tags.get("GRIB_UNIT", "").strip("[]"),
        template=template,
        statistic=statistic,
        interval_start=interval_start,
    )


def is_accumulation(inventory: Inventory, parameter: str = "TOT_PREC") -> bool:
    """Whether every band is the accumulation of ``parameter`` since the start of the run."""
    return inventory.parameter == PARAMETERS[parameter] and all(
        b.template == 8 and b.statistic == ACCUMULATION and b.interval_start == inventory.start
        for b in inventory.bands
    )


def read_tags(
    path: Path,
) -> tuple[list[dict[str, str]], tuple[int, int], Affine, Any, float | None]:
    """The tags of every band, the shape, the transform, the CRS and the nodata of a file."""
    try:
        with rasterio.open(path) as src:
            tags = [src.tags(b) for b in range(1, src.count + 1)]
            return tags, (src.height, src.width), src.transform, src.crs, src.nodatavals[0]
    except rasterio.errors.RasterioError as exc:
        raise Icon2iError(f"{path.name} is not a readable GRIB file: {exc}") from exc


def _same_grid(a: Affine, b: Affine) -> bool:
    return all(abs(x - y) < 1e-6 for x, y in zip(list(a)[:6], list(b)[:6], strict=True))


def inspect(path: Path, expected: Expected = ANY) -> Inventory:
    """The :class:`Inventory` of a file, checked: :class:`Icon2iError` if it is not one run.

    A band without its times is an error here: :class:`~icon2i.Run` decides
    whether a file without them may be read at all.
    """
    path = Path(path)
    tags, shape, transform, crs, nodata = read_tags(path)
    if not tags:
        raise Icon2iError(f"{path.name} holds no band")
    bands = [band_from_tags(k + 1, t) for k, t in enumerate(tags)]
    if any(b is None for b in bands):
        raise Icon2iError(f"{path.name}: a band without its reference or valid time")
    checked = [b for b in bands if b is not None]
    return check(path, checked, shape, transform, crs, nodata, expected)


def check(
    path: Path,
    bands: list[Band],
    shape: tuple[int, int],
    transform: Affine,
    crs: Any,
    nodata: float | None,
    expected: Expected = ANY,
) -> Inventory:
    """Check bands already read: see :func:`inspect`."""
    name = path.name
    references = {b.reference for b in bands}
    if len(references) != 1:
        runs = ", ".join(sorted(f"{r:%Y%m%d%H}" for r in references))
        raise Icon2iError(f"{name} mixes runs: {runs}")
    start = bands[0].reference
    parameters = {b.parameter for b in bands}
    if len(parameters) != 1:
        raise Icon2iError(f"{name} mixes parameters: {sorted(map(str, parameters))}")
    seen = Counter((b.valid, b.level) for b in bands)
    twice = sorted(k for k, n in seen.items() if n > 1)
    if twice:
        when, _level = twice[0]
        raise Icon2iError(f"{name}: {len(twice)} time(s) twice, the first {when:%Y-%m-%dT%H:%MZ}")
    valid = [b.valid for b in bands]
    if any(b < a for a, b in itertools.pairwise(valid)):
        raise Icon2iError(f"{name}: bands out of the order of their times")
    if any(b.valid < start for b in bands):
        raise Icon2iError(f"{name}: a band before the start of its run")
    if expected.shape is not None and shape != expected.shape:
        raise Icon2iError(f"{name}: a grid of {shape}, not the {expected.shape} of ICON-2I")
    if expected.transform is not None and not _same_grid(transform, expected.transform):
        raise Icon2iError(f"{name}: not the grid of ICON-2I ({tuple(transform)[:6]})")
    times = tuple(dict.fromkeys(valid))
    levels = tuple(dict.fromkeys(b.level for b in bands))
    per_time = Counter(b.valid for b in bands)
    if any(n != len(levels) for n in per_time.values()):
        raise Icon2iError(f"{name}: a time without every level of the file")
    missing: tuple[timedelta, ...] = ()
    if expected.leads is not None:
        want = [expected.step * k for k in range(expected.leads + 1)]
        have = {t - start for t in times}
        missing = tuple(lead for lead in want if lead not in have)
    return Inventory(
        path=path,
        bands=tuple(bands),
        start=start,
        shape=shape,
        transform=transform,
        crs=crs,
        nodata=nodata,
        times=times,
        levels=levels,
        missing=missing,
    )


__all__ = [
    "ACCUMULATION",
    "ANY",
    "GRID_SHAPE",
    "GRID_TRANSFORM",
    "HOUR",
    "LEADS",
    "PARAMETERS",
    "Band",
    "Expected",
    "Inventory",
    "band_from_tags",
    "check",
    "inspect",
    "is_accumulation",
    "read_tags",
]

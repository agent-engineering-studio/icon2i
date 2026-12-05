"""The surface fields of ICON-2I beyond the rain: temperature, dew point, wind, soil moisture.

:class:`~icon2i.Run` reads ``TOT_PREC``, an accumulation, as rain between two
hours. The fields here are *instantaneous*: each band is the value at its
hour, never a difference of two bands. :class:`Surface` reads one file of one
of them, checked (:func:`icon2i.grib.inspect`): the parameter by its GRIB2
numbers, the template 4.0 of an instant, the unit, one run.

Only the variables audited on MeteoHub (run 2026-12-05 12 UTC, checked
against ecCodes, an independent decoder) are read: :data:`SURFACE`. The others
MeteoHub publishes still download (:meth:`~icon2i.MeteoHub.fetch`), but
:class:`Surface` says they are not available (:data:`UNAVAILABLE`) rather than
guess their meaning.

| Variable | What | Unit | Level | Files on MeteoHub |
|---|---|---|---|---|
| ``T_2M`` | air temperature at 2 m | °C | 2 m above ground | one |
| ``TD_2M`` | dew point at 2 m | °C | 2 m above ground | one |
| ``U_10M`` | eastward wind at 10 m | m/s | 10 m above ground | one |
| ``V_10M`` | northward wind at 10 m | m/s | 10 m above ground | one |
| ``W_SO`` | water in a layer of soil | kg/m² (mm) | 8 layers, 0 to 21.87 m | four |

The relative humidity at 2 m is not published at the surface (``RELHUM`` is on
pressure levels): :func:`relative_humidity` derives it from ``T_2M`` and
``TD_2M``. Wind speed and direction come from ``U_10M`` and ``V_10M``
(:func:`wind`). The grid is regular in latitude and longitude, so ``U`` is
towards the east and ``V`` towards the north.

GDAL converts temperatures from K to °C as it reads them (its
``GRIB_NORMALIZE_UNITS``, on by default): the unit of each band says which,
and :class:`Surface` gives °C either way.

``W_SO`` is 0 where there is no soil to hold water (sea, lakes, ice, rock; 46 %
of the grid on the run audited): an exact 0 is "not known", ``None`` at a
point, never "dry".
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

import numpy as np
import rasterio
from affine import Affine

from icon2i.errors import Icon2iError
from icon2i.grib import PARAMETERS, Expected, Inventory, Status, inspect
from icon2i.run import _sample, aware, pixels, read_points

#: The run in the eye of :class:`Surface`: ICON-2I's 72 hours, on any grid.
EXPECTED: Final = Expected(shape=None, transform=None)
#: 0 °C in kelvin.
KELVIN: Final = 273.15


@dataclass(frozen=True)
class Variable:
    """A surface variable of ICON-2I this library reads, as audited on MeteoHub."""

    name: str
    description: str
    #: ``(discipline, category, number)`` of GRIB2.
    parameter: tuple[int, int, int]
    #: The unit of the values :class:`Surface` gives.
    unit: str
    #: The units GDAL may give, as in its tags (``C``, ``K``, ``m/s``).
    accepted: tuple[str, ...]
    #: Where it is: ``2 m above ground``, ``a layer of soil``.
    level: str
    #: The files of a run on MeteoHub, by the level in their name.
    files: tuple[str, ...]
    #: An exact 0 is "not known" (no soil there), not a value.
    zero_is_none: bool = False


SURFACE: Final[dict[str, Variable]] = {
    v.name: v
    for v in (
        Variable(
            "T_2M",
            "air temperature at 2 m",
            PARAMETERS["T_2M"],
            "°C",
            ("C", "K"),
            "2 m above ground",
            ("heightAboveGround-2",),
        ),
        Variable(
            "TD_2M",
            "dew point temperature at 2 m",
            PARAMETERS["TD_2M"],
            "°C",
            ("C", "K"),
            "2 m above ground",
            ("heightAboveGround-2",),
        ),
        Variable(
            "U_10M",
            "wind at 10 m, eastward component",
            PARAMETERS["U_10M"],
            "m/s",
            ("m/s",),
            "10 m above ground",
            ("heightAboveGround-10",),
        ),
        Variable(
            "V_10M",
            "wind at 10 m, northward component",
            PARAMETERS["V_10M"],
            "m/s",
            ("m/s",),
            "10 m above ground",
            ("heightAboveGround-10",),
        ),
        Variable(
            "W_SO",
            "water in a layer of soil (column-integrated soil moisture)",
            PARAMETERS["W_SO"],
            "kg/m²",
            ("kg/(m^2)",),
            "a layer of soil: 0-0.01, 0.01-0.03, 0.03-0.09, 0.09-0.27, 0.27-0.81 m "
            "(one file), 0.81-2.43, 2.43-7.29, 7.29-21.87 m (one file each)",
            (
                "depthBelowLandLayer-0",
                "depthBelowLandLayer-1",
                "depthBelowLandLayer-2",
                "depthBelowLandLayer-7",
            ),
            zero_is_none=True,
        ),
    )
}

#: What MeteoHub publishes, or what is asked of it, that :class:`Surface` does not read, and why.
UNAVAILABLE: Final[dict[str, str]] = {
    "RH_2M": "not published at the surface: relative_humidity(T_2M, TD_2M)",
    "RELHUM": "relative humidity on pressure levels, not at 2 m: not read",
    "QV_2M": "published; not audited by this library",
    "T_SO": "published (soil temperature by depth); not audited by this library",
    "VMAX_10M": "published (gusts, a maximum over an interval); not audited",
    "PS": "published; not audited by this library",
    "PMSL": "published; not audited by this library",
    "TOT_PREC": "an accumulation: read it with icon2i.Run",
}


def variable(name: str) -> Variable:
    """The audited variable ``name``; :class:`Icon2iError` saying why if it is not one."""
    found = SURFACE.get(name)
    if found is not None:
        return found
    why = UNAVAILABLE.get(name, "not a surface variable audited by this library")
    raise Icon2iError(f"{name} is not available: {why}")


def depth_m(level: str) -> tuple[float, float] | None:
    """The top and bottom of a soil layer in metres from its GDAL level ``0.81-2.43-DBLL``."""
    if not level.endswith("-DBLL"):
        return None
    try:
        top, bottom = level.removesuffix("-DBLL").split("-")
        return float(top), float(bottom)
    except ValueError:
        return None


@dataclass(frozen=True)
class SurfaceField:
    """One instantaneous field on the grid of the model, at ``time``. ``NaN`` is "not known"."""

    variable: str
    unit: str
    level: str
    start: datetime
    time: datetime
    data: np.ndarray
    transform: Affine
    crs: Any

    @property
    def lead(self) -> timedelta:
        """How long after the start of the run ``time`` is."""
        return self.time - self.start

    def sample(self, points: list[tuple[float, float]]) -> list[float | None]:
        """The value at each lon/lat point: the pixel it falls in; ``None`` outside or not known."""
        return _sample(self.data, self.transform, self.crs, points)


class Surface:
    """One file of one surface variable of a run: see the module."""

    def __init__(self, path: Path, name: str, *, expected: Expected = EXPECTED) -> None:
        self.path = Path(path)
        #: What is read, as audited.
        self.variable: Variable = variable(name)
        inventory = inspect(self.path, expected)
        if inventory.parameter != self.variable.parameter:
            raise Icon2iError(
                f"{self.path.name} holds {inventory.parameter}, not {name} "
                f"{self.variable.parameter}"
            )
        if any(b.template != 0 for b in inventory.bands):
            raise Icon2iError(f"{self.path.name}: not an instantaneous field (template 4.0)")
        units = {b.unit for b in inventory.bands}
        if len(units) != 1 or not units <= set(self.variable.accepted):
            raise Icon2iError(f"{self.path.name}: unit {sorted(units)}, not {self.variable.unit}")
        self._source_unit = units.pop()
        #: What the file holds, checked.
        self.inventory: Inventory = inventory
        self.start: datetime = inventory.start
        self.times: list[datetime] = list(inventory.times)
        #: The levels of the file: one, or several for the first file of ``W_SO``.
        self.levels: list[str] = list(inventory.levels)
        self.transform: Affine = inventory.transform
        self.crs: Any = inventory.crs
        self.shape: tuple[int, int] = inventory.shape

    def __repr__(self) -> str:
        return (
            f"Surface({self.variable.name}, {self.start:%Y-%m-%dT%H}Z, "
            f"{len(self.times)} hours, {self.path.name})"
        )

    @property
    def unit(self) -> str:
        """The unit of the values given."""
        return self.variable.unit

    @property
    def status(self) -> Status:
        """``complete`` if the file holds every hour of the run, else ``partial``."""
        return self.inventory.status

    @property
    def missing(self) -> list[datetime]:
        """The hours of the run the file does not hold."""
        return [self.start + lead for lead in self.inventory.missing]

    def _level(self, level: str | None) -> str:
        if level is None:
            if len(self.levels) > 1:
                raise Icon2iError(f"{self.path.name} has {len(self.levels)} levels: name one")
            return self.levels[0]
        if level not in self.levels:
            raise Icon2iError(f"{self.path.name} has no level {level!r} ({self.levels})")
        return level

    def field(self, time: datetime, level: str | None = None) -> SurfaceField | None:
        """The field at ``time`` (and ``level``); ``None`` if the file does not hold it."""
        which = self._level(level)
        band = self.inventory.band(aware(time), which)
        if band is None:
            return None
        with rasterio.open(self.path) as src:
            data: np.ndarray = src.read(band).astype("float64")
            nodata = src.nodatavals[band - 1]
        if nodata is not None:
            data[data == nodata] = np.nan
        data[~np.isfinite(data)] = np.nan
        if self.variable.zero_is_none:
            data[data == 0.0] = np.nan
        if self._source_unit == "K":
            data -= KELVIN
        return SurfaceField(
            self.variable.name,
            self.unit,
            which,
            self.start,
            time,
            data.astype("float32"),
            self.transform,
            self.crs,
        )

    def fields(
        self, start: datetime, end: datetime, level: str | None = None
    ) -> list[SurfaceField]:
        """The fields of every hour in ``[start, end]`` the file holds, oldest first."""
        start, end = aware(start), aware(end)
        out = []
        for time in self.times:
            if start <= time <= end:
                found = self.field(time, level)
                if found is not None:
                    out.append(found)
        return out

    def sample(
        self,
        points: list[tuple[float, float]],
        start: datetime,
        end: datetime,
        level: str | None = None,
    ) -> dict[datetime, list[float | None]]:
        """The value at every hour in ``[start, end]``, per lon/lat point, in :attr:`unit`.

        The batch reader of :meth:`icon2i.Run.hourly`: the file opened once,
        each band read once, only the window of the points.
        """
        which = self._level(level)
        start, end = aware(start), aware(end)
        pairs = [(t, self.inventory.band(t, which)) for t in self.times if start <= t <= end]
        times = [t for t, b in pairs if b is not None]
        bands = [b for _, b in pairs if b is not None]
        rows, cols, inside = pixels(self.shape, self.transform, self.crs, points)
        found = read_points(self.path, bands, times, rows, cols, inside, "float64")
        out: dict[datetime, list[float | None]] = {}
        for time in times:
            data = found[time]
            if self.variable.zero_is_none:
                data[data == 0.0] = np.nan
            if self._source_unit == "K":
                data -= KELVIN
            out[time] = [None if math.isnan(v) else float(np.float32(v)) for v in data.tolist()]
        return out


def _together(a: SurfaceField, b: SurfaceField, want: tuple[str, str]) -> None:
    if (a.variable, b.variable) != want:
        raise Icon2iError(f"{want[0]} and {want[1]} are needed, not {a.variable} and {b.variable}")
    if a.start != b.start:
        raise Icon2iError(f"two runs: {a.start:%Y%m%d%H} and {b.start:%Y%m%d%H}")
    if a.time != b.time:
        raise Icon2iError(f"two times: {a.time.isoformat()} and {b.time.isoformat()}")
    if a.data.shape != b.data.shape or a.transform != b.transform:
        raise Icon2iError("two grids")


#: The constants of the Magnus formula over water (Alduchov and Eskridge 1996).
MAGNUS_A: Final = 17.625
MAGNUS_B: Final = 243.04


def humidity(t_c: np.ndarray, td_c: np.ndarray) -> np.ndarray:
    """Relative humidity (%) from temperature and dew point (°C): the Magnus formula.

    ``100 · exp(a·Td/(b+Td)) / exp(a·T/(b+T))`` with a = 17.625, b = 243.04 °C
    (Alduchov and Eskridge 1996, over water), within 0.4 % of the exact
    saturation pressure from -40 to 50 °C. Not clipped: a dew point above the
    temperature, which the packing of the file can give by a hair, is a value
    above 100.
    """
    t = np.asarray(t_c, dtype="float64")
    td = np.asarray(td_c, dtype="float64")
    out: np.ndarray = 100.0 * np.exp(
        MAGNUS_A * td / (MAGNUS_B + td) - MAGNUS_A * t / (MAGNUS_B + t)
    )
    return out


def speed_direction(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Wind speed (m/s) and the direction it blows **from** (degrees clockwise from north).

    The meteorological convention: a wind from the north is 0°, from the east
    90°. With no wind (speed 0) the direction is NaN: there is none.
    """
    u = np.asarray(u, dtype="float64")
    v = np.asarray(v, dtype="float64")
    speed: np.ndarray = np.hypot(u, v)
    direction: np.ndarray = np.mod(np.degrees(np.arctan2(-u, -v)), 360.0)
    direction = np.where(speed > 0, direction, np.nan)
    return speed, direction


def relative_humidity(t: SurfaceField, td: SurfaceField) -> SurfaceField:
    """The relative humidity at 2 m (%) from ``T_2M`` and ``TD_2M`` of one run and hour."""
    _together(t, td, ("T_2M", "TD_2M"))
    data = humidity(t.data, td.data).astype("float32")
    return SurfaceField("RH_2M", "%", t.level, t.start, t.time, data, t.transform, t.crs)


def wind(u: SurfaceField, v: SurfaceField) -> tuple[SurfaceField, SurfaceField]:
    """Wind speed (m/s) and direction (degrees, from) at 10 m from ``U_10M`` and ``V_10M``."""
    _together(u, v, ("U_10M", "V_10M"))
    speed, direction = speed_direction(u.data, v.data)
    return (
        SurfaceField(
            "WIND_10M", "m/s", u.level, u.start, u.time, speed.astype("float32"), u.transform, u.crs
        ),
        SurfaceField(
            "WIND_DIR_10M",
            "°",
            u.level,
            u.start,
            u.time,
            direction.astype("float32"),
            u.transform,
            u.crs,
        ),
    )


__all__ = [
    "EXPECTED",
    "KELVIN",
    "MAGNUS_A",
    "MAGNUS_B",
    "SURFACE",
    "UNAVAILABLE",
    "Surface",
    "SurfaceField",
    "Variable",
    "depth_m",
    "humidity",
    "relative_humidity",
    "speed_direction",
    "variable",
    "wind",
]

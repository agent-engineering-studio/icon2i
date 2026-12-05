from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine

START = datetime(2026, 12, 2, 12, tzinfo=UTC)
#: A small grid in degrees: 10 x 10 pixels of 0.1° from 15°E, 38°N down.
TRANSFORM = Affine(0.1, 0, 15.0, 0, -0.1, 38.0)

#: The tags GDAL gives the bands of ICON-2I on MeteoHub (run 2026-12-05 12 UTC), by
#: variable: discipline, the first values of the template, the level, the unit.
KINDS: dict[str, tuple[str, str, str, str]] = {
    "TOT_PREC": ("0(Meteorological)", "1 52", "0-SFC", "[kg/(m^2*s)]"),
    "T_2M": ("0(Meteorological)", "0 0", "2-HTGL", "[C]"),
    "TD_2M": ("0(Meteorological)", "0 6", "2-HTGL", "[C]"),
    "U_10M": ("0(Meteorological)", "2 2", "10-HTGL", "[m/s]"),
    "V_10M": ("0(Meteorological)", "2 3", "10-HTGL", "[m/s]"),
    "W_SO": ("2(Land_Surface)", "3 20", "0.81-2.43-DBLL", "[kg/(m^2)]"),
}


def grib_tags(
    valid: datetime,
    *,
    kind: str = "TOT_PREC",
    ref: datetime = START,
    level: str | None = None,
    unit: str | None = None,
    since: timedelta | None = None,
) -> dict[str, str]:
    """The tags of one band, as GDAL reads a GRIB file of ICON-2I.

    TOT_PREC is template 4.8 (an accumulation, since the start of the run unless
    ``since`` says otherwise); the others are template 4.0 (an instant).
    """
    discipline, head, default_level, default_unit = KINDS[kind]
    lead_min = int((valid - ref).total_seconds() // 60)
    tags = {
        "GRIB_REF_TIME": f"{int(ref.timestamp())}",
        "GRIB_VALID_TIME": f"{int(valid.timestamp())}",
        "GRIB_DISCIPLINE": discipline,
        "GRIB_SHORT_NAME": level or default_level,
        "GRIB_UNIT": unit or default_unit,
    }
    if kind == "TOT_PREC":
        offset = int((since or timedelta(0)).total_seconds() // 60)
        tags["GRIB_PDS_PDTN"] = "8"
        tags["GRIB_PDS_TEMPLATE_ASSEMBLED_VALUES"] = (
            f"{head} 2 0 62 0 0 0 {offset} 1 0 0 255 -127 -2147483647 "
            f"{valid:%Y %m %d %H} 0 0 1 0 1 2 0 {lead_min - offset} 255 0"
        )
    else:
        tags["GRIB_PDS_PDTN"] = "0"
        tags["GRIB_PDS_TEMPLATE_ASSEMBLED_VALUES"] = (
            f"{head} 2 0 62 0 0 0 {lead_min} 103 0 2 255 -127 -2147483647"
        )
    return tags


def write_run(
    path: Path,
    totals: Sequence[np.ndarray],
    *,
    tags: bool = True,
    leads: Sequence[int] | None = None,
    kind: str = "TOT_PREC",
    ref: datetime = START,
    refs: Sequence[datetime] | None = None,
    levels: Sequence[str] | None = None,
    unit: str | None = None,
    transform: Affine = TRANSFORM,
    extra: dict[str, str] | None = None,
) -> Path:
    """A file as the GDAL GRIB driver reads one of ICON-2I: one band an hour, its tags."""
    hours = list(leads) if leads is not None else list(range(len(totals)))
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=totals[0].shape[1],
        height=totals[0].shape[0],
        count=len(totals),
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        for k, total in enumerate(totals, start=1):
            dst.write(np.asarray(total, dtype="float32"), k)
            if tags:
                one_ref = refs[k - 1] if refs is not None else ref
                band = grib_tags(
                    one_ref + timedelta(hours=hours[k - 1]),
                    kind=kind,
                    ref=one_ref,
                    level=levels[k - 1] if levels is not None else None,
                    unit=unit,
                )
                band.update(extra or {})
                dst.update_tags(k, **band)
    return path


def ramp(hours: int, mm_per_hour: float = 2.0) -> list[np.ndarray]:
    """Totals that grow by ``mm_per_hour`` every hour, everywhere."""
    return [np.full((10, 10), mm_per_hour * k, dtype="float32") for k in range(hours + 1)]

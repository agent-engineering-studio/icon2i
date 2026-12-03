# icon2i

[![ci](https://github.com/agent-engineering-studio/icon2i/actions/workflows/ci.yml/badge.svg)](https://github.com/agent-engineering-studio/icon2i/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/icon2i)](https://pypi.org/project/icon2i/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

The rain of the next hours over Italy from **ICON-2I**, the weather model of
the [Agenzia ItaliaMeteo](https://www.agenziaitaliameteo.it/), read from its
open data on [MeteoHub](https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS/).

ICON-2I is the national model: 2.2 km over Italy, run at 00 and 12 UTC, 72
hours ahead. Its runs are open data, CC BY 4.0, with no key and no account.
This library downloads a run and reads the rain of its hours, as grids or at
points.

```bash
pip install icon2i
```

```python
from datetime import UTC, datetime, timedelta

from icon2i import MeteoHub, Run

async with MeteoHub() as hub:
    file = await hub.newest()  # the newest TOT_PREC, about 80 MB, downloaded once

run = Run(file)
run.start, run.last  # 2026-12-02 12:00 UTC, 2026-12-05 12:00 UTC

hour = run.rain(run.start + timedelta(hours=9))  # the rain of 20:00-21:00 UTC, a grid in mm
hour.sample([(15.29, 37.08)])  # [0.8]  Siracusa

run.hourly([(15.29, 37.08)], run.start, run.start + timedelta(hours=24))
# {13:00: [0.0], 14:00: [0.0], ..., 21:00: [0.8], ...}: hour by hour, mm, per point
```

From the shell:

```bash
icon2i runs                    # the runs MeteoHub keeps, the newest first
icon2i fetch                   # download the newest run, print where it is
icon2i rain 15.29 37.08        # the rain of every hour of the newest run there, as CSV
```

## What it reads

MeteoHub keeps the runs of the last few days, one folder each
(`2026120212/`), and in it one folder a variable with one GRIB2 file holding
every hour of the run. The library reads `TOT_PREC`: the precipitation since
the start of the run, in kg/m², which is mm. The rain of a window is the
difference of two totals:

| Call | Gives |
|---|---|
| `MeteoHub().runs()` | the runs MeteoHub keeps, newest first |
| `MeteoHub().fetch(run)` / `.newest()` | the file of a run on disk, downloaded if missing / of the newest run that has it, keeping two |
| `Run(file).rain(end, window=1 h)` | the rain of `(end - window, end]`, a `Field` in mm |
| `Run(file).total(time)` | the precipitation from the start of the run to `time` |
| `Run(file).fields(start, end)` | the rain of every hour in `(start, end]` |
| `Run(file).hourly(points, start, end)` | the same at lon/lat points: `{hour: [mm or None, ...]}` |
| `Field.sample(points)` | a field at points: the pixel each falls in |

`Run.hourly` has the signature of `dpc_radar`'s readers
(`MergingArchive.hourly(points, start, end)`): the radar for the hours gone,
the model for the hours to come, the same shape.

The file is read with [rasterio](https://rasterio.readthedocs.io/) (the GRIB
driver of GDAL), so no eccodes to install. The time of each band comes from
the file itself (`GRIB_REF_TIME`, `GRIB_VALID_TIME`).

## What it does not do

- **It is a forecast, not a measure.** For the rain that fell, a radar
  ([dpc-radar](https://github.com/agent-engineering-studio/dpc-radar)) or a
  rain gauge ([regional-raingauges](https://github.com/agent-engineering-studio/regional-raingauges)).
- **It is not an alert.** The official alert in Italy is the criticality
  bulletin of the Dipartimento della Protezione Civile and of the Regions.
- **`None` is "the run does not say"**: a time before its start or after its
  last hour, a point outside its grid. Never zero, which is "no rain".
- **It does not read the clock.** "The newest run" is the newest MeteoHub
  lists; "from now" is the caller's.
- **It reads one variable today**, `TOT_PREC`. `MeteoHub.fetch(run, "T_2M")`
  downloads any other, but `Run` only knows precipitation.

## Where the files go

`MeteoHub.fetch` and `newest` write to the folder you pass, else
`$ICON2I_DATA_DIR`, else `$DATA_ROOT/icon2i` (the root shared with
[Limen](https://github.com/agent-engineering-studio/limen) and the other
libraries), else `./data/icon2i`: the rule of
[limen-common](https://github.com/agent-engineering-studio/limen-common). A
file is written through a temporary one and a rename: a crash never leaves
half a file. `newest` keeps the last two runs.

## Credit and licence

The data: **Agenzia ItaliaMeteo, ICON-2I, CC BY 4.0** (`icon2i.CREDIT`).
Credit it wherever they are shown. The code: Apache-2.0.

## Develop

```bash
make check     # ruff, mypy --strict, pytest: the gate CI runs
uv run pytest -m live   # also the test against the real MeteoHub (downloads ~80 MB)
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [CHANGELOG](CHANGELOG.md).

<p align="center">
  <a href="https://github.com/agent-engineering-studio/icon2i/actions/workflows/ci.yml"><img src="https://github.com/agent-engineering-studio/icon2i/actions/workflows/ci.yml/badge.svg" alt="ci"></a>
  <a href="https://pypi.org/project/icon2i/"><img src="https://img.shields.io/pypi/v/icon2i" alt="PyPI"></a>
  <a href="https://agentengineering.it/icon2i/"><img src="https://img.shields.io/badge/docs-site-informational" alt="docs"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-blue" alt="Python 3.12 | 3.13">
  <img src="https://img.shields.io/badge/typing-mypy%20strict-informational" alt="mypy strict">
  <a href="https://github.com/agent-engineering-studio/icon2i/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="Apache-2.0"></a>
</p>

**icon2i** is a small, typed Python library for the rain that **ICON-2I**
forecasts over Italy. ICON-2I is the national weather model of the
[**Agenzia ItaliaMeteo**](https://www.agenziaitaliameteo.it/): it runs twice a
day, at 00 and 12 UTC, on a grid of about 2 km, and looks 72 hours ahead.
Every run is published as open data on
[MeteoHub](https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS/),
free for anyone, with no key and no account. This library downloads a run and
gives you the rain of each of its hours, as a map or at the places you name.

```python
async with MeteoHub() as hub:
    run = Run(await hub.newest())  # the newest run, about 80 MB, downloaded once

run.hourly([(15.29, 37.08)], run.start, run.start + timedelta(hours=24))
# {01:00: [0.0], 02:00: [0.0], ...}  mm, hour by hour, at Siracusa
```

From the shell:

```bash
pip install icon2i
icon2i rain 15.29 37.08 --hours 24   # the next 24 hours of the newest run there, as CSV
```

It is the other half of
[**dpc-radar**](https://github.com/agent-engineering-studio/dpc-radar): the
radar says the rain that **fell**, and for two hours where it is going; the
model says the rain **to come**, up to three days. The two have the same
shape in Python, so a program can read the hours gone from one and the hours
to come from the other.

---

## Contents

- [ICON-2I, in 30 seconds](#icon-2i-in-30-seconds)
- [Why it matters](#why-it-matters)
- [How a weather model forecasts rain, in plain words](#how-a-weather-model-forecasts-rain-in-plain-words)
- [The open data behind it](#the-open-data-behind-it)
- [Who is it for, and what you can build](#who-is-it-for-and-what-you-can-build)
- [Quick start](#quick-start)
- [The hours gone and the hours to come, with dpc-radar](#the-hours-gone-and-the-hours-to-come-with-dpc-radar)
- [The command line](#the-command-line)
- [Where the files go](#where-the-files-go)
- [How it works](#how-it-works)
- [The traps we already fell into](#the-traps-we-already-fell-into)
- [What it does not do](#what-it-does-not-do)
- [API at a glance](#api-at-a-glance)
- [Contributing](#contributing)
- [Data licence and credits](#data-licence-and-credits)

---

## ICON-2I, in 30 seconds

A weather model starts from what the atmosphere is doing now (stations,
balloons, satellites, radars), and computes forward, step by step, how air,
water and heat will move. **ICON** is the model of the German weather
service (DWD); **ICON-2I** is its Italian set-up, run for Italy by the
Agenzia ItaliaMeteo on a grid of about 2.2 km, fine enough to see the
mountains and the valleys that make Italian rain.

```mermaid
flowchart LR
    O["🌍 Observations<br/>stations · balloons · satellites"] --> A["Starting state<br/>00 and 12 UTC"]
    A --> M["ICON-2I<br/>2.2 km over Italy"]
    M --> F["72 hours ahead<br/>one field an hour"]
    F -->|"MeteoHub, open data"| T["TOT_PREC<br/>one GRIB2 file a run"]
    T --> L["icon2i"]
    L --> U["📁 Your program<br/>rain per hour · per place"]
```

What you can do with it, for example:

- know **how much rain is forecast** in a place in the next 6, 12 or 24 hours;
- see **which hour** of tomorrow will be the wettest;
- carry a map of rain **past the two hours** a radar can see ahead;
- feed a flood or landslide model with the rain **to come**, next to the rain measured.

## Why it matters

A radar measures the rain that is falling, and moved along its motion it can
say the next hour or two; after that, the storms that are born later are not
in its picture. A weather model sees those, because it computes the
atmosphere itself, not only the rain already there. It is less sharp than a
measurement: on 10 October 2026 the forecast for Melito di Porto Salvo was
20 mm, and the radar measured 192. The two are not rivals: the measurement
says what is happening, the model says what may come.

The forecast exists, it is public, and it is free. What is missing is the
last step: getting it into a program.

| | Without icon2i | With icon2i |
|---|---|---|
| **Finding the newest run** | browse a folder listing, guess which run is complete | `await hub.newest()` |
| **Reading the file** | install eccodes, learn GRIB2 | `Run(file)`: rasterio, already in your geo stack |
| **The rain of one hour** | find out the field is a total since the start of the run, and subtract | `run.rain(hour)` |
| **Rain at a place** | turn degrees into a pixel of the model's grid | `run.hourly([(lon, lat)], start, end)` |
| **A place or an hour the run does not reach** | often read as zero: «dry» | `None`: «not said» |
| **A run still being written** | a download that fails, or half a file | skipped for the one before; files written whole |
| **Disk** | 80 MB a run, twice a day, forever | the last two runs kept |

## How a weather model forecasts rain, in plain words

### 1. A model computes, it does not measure

It divides the air over Italy into boxes about 2 km wide, stacked in many
layers, and computes, step by step, how wind, temperature and water change in
each. Rain is what falls out of the
boxes. The answer is a **forecast**: the best estimate the physics and the
starting state allow.

### 2. It starts again twice a day

Every run starts from the observations of its hour, 00 or 12 UTC; on
MeteoHub it appears about an hour and three quarters later (01:40-01:50 and
13:40-13:50 UTC in the days we watched). A newer run usually knows
more; the forecast for tomorrow afternoon from this morning's run is better
than the one from yesterday's.

### 3. The further ahead, the less sure

The first hours of a run are close to what will happen; after a day or two
the details drift: a storm in the right valley at the wrong hour, or in the
next valley. Use the totals of several hours rather than one hour at one
pixel, and a newer run rather than an older one.

### 4. Precipitation is kept as a running total

The file does not store "the rain of 14:00-15:00": it stores, for each hour,
the precipitation **since the start of the run**. The rain of an hour is the
difference of two totals; the rain of a day, of two totals 24 hours apart.
icon2i does the subtraction.

## The open data behind it

| | |
|---|---|
| **Who** | Agenzia ItaliaMeteo, the national meteorological agency |
| **Where** | MeteoHub: `https://meteohub.agenziaitaliameteo.it/nwp/ICON-2I_SURFACE_PRESSURE_LEVELS/` |
| **Licence** | CC BY 4.0: credit "Agenzia ItaliaMeteo" |
| **Access** | open, no key, no account |
| **Runs** | 00 and 12 UTC, one folder each: `2026120300/` |
| **Ahead** | 72 hours, one field an hour (73 fields with the start) |
| **Grid** | regular latitude-longitude, 0.025° of longitude by 0.02° of latitude (about 2 km), 761 × 761 points, from 33.7°N to 48.9°N and from 3°E to 22°E; the model itself runs at about 2.2 km |
| **Variables read** | `TOT_PREC`, the precipitation since the start of the run, kg/m² (= mm); `T_2M`, `TD_2M` (°C), `U_10M`, `V_10M` (m/s), `W_SO` (kg/m², 8 soil layers) |
| **Format** | one GRIB2 file a variable a run, about 80 MB for `TOT_PREC` |
| **Kept** | the runs of the last few days |

The folder of a run holds one folder a variable (cloud cover, temperature,
wind, CAPE, …); `ICON_2I_shortname_parameter_index.txt` lists them.
`MeteoHub.fetch(run, "T_2M")` downloads any of them; `Run` reads
precipitation, `Surface` the surface fields audited (below).

## Who is it for, and what you can build

- **Civil protection and municipalities**: the rain forecast over the next
  day for their own territory, next to the radar of
  [dpc-radar](https://github.com/agent-engineering-studio/dpc-radar). The
  [rain map of dpc-radar](https://github.com/agent-engineering-studio/dpc-radar#run-it-on-your-machine)
  plays the next 24 hours: radar, its nowcast to two hours, then ICON-2I.
- **Hydrologists and landslide modellers**: the rain to come, hour by hour, at
  the cells of a model, in the same shape as the rain measured.
- **Agents and assistants**: [limen-core](https://github.com/agent-engineering-studio/limen-core)
  reads it as `model_rain`, the evidence of the rain forecast at the cells
  ranked first, with its source and its credit.
- **Researchers and students**: a national model, open, in a few lines.

## Quick start

### 1. Install

```bash
pip install icon2i
```

Python 3.12 or 3.13. It needs `httpx`, `numpy`, `rasterio` and
[limen-common](https://github.com/agent-engineering-studio/limen-common); no
eccodes.

### 2. The newest run

```python
from icon2i import MeteoHub

async with MeteoHub() as hub:
    print(await hub.runs())  # [2026-12-03 00:00 UTC, 2026-12-02 12:00 UTC, ...]
    file = await hub.newest()  # the newest run with TOT_PREC, on disk
```

`newest()` skips a run that is still being written (no file yet, or a file
without every hour), downloads the file once (a second call finds it on disk),
checks it before keeping it, and keeps the last two runs. Next to each file a
manifest (`TOT_PREC_2026120312.grib.json`) says where it came from, when, and
its SHA-256.

### 3. The rain of an hour, of a day

```python
from datetime import timedelta

from icon2i import Run

run = Run(file)
run.start, run.last  # 2026-12-03 00:00 UTC, 2026-12-06 00:00 UTC

hour = run.rain(run.start + timedelta(hours=21))  # 20:00-21:00 UTC
day = run.rain(run.start + timedelta(hours=24), timedelta(hours=24))
day.data.max()  # the wettest pixel of the day, mm
day.sample([(15.29, 37.08)])  # [mm] at Siracusa: the rain of the day
```

A `Field` is the rain on the model's grid: `data` (mm, NaN where not known),
`transform`, `crs`, and `time`, `window` and `lead` (how far ahead of the
run).

### 4. Hour by hour, at many places

```python
places = [(15.29, 37.08), (9.19, 45.46), (12.50, 41.90)]  # Siracusa, Milano, Roma
rain = run.hourly(places, run.start, run.start + timedelta(hours=24))
for hour, values in rain.items():
    print(hour, values)  # 2026-12-03 01:00 UTC [0.0, 0.0, 0.0] ...
```

A place outside the grid gets `None`, an hour beyond the run is not in the
answer: "the run does not say", never 0. The file is opened once and each band
read once, whatever the number of places: 8 538 places over 72 hours take
about 2 s (19 s in 0.1), with the same values
([report](docs/reports/archive-batch.md)).

### 5. Temperature, humidity, wind, soil

```python
from icon2i import Surface, relative_humidity, wind

async with MeteoHub() as hub:
    t = Surface(await hub.newest("T_2M"), "T_2M")
    td = Surface(await hub.newest("TD_2M"), "TD_2M")
    u = Surface(await hub.newest("U_10M"), "U_10M")
    v = Surface(await hub.newest("V_10M"), "V_10M")
    soil = Surface(await hub.newest("W_SO", level="depthBelowLandLayer-1"), "W_SO")

noon = t.start + timedelta(hours=24)
t.sample(places, noon, noon)  # {noon: [15.4, 6.4, 11.4]} °C
rh = relative_humidity(t.field(noon), td.field(noon))  # %, Magnus
speed, direction = wind(u.field(noon), v.field(noon))  # m/s, degrees the wind comes from
```

These fields are instantaneous: the value at the hour, never a difference.
Only the variables audited are read (`icon2i variables`); the others are
refused as unavailable rather than guessed. `W_SO` is 0 where there is no
soil (the sea): `None`, not "dry". The
[report](docs/reports/surface-fields.md) has the matrix and the check
against ecCodes.

### 6. Runs kept for science: the archive

`newest()` keeps the last two runs and deletes the older: a cache. For a
backtest or a case to replay, the archive keeps runs until you say:

```python
from icon2i import Archive

archive = Archive()  # $DATA_ROOT/icon2i/archive
async with MeteoHub() as hub:
    await archive.inventory(hub)  # on a schedule: when each file was first seen
    await archive.acquire(hub, run)  # downloaded once, checked, with its manifest
archive.pin(run)  # never removed
archive.retain(keep=14)  # a dry run: what would go; apply=True to remove
archive.run(run).hourly(places, start, end)  # replay, with no network
archive.restore(run, to=folder)  # back into the hot cache, checked
```

Each manifest keeps three times apart: `server_modified` (MeteoHub's
listing), `first_seen` (this library's first sighting) and `retrieved_at` (the
download). The download time is never passed off as the time the data became
available.

## The hours gone and the hours to come, with dpc-radar

`Run.hourly(points, start, end)` has the signature of dpc-radar's readers
(`MergingArchive.hourly`, `SriHistory.hourly`). Rain up to now from the
radar corrected with the rain gauges, rain from now from the model:

```python
from dpc_radar.archive import MergingArchive
from icon2i import MeteoHub, Run

now = ...  # the time of your assessment: neither library reads the clock
past = MergingArchive().hourly(places, now - timedelta(hours=24), now)
async with MeteoHub() as hub:
    ahead = Run(await hub.newest()).hourly(places, now, now + timedelta(hours=24))
rain = past | ahead  # 48 hours, one dict
```

The two libraries do not import each other: the data pass as plain types.

## The command line

```bash
icon2i runs                         # the runs MeteoHub keeps, the newest first
icon2i fetch [--folder DIR]         # download the newest TOT_PREC, checked, print its path
icon2i rain LON LAT [--hours N] [--start 2026-12-03T06:00Z] [--file F] [--unverified]
icon2i inspect FILE                 # what a GRIB file holds, checked, and its manifest, as JSON
icon2i fetch --run 2026120512 --variable T_2M [--level L] [--archive]   # one run, explicit
icon2i archive inventory|list|pin RUN|unpin RUN|retain --keep N [--apply]|verify|restore RUN
icon2i variables                    # the surface variables read, and those not
icon2i sample T_2M LON LAT [--hours N] [--file F] [--file-level L] [--level L]
```

`rain` writes CSV (`time,rain_mm`, empty where the run does not say) and the
run and the credit on stderr; a partial or unverified run is said there too.

## Where the files go

`fetch` and `newest` write to the folder you pass, else `$ICON2I_DATA_DIR`,
else `$DATA_ROOT/icon2i` (the root shared with
[Limen](https://github.com/agent-engineering-studio/limen) and the other
libraries), else `./data/icon2i`: the rule of
[limen-common](https://github.com/agent-engineering-studio/limen-common).

A download is written aside (`.part`), checked, hashed, given its manifest and
only then renamed into place: a crash never leaves half a file, and a reader
never sees an unchecked one. Two processes fetching the same file wait for
each other (`<file>.lock`). A file that fails its check goes to
`quarantine/` (the last four are kept) and is downloaded again; a file of an
older version of the library, without a manifest, is checked and adopted,
with its times left unknown rather than invented.

## How it works

- **The listing.** MeteoHub serves plain folder listings; the runs are the
  folders named `YYYYMMDDHH`, the file is the one `.grib` in
  `<run>/TOT_PREC/`. Requests go through the retry policy of the Limen
  libraries (`limen_common.http`): 429 and 5xx retried, `Retry-After`
  honoured, waits capped at 30 s.
- **The file.** rasterio opens it with the GRIB driver of GDAL: one band an
  hour. What it holds is read from its tags and checked (`icon2i.inspect`):
  one run, one parameter, one band a time, in order, the grid of ICON-2I,
  and for `TOT_PREC` the accumulation since the start of the run (template
  4.8, process 1). Missing hours make the run `partial`; they are never
  filled. A file without its times is refused, unless read with
  `Run(path, unverified=True)`.
- **The rain.** The rain of `(end - window, end]` is the band at `end` minus
  the band at `end - window`, read one band at a time: a run is never held
  in memory whole. A fall of the total within the rounding of the file
  (`TOLERANCE_MM`, 0.01 mm) is no rain; a larger fall is not known (NaN,
  counted in `Field.resets`), never zero.
- **At places.** A lon/lat point falls in one pixel of the grid; no
  interpolation, so the value is the model's own.

## The traps we already fell into

| Trap | What happens | What icon2i does |
|---|---|---|
| **GDAL calls it a rate** | the bands say `TPRATE`, `kg/(m^2*s)`; the values are a total in mm since the start | reads them as totals and subtracts |
| **A run being written** | the folder of the newest run exists before its file | `newest()` takes the run before |
| **Rounding** | a total can go down by a hair from one hour to the next (at most 0.0039 mm on the run audited) | a fall within 0.01 mm is 0; a larger one is NaN, not 0 and not negative rain |
| **Several files a variable** | `W_SO/` holds four files, one a depth | name the one with `level=`; never the first by chance |
| **A file cut short** | a download that stops early, an HTML page instead of GRIB | size checked against the listing, inventory checked, then quarantine and one more try |
| **The first hour** | band 1 is the start: zero everywhere | the rain of an hour starts at band 2 |
| **80 MB twice a day** | a disk that fills | the hot cache keeps the last two runs; the archive keeps what you pin and retain |
| **The download time is not the publication time** | a backtest that thinks a forecast was available earlier or later than it was | three times in the manifest, each named for what it is |
| **Status "operational test"** | the GRIB header says `PROD_STATUS=1` | read as published; the agency publishes it as its operational forecast |

## What it does not do

- **It is a forecast, not a measure.** For the rain that fell, a radar
  ([dpc-radar](https://github.com/agent-engineering-studio/dpc-radar)) or a
  rain gauge ([regional-raingauges](https://github.com/agent-engineering-studio/regional-raingauges)).
- **It is not an alert.** The official alert in Italy is the criticality
  bulletin of the Dipartimento della Protezione Civile and of the Regions.
- **It does not read the clock.** "The newest run" is the newest MeteoHub
  lists; "from now" is the caller's.
- **It reads the variables it has audited only**: `TOT_PREC`, `T_2M`,
  `TD_2M`, `U_10M`, `V_10M`, `W_SO`. Others download, but are not
  interpreted.
- **No probability.** One run, one forecast: how likely the rain is, a single
  run cannot say.

## API at a glance

| Call | Gives |
|---|---|
| `MeteoHub(client=None)` | the open data of ICON-2I on MeteoHub; an async context manager |
| `.runs()` | the runs MeteoHub keeps, newest first |
| `.files(run, variable="TOT_PREC")` | the GRIB files of a variable of a run; empty while it is written |
| `.listing(run, variable)` | the files with their level, server time and size |
| `.download(run, variable, level=)` / `.fetch(run, variable, folder=, level=)` | the file as bytes / on disk, downloaded if missing, checked, with its manifest |
| `.newest(variable, folder=, keep=2)` | the file of the newest complete run that has it, on disk; the older beyond `keep` deleted |
| `inspect(path, Expected())` | an `Inventory`: run, leads, levels, parameter, grid, `complete` or `partial` |
| `Manifest.read(path)` | the manifest of a file kept: source, hash, times seen and downloaded, licence |
| `Run(path, unverified=False, tolerance_mm=0.01)` | one run: `start`, `times`, `last`, `shape`, `status`, `missing`, `verified` |
| `.rain(end, window=1 h)` | a `Field`: the rain of `(end - window, end]`; `None` outside the run |
| `.total(time)` | a `Field`: the precipitation since the start |
| `.fields(start, end)` / `.hourly(points, start, end)` | the rain of every hour in `(start, end]`: grids / at points |
| `Field.sample(points)` | values at lon/lat points: the pixel each falls in, `None` outside |
| `Surface(path, "T_2M")` | an instantaneous surface field: `field(time, level=)`, `fields`, `sample(points, start, end)` |
| `relative_humidity(t, td)` / `wind(u, v)` | RH (%) / speed (m/s) and direction (° from) as `SurfaceField`s |
| `SURFACE` / `UNAVAILABLE` | the variables read, as audited / those not, and why |
| `Archive(root=None)` | the runs kept for science: `inventory`, `acquire`, `pin`, `retain`, `verify`, `run`, `surface`, `restore` |
| `Run.totals_at(points, times)` | the batch reader behind `hourly`: totals at points, one read a band |
| `CREDIT` | `"Agenzia ItaliaMeteo, ICON-2I, CC BY 4.0"` |

The [reference](https://agentengineering.it/icon2i/) has every argument.

## Contributing

```bash
git clone https://github.com/agent-engineering-studio/icon2i && cd icon2i
make check                # ruff, mypy --strict, pytest: the gate CI runs
uv run pytest -m live     # also the test against the real MeteoHub (downloads ~80 MB)
```

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and the
[CHANGELOG](CHANGELOG.md).

## Data licence and credits

- **Data**: Agenzia ItaliaMeteo, ICON-2I, **CC BY 4.0** (`icon2i.CREDIT`).
  Credit it wherever the forecast is shown.
- **Code**: Apache-2.0.
- Part of the open-data libraries of
  [Agent Engineering Studio](https://github.com/agent-engineering-studio), with
  [dpc-radar](https://github.com/agent-engineering-studio/dpc-radar) and
  [limen-core](https://github.com/agent-engineering-studio/limen-core).

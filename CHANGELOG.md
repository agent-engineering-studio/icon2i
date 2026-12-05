# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-05

### Added

- `icon2i.inspect` and `Inventory`: what a GRIB file holds, read from its tags
  and checked: one run, one parameter, one band a time and level, in order,
  the grid of ICON-2I, the leads expected (`complete` or `partial`), and the
  accumulation since the start for `TOT_PREC` (template 4.8, process 1). (#2)
- A manifest next to each file kept (`<file>.json`, `icon2i-manifest/1`):
  source URL, upstream name, SHA-256, size, leads, status, the server's time
  of the file, when it was first seen and when downloaded, licence and credit.
- `MeteoHub.listing` (files with level, server time and size), `level=` on
  `download`, `fetch` and `newest`, `MeteoHub.verify`, `PartialRunError`.
- `Run.status`, `Run.missing`, `Run.verified`, `Field.resets`, `TOLERANCE_MM`.
- `icon2i inspect FILE` and `icon2i rain --unverified`.
- The report of the audit of MeteoHub (`docs/reports/grib-integrity.md`).
- `Surface` and `SurfaceField`: the instantaneous surface fields audited on
  MeteoHub and checked against ecCodes: `T_2M`, `TD_2M` (°C, from K if GDAL
  does not convert), `U_10M`, `V_10M` (m/s), `W_SO` (kg/m², eight soil
  layers in four files; 0 where there is no soil is `None`). `SURFACE` and
  `UNAVAILABLE`: the matrix of what is read and what is not, and why. (#1)
- `relative_humidity` (Magnus, Alduchov and Eskridge 1996) and `wind` (speed,
  direction the wind comes from), checked for one run, one time, one grid.
- `icon2i variables` and `icon2i sample VARIABLE LON LAT`.
- The report of the surface fields (`docs/reports/surface-fields.md`).
- `Archive`: runs kept for science apart from the hot cache
  (`$DATA_ROOT/icon2i/archive/<run>/`): `inventory` (what MeteoHub lists,
  written down as first seen, nothing downloaded), `acquire` (idempotent,
  checked, with `first_seen` from the first sighting), `pin`/`unpin`,
  `retain` (a dry run unless `apply=True`, pinned runs never removed),
  `verify`, offline `run`/`surface`, `restore` into the hot cache. Locks on
  every file it writes; no database. (#3)
- `MeteoHub.fetch(first_seen=)`, `MeteoHub.now`, `manifest.lock_sync`.
- `icon2i fetch --run --variable --level --archive --allow-partial` and
  `icon2i archive inventory|list|pin|unpin|retain|verify|restore`.
- `Run.totals_at` and `run.read_points`: the batch reader.
- `benchmarks/hourly.py` and the report `docs/reports/archive-batch.md`.

### Changed

- `fetch` checks before it keeps: staged download, size against the listing,
  inventory, hash, manifest, then the rename; a lock per file; a bounded
  number of attempts; a file that fails goes to `quarantine/`. A file on disk
  must still match its manifest; a file of 0.1.x is checked and adopted with
  its times left unknown. `verify=False` keeps the old trust in the disk.
- `newest` skips a run whose file is partial, and deletes the older files
  (and their manifests) only after the new one is in place.
- `download` of a variable with several files (one a level) needs `level=`;
  it no longer takes the first listed.
- `Run` refuses a file without its times, with two runs, a time twice, bands
  out of order or another variable; `Run(path, unverified=True)` reads a file
  without its times from the run in its name, marked unverified.
- A total that falls by more than rounding (0.01 mm) is NaN, counted in
  `Field.resets`; it was clipped to 0. Infinite values are `None` at points.
- Naive datetimes are refused.
- `Run.hourly` and `Surface.sample` open the file once and read each band
  once, only the window of the points: 8 538 nodes over 72 hours in 2.4 s
  instead of 19.3 s, same values. With the dataset open, GDAL's block cache
  (`GDAL_CACHEMAX`) holds decoded bands: see the report to bound it.

### Fixed

- The grid in the README: 0.02° of latitude, not 0.025°.

## [0.1.1] - 2026-12-03

### Changed

- The README in full, as dpc-radar's: ICON-2I in plain words, the open data
  behind it (grid, runs, licence), the quick start, the hours gone and the
  hours to come with dpc-radar, the traps already met, the API at a glance.
  No change to the code.

## [0.1.0] - 2026-12-03

### Added

- `MeteoHub`: the runs of ICON-2I on MeteoHub (`runs`), the files of a
  variable (`files`), and their download (`download`, `fetch`, `newest`, which
  keeps the last two runs), with the retry policy of `limen_common.http`.
- `Run`: one `TOT_PREC` file read with rasterio, the times of its bands from
  the file, and the rain of a window (`rain`), of every hour (`fields`), at
  points (`hourly`, the signature of `dpc_radar`'s readers), and the total since
  the start (`total`). `None` where the run does not say.
- `icon2i runs | fetch | rain LON LAT` on the command line.
- The data folder of the Limen libraries (`$ICON2I_DATA_DIR`,
  `$DATA_ROOT/icon2i`), from `limen_common.data_dir`.

[Unreleased]: https://github.com/agent-engineering-studio/icon2i/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/agent-engineering-studio/icon2i/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/agent-engineering-studio/icon2i/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/agent-engineering-studio/icon2i/releases/tag/v0.1.0

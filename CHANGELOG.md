# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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

[Unreleased]: https://github.com/agent-engineering-studio/icon2i/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/agent-engineering-studio/icon2i/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/agent-engineering-studio/icon2i/releases/tag/v0.1.0

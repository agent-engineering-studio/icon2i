# Security

If you find a vulnerability, do not open a public issue: use the private
report of the repository ("Report a vulnerability" in the Security tab), with
the version, the steps to reproduce it and what it allows. You will get an
answer within 7 days.

What the project handles, to judge a report:

- **No personal data, no accounts, no keys.** It reads public open data over
  HTTPS from one fixed host: `meteohub.agenziaitaliameteo.it`.
- **What it parses.** The HTML listings of MeteoHub's folders (two regular
  expressions; a variable name is checked against `[A-Z0-9_]+` before it goes
  in a URL), and GRIB2 files read by GDAL through rasterio.
- **What it writes.** One file a run in its data folder, through a temporary
  file and a rename; the oldest beyond two are deleted.

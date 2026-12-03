from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from icon2i import cli
from icon2i.errors import Icon2iError
from tests.conftest import ramp, write_run


def test_rain_at_a_point_as_csv(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = write_run(tmp_path / "r.tif", ramp(3, 1.0))
    assert cli.main(["rain", "15.25", "37.75", "--file", str(file), "--hours", "2"]) == 0
    out = capsys.readouterr()
    assert out.out.splitlines() == [
        "time,rain_mm",
        "2026-12-02T13:00Z,1.00",
        "2026-12-02T14:00Z,1.00",
    ]
    assert "CC BY 4.0" in out.err


def test_a_point_outside_is_empty(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = write_run(tmp_path / "r.tif", ramp(1))
    assert cli.main(["rain", "30", "50", "--file", str(file), "--start", "2026-12-02T12:00Z"]) == 0
    assert capsys.readouterr().out.splitlines()[1] == "2026-12-02T13:00Z,"


def test_a_time_needs_its_zone(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["rain", "15", "38", "--start", "2026-12-02T12:00"])


def test_errors_are_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def nothing(folder: Path | None) -> Path:
        raise Icon2iError("MeteoHub lists no run with TOT_PREC right now")

    monkeypatch.setattr(cli, "_newest", nothing)
    assert cli.main(["fetch"]) == 1
    assert "no run" in capsys.readouterr().err


def test_runs_and_fetch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    index = '<a href="2026120212/">x</a>'

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("LEVELS/"):
            return httpx.Response(200, text=index)
        if path.endswith("TOT_PREC/"):
            return httpx.Response(200, text='<a href="f.grib">f</a>')
        return httpx.Response(200, content=b"GRIB")

    real = httpx.AsyncClient

    def mocked(*args: object, **kwargs: object) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(handle))

    monkeypatch.setattr(httpx, "AsyncClient", mocked)
    assert cli.main(["runs"]) == 0
    assert capsys.readouterr().out.strip() == "2026-12-02T12:00Z"
    assert cli.main(["fetch", "--folder", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == str(tmp_path / "TOT_PREC_2026120212.grib")

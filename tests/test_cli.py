from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from icon2i import Expected, MeteoHub, cli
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
    body = write_run(tmp_path / "src.tif", ramp(3)).read_bytes()

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("LEVELS/"):
            return httpx.Response(200, text=index)
        if path.endswith("TOT_PREC/"):
            return httpx.Response(200, text='<a href="f.grib">f</a>')
        return httpx.Response(200, content=body)

    def hub() -> MeteoHub:
        return MeteoHub(
            httpx.AsyncClient(transport=httpx.MockTransport(handle)),
            expected=Expected(leads=3, shape=None, transform=None),
        )

    monkeypatch.setattr(cli, "_hub", hub)
    assert cli.main(["runs"]) == 0
    assert capsys.readouterr().out.strip() == "2026-12-02T12:00Z"
    assert cli.main(["fetch", "--folder", str(tmp_path)]) == 0
    found = tmp_path / "TOT_PREC_2026120212.grib"
    assert capsys.readouterr().out.strip() == str(found)
    assert cli.main(["inspect", str(found)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["status"] == "complete" and shown["leads"] == [0, 1, 2, 3]
    assert shown["manifest"]["origin"] == "downloaded"
    assert cli.main(["inspect", str(tmp_path / "src.tif")]) == 0
    assert json.loads(capsys.readouterr().out)["manifest"] is None


def test_the_default_hub() -> None:
    assert isinstance(cli._hub(), MeteoHub)


def test_an_unverified_file_says_so(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = write_run(tmp_path / "TOT_PREC_2026120212.tif", ramp(2), tags=False)
    assert cli.main(["rain", "15.25", "37.75", "--file", str(file)]) == 1
    assert "unverified=True" in capsys.readouterr().err
    assert cli.main(["rain", "15.25", "37.75", "--file", str(file), "--unverified"]) == 0
    err = capsys.readouterr().err
    assert "# unverified" in err and "# partial run" in err


def test_variables(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["variables"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "variable,status,unit,level,description"
    assert any(line.startswith("T_2M,validated,°C") for line in lines)
    assert any(line.startswith("RH_2M,unavailable") for line in lines)


def test_sample_a_surface_variable(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import numpy as np

    totals = [np.full((10, 10), v, dtype="float32") for v in (1.5, 2.5)]
    file = write_run(tmp_path / "t.tif", totals, kind="T_2M")
    assert cli.main(["sample", "T_2M", "15.25", "37.75", "--file", str(file)]) == 0
    out = capsys.readouterr()
    assert out.out.splitlines() == [
        "time,t_2m_°C",
        "2026-12-02T12:00Z,1.500",
        "2026-12-02T13:00Z,2.500",
    ]
    assert "# partial run" in out.err
    assert cli.main(["sample", "RH_2M", "15", "38", "--file", str(file)]) == 1
    assert "relative_humidity" in capsys.readouterr().err
    assert cli.main(["sample", "T_2M", "30", "50", "--file", str(file), "--hours", "0"]) == 0
    assert capsys.readouterr().out.splitlines()[1] == "2026-12-02T12:00Z,"


def test_sample_fetches_the_newest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import numpy as np

    totals = [np.full((10, 10), 3.0, dtype="float32") for _ in range(4)]
    body = write_run(tmp_path / "u.tif", totals, kind="U_10M").read_bytes()

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("LEVELS/"):
            return httpx.Response(200, text='<a href="2026120212/">x</a>')
        if path.endswith("U_10M/"):
            return httpx.Response(200, text='<a href="a_2026120212_heightAboveGround-10.grib">')
        if path.endswith(".grib"):
            return httpx.Response(200, content=body)
        return httpx.Response(200, text="")

    def hub() -> MeteoHub:
        return MeteoHub(
            httpx.AsyncClient(transport=httpx.MockTransport(handle)),
            expected=Expected(leads=3, shape=None, transform=None),
        )

    monkeypatch.setattr(cli, "_hub", hub)
    args = ["sample", "U_10M", "15.25", "37.75", "--folder", str(tmp_path), "--hours", "1"]
    assert cli.main(args) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "2026-12-02T12:00Z,3.000",
        "2026-12-02T13:00Z,3.000",
    ]
    assert (tmp_path / "U_10M_2026120212.grib").exists()
    monkeypatch.setattr(
        cli,
        "_hub",
        lambda: MeteoHub(
            httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="")))
        ),
    )
    assert cli.main(["sample", "T_2M", "15", "38", "--folder", str(tmp_path)]) == 1
    assert "no complete run with T_2M" in capsys.readouterr().err

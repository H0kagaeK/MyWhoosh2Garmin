"""CLI smoke and command tests using Typer CliRunner."""

from __future__ import annotations

import re
from pathlib import Path

from typer.testing import CliRunner

from mw2gc.cli import app
from mw2gc.fit_spoofer import inspect_fit_bytes
from tests.conftest import build_mywhoosh_fit_bytes

runner = CliRunner()
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _plain(text: str) -> str:
    return " ".join(_ANSI_RE.sub("", text).split())


def test_cli_help() -> None:
    res = runner.invoke(app, ["--help"])
    out = _plain(res.stdout)
    assert res.exit_code == 0
    assert "MyWhoosh" in out
    assert "schedule" in out


def test_cli_spoof_and_inspect(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MW2GC_HOME", str(tmp_path / "app_home"))
    in_fit = tmp_path / "ride.fit"
    out_fit = tmp_path / "ride_edge1040.fit"
    in_fit.write_bytes(build_mywhoosh_fit_bytes())

    spoof_res = runner.invoke(
        app,
        ["spoof", str(in_fit), "-o", str(out_fit), "--device", "edge_1040", "--serial", "3411111111"],
    )
    assert spoof_res.exit_code == 0, spoof_res.stdout
    assert out_fit.is_file()

    summary = inspect_fit_bytes(out_fit.read_bytes())
    assert summary.manufacturer == 1
    assert summary.garmin_product == 3843
    assert summary.serial_number == 3411111111

    inspect_res = runner.invoke(app, ["inspect", str(out_fit)])
    inspect_out = _plain(inspect_res.stdout)
    assert inspect_res.exit_code == 0
    assert "3843" in inspect_out
    assert "3411111111" in inspect_out


def test_cli_status_on_clean_home(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MW2GC_HOME", str(tmp_path / "clean_home"))
    res = runner.invoke(app, ["status"])
    out = _plain(res.stdout)
    assert res.exit_code == 0
    assert "Garmin Edge 1040" in out
    assert "No activities recorded yet" in out


def test_cli_spoof_vivoactive_and_custom_product_id(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MW2GC_HOME", str(tmp_path / "cli_home"))
    in_fit = tmp_path / "ride.fit"
    in_fit.write_bytes(build_mywhoosh_fit_bytes())

    va_out = tmp_path / "ride_va4s.fit"
    res_va = runner.invoke(app, ["spoof", str(in_fit), "-o", str(va_out), "--device", "vivoactive_4s"])
    assert res_va.exit_code == 0, res_va.stdout
    assert inspect_fit_bytes(va_out.read_bytes()).garmin_product == 3224

    custom_out = tmp_path / "ride_custom.fit"
    res_custom = runner.invoke(app, ["spoof", str(in_fit), "-o", str(custom_out), "--product-id", "4426"])
    assert res_custom.exit_code == 0, res_custom.stdout
    assert inspect_fit_bytes(custom_out.read_bytes()).garmin_product == 4426

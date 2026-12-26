"""This module tests :mod:`pyagrifood.cli`: the Fire commands, errors and logging."""

from __future__ import annotations  # For postponed evaluation of annotations

import sys  # For patching the command-line arguments
from pathlib import Path  # For the tmp_path type hints
from typing import Any  # For the CLI class type hint

import fire  # For running commands through Fire
import pandas as pd  # For reading back the updated CSV
import pytest  # For fixtures and monkeypatching
from wrapkit.incremental import SchemaChangeError  # For the refused header-only file

from fakes import (
    ACIDIFIED,  # For a dairy category without commas
    BUTTER,  # For a dairy category with commas
    FakeAgrifood,  # For the fake Agri-food service
    dairy_rows,  # For dairy production of one category
)
from pyagrifood import AgrifoodClient  # For the client type hint
from pyagrifood import cli as cli_module  # For the CLI facade and helpers


@pytest.fixture
def cli(client: AgrifoodClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """This function returns the CLI class, building the fake-backed client, run from ``tmp_path``."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("pyagrifood.client.AgrifoodClient", lambda: client)
    return cli_module._Cli


def test_cli_reference(cli: Any, fake: FakeAgrifood, tmp_path: Path) -> None:
    """This function checks that listing commands print tables or write files."""
    text = fire.Fire(cli, command=["datasets"])
    assert "cereal/prices" in text
    assert "code_lists" not in text
    assert "beef_production" not in fire.Fire(
        cli, command=["datasets", "--kind", "prices"]
    )
    assert "Greece" in fire.Fire(cli, command=["member-states"])
    assert "BLTPAN" in fire.Fire(cli, command=["codes", "cereals", "product_codes"])
    status = fire.Fire(
        cli, command=["codes", "beef", "--name", "categories", "--out", "c.csv"]
    )
    assert status == f"Wrote 8 rows -> {Path('outputs') / 'c.csv'}"
    assert "Young bulls" in (tmp_path / "outputs" / "c.csv").read_text("utf-8")
    status = fire.Fire(cli, command=["datasets", "--out", "d.json"])
    assert "code_lists" in (tmp_path / "outputs" / "d.json").read_text("utf-8")


def test_cli_prices(cli: Any, fake: FakeAgrifood, tmp_path: Path) -> None:
    """This function checks that prices take dataset filters as flags."""
    text = fire.Fire(
        cli,
        command=[
            "prices",
            "cereals",
            "--start",
            "2025-09",
            "--end",
            "2025-09",
            "--member-states",
            "FR",
            "--product-codes",
            "DUR,BLTPAN",
            "--stage-codes",
            "DEPPORT",
            "--tidy",
        ],
    )
    assert fake.last() == {
        "memberStateCodes": "FR",
        "productCodes": "DUR,BLTPAN",
        "stageCodes": "DEPPORT",
        "beginDate": "01/09/2025",
        "endDate": "30/09/2025",
    }
    assert "Durum wheat" in text
    assert "begin_date" not in text
    fire.Fire(
        cli,
        command=["prices", "pigmeat", "--marketing_years", "2025", "--weeks", "36,37"],
    )
    assert fake.last() == {"marketingYears": "2025", "weeks": "36,37"}
    fire.Fire(cli, command=["prices", "olive-oil", "--marketing-years", "2024/2025"])
    assert fake.last()["marketingYears"] == "2024/2025"
    status = fire.Fire(
        cli, command=["prices", "dairy", "--start", "2025", "--out", "d.parquet"]
    )
    assert status == f"Wrote 3 rows -> {Path('outputs') / 'd.parquet'}"
    assert (
        fire.Fire(cli, command=["prices", "dairy", "--start", "2020", "--end", "2020"])
        == "No rows."
    )


def test_cli_production_trade_query(cli: Any, fake: FakeAgrifood) -> None:
    """This function checks that the production, trade and query commands work."""
    text = fire.Fire(
        cli,
        command=[
            "production",
            "cereals",
            "--start",
            "2024",
            "--end",
            "2024",
            "--crops",
            "Barley",
            "--tidy",
        ],
    )
    assert "gross_production" in text
    assert fake.last() == {"years": "2024", "crops": "Barley"}
    text = fire.Fire(
        cli,
        command=[
            "trade",
            "export",
            "--member-states",
            "PT",
            "--sectors",
            "Cereals",
            "--weeks",
            "10",
        ],
    )
    assert "Sao Tome" in text
    assert fake.last() == {
        "memberStateCodes": "PT",
        "sectors": "Cereals",
        "weeks": "10",
    }
    fake.tables["organic/prices"] = [{"organicPrice": 1.5, "memberStateCode": "FR"}]
    text = fire.Fire(
        cli,
        command=[
            "query",
            "organic/prices",
            "--params",
            "years=2021;memberStateCodes=FR",
        ],
    )
    assert "organic_price" in text
    assert fake.last() == {"years": "2021", "memberStateCodes": "FR"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (BUTTER, {BUTTER}),
        (f"{ACIDIFIED};{BUTTER}", {ACIDIFIED, BUTTER}),
        ("Cream;Drinking milk", {"Cream", "Drinking milk"}),
        ("Cream,Drinking milk", {"Cream", "Drinking milk"}),
        ("Cream", {"Cream"}),
    ],
)
def test_cli_category_with_commas(
    cli: Any, fake: FakeAgrifood, text: str, expected: set[str]
) -> None:
    """This function checks that a category whose name holds commas and a semicolon arrives whole."""
    fake.tables["dairy/production"] = [
        row
        for category in (BUTTER, ACIDIFIED, "Cream", "Drinking milk")
        for row in dairy_rows(category, 1)
        if category in expected or text != "Cream"
    ]
    flags = ["--start", "2025", "--categories", text]
    status = fire.Fire(
        cli, command=["production", "dairy", *flags, "--out", "milk.csv"]
    )
    assert status.startswith(f"Wrote {len(expected)} rows")
    assert set(pd.read_csv(Path("outputs") / "milk.csv")["category"]) == expected
    fire.Fire(cli, command=["update-csv", "tidy.csv", "dairy-production", *flags])
    assert set(pd.read_csv(Path("outputs") / "tidy.csv")["category"]) == expected


@pytest.mark.parametrize(
    ("text", "sent"),
    [
        ("memberStateCodes=EU+UK", {"memberStateCodes": "EU+UK"}),
        ("memberStateCodes=EU%2BUK", {"memberStateCodes": "EU+UK"}),
        (
            "memberStateCodes=UK,EU+UK;crops=Soft wheat&years=2024",
            {"memberStateCodes": "UK,EU+UK", "crops": "Soft wheat", "years": "2024"},
        ),
        ("crops=Soft%20wheat", {"crops": "Soft wheat"}),
    ],
)
def test_cli_query_plus_sign(
    cli: Any, fake: FakeAgrifood, text: str, sent: dict[str, str]
) -> None:
    """This function checks that a plus sign in a parameter, as in the code EU+UK, stays one."""
    fake.tables["organic/prices"] = []
    fire.Fire(cli, command=["query", "organic/prices", "--params", text])
    assert fake.last() == sent


def test_cli_query_repeated_name(cli: Any, fake: FakeAgrifood) -> None:
    """This function checks that a parameter given twice is refused, not cut to its last value."""
    text = "memberStateCodes=FR&years=2024&memberStateCodes=DE"
    with pytest.raises(ValueError, match="memberStateCodes is given more than once"):
        fire.Fire(cli, command=["query", "organic/prices", "--params", text])
    assert fake.calls == []


def test_cli_update_csv(cli: Any, tmp_path: Path, fake: FakeAgrifood) -> None:
    """This function checks that update-csv creates the file in outputs/, then reports the delta."""
    status = fire.Fire(
        cli,
        command=[
            "update-csv",
            "nl.csv",
            "dairy",
            "--start",
            "2025-09",
            "--member-states",
            "NL",
            "--products",
            "BUTTER",
        ],
    )
    target = Path("outputs") / "nl.csv"
    assert status == f"Wrote 3 new/revised rows -> {target}"
    assert fake.last()["products"] == "BUTTER"
    status = fire.Fire(
        cli,
        command=[
            "update-csv",
            "nl.csv",
            "dairy",
            "--start",
            "2025-09",
            "--member-states",
            "NL",
        ],
    )
    assert status == f"Wrote 0 new/revised rows -> {target}"
    assert (tmp_path / target).exists()


def test_cli_update_csv_header_only(cli: Any, fake: FakeAgrifood) -> None:
    """This function checks that --start still applies while the stored file holds only its header, and that its columns are checked."""
    target = Path("outputs") / "nl.csv"
    target.parent.mkdir()
    other = "date,member_state_code,product,value,unit\n"
    target.write_text(other, "utf-8")
    with pytest.raises(SchemaChangeError, match="member_state_name"):
        fire.Fire(cli, command=["update-csv", "nl.csv", "dairy", "--start", "2025-09"])
    assert target.read_text("utf-8") == other
    fake.calls.clear()
    target.write_text(
        "date,member_state_code,member_state_name,product,value,unit\n", "utf-8"
    )
    status = fire.Fire(
        cli, command=["update-csv", "nl.csv", "dairy", "--start", "2025-09"]
    )
    stored = pd.read_csv(target)
    assert not stored.empty
    assert status == f"Wrote {len(stored)} new/revised rows -> {target}"
    assert fake.calls[0][1]["beginDate"] == "01/09/2025"


def test_split_and_filters() -> None:
    """This function checks that multi-value arguments split on ; or , and flags lose their hyphens."""
    assert cli_module._split(None) is None
    assert cli_module._split("a; b,,c") == ["a", "b", "c"]
    assert cli_module._split(("ES", "FR")) == ["ES", "FR"]
    assert cli_module._split(2024) == ["2024"]
    assert cli_module._cli_filters({"product-codes": ("A", "B"), "weeks": 10}) == {
        "product_codes": ["A", "B"],
        "weeks": ["10"],
    }


def test_main_turns_errors_into_exit_code(
    cli: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that expected errors print one line and exit 1."""
    monkeypatch.setattr(sys, "argv", ["pyagrifood-client", "prices", "nosuch"])
    with pytest.raises(SystemExit) as excinfo:
        cli_module.main()
    assert excinfo.value.code == 1
    assert "Error: Unknown prices 'nosuch'" in capsys.readouterr().err


def test_main_runs_and_logs_to_file(
    cli: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """This function checks that main() runs a command and writes the log file."""
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "x",
            "prices",
            "dairy",
            "--start",
            "2025-09",
            "--log-file",
            "run.log",
            "--log-level",
            "info",
        ],
    )
    cli_module.main()
    log = (tmp_path / "outputs" / "run.log").read_text("utf-8")
    assert "dairy: fetched 3 rows" in log

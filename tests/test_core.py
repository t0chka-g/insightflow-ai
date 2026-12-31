from decimal import Decimal
from types import SimpleNamespace

import pytest

from insightflow.analytics import analyze, scenario
from insightflow.cli import run
from insightflow.config import DEMO
from insightflow.ingestion import ImportError, csv_dataset
from insightflow.models import Settings

HEADER = "date,sku,orders,revenue,ad_spend,stock,units_sold,ad_revenue\n"


def dataset(rows):
    return csv_dataset((HEADER + rows).encode(), "test.csv")


def number(report, key, sku=None):
    refs = report.store if sku is None else report.products[sku]
    return report.metrics[refs[key]].value


def test_csv_encodings_and_decimal():
    table = "Дата;Артикул;Заказы;Выручка\n2026-01-01;001;2;1 234,50\n"
    for encoding in ("utf-8-sig", "cp1251"):
        row = csv_dataset(table.encode(encoding), "x.csv").rows[0]
        assert row.sku == "001"
        assert row.revenue == Decimal("1234.50")


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("2026-01-01,A,-1,50,,,,", "orders"),
        ("2026-01-01,A,1,1.235,,,,", "revenue"),
        ("2026-01-01,A,1,10 USD,,,,", "валюта"),
        ("2026-01-01,A,,50,,,,", "обязательное"),
        ("01.01,A,1,50,,,,", "формат и год"),
        ("2026-01-01,A,1,50,NaN,,,", "ad_spend"),
    ],
)
def test_bad_row(body, error):
    with pytest.raises(ImportError, match=error):
        dataset(body)


def test_missing_fields_and_conflicts():
    with pytest.raises(ImportError, match="orders"):
        csv_dataset(b"date,sku,revenue\n2026-01-01,A,1", "x.csv")
    with pytest.raises(ImportError, match="конфликт"):
        dataset("2026-01-01,A,1,20,,,,\n2026-01-01,A,1,21,,,,")
    duplicate = dataset("2026-01-01,A,1,20,,,,\n2026-01-01,A,1,20,,,,")
    assert duplicate.quality.duplicates == 1


def test_demo_stable_and_ranked():
    data = csv_dataset(DEMO.read_bytes(), "demo.csv")
    result = analyze(data)
    assert (len(data.rows), len(result.products), len(result.daily)) == (45, 15, 3)
    assert result == analyze(data)
    assert number(result, "revenue") == 209000
    assert number(result, "orders") == 418
    assert number(result, "drr") is None
    assert [s.code for s in result.signals[:3]] == [
        "OUT_OF_STOCK",
        "CRITICAL_STOCK",
        "CRITICAL_DRR",
    ]
    assert len({s.sku for s in result.signals}) == 6
    assert all(s.sku != "HOME-15" for s in result.signals)


def test_weighted_drr_and_missing_roas():
    result = analyze(dataset("2026-01-01,A,1,100,20,,,\n2026-01-01,B,1,900,90,,,"))
    assert number(result, "drr") == 11
    assert number(result, "roas") is None
    assert number(result, "aov") == 500
    assert number(result, "drr", "A") == 20
    assert number(analyze(dataset("2026-01-01,A,0,0,1,,,")), "drr") is None


@pytest.mark.parametrize(
    ("stock", "expected"), [(30, "CRITICAL_STOCK"), (40, "LOW_STOCK"), (70, None)]
)
def test_latest_stock(stock, expected):
    result = analyze(dataset(f"2026-01-01,A,100,100,,99,10,\n2026-01-02,A,100,100,,{stock},10,"))
    assert number(result, "stock", "A") == stock
    assert number(result, "stock_days", "A") == Decimal(stock) / 10
    assert [s.code for s in result.signals] == ([expected] if expected else [])


def test_velocity_missingness_and_proxy():
    proxy = analyze(dataset("2026-01-01,A,10,10,,30,,\n2026-01-02,A,10,10,,30,,"))
    assert proxy.signals[0].limitation and "1 заказ" in proxy.signals[0].limitation
    for data in (
        "2026-01-01,A,10,10,,30,10,\n2026-01-02,A,10,10,,30,,",
        "2026-01-01,A,10,10,,30,10,\n2026-01-03,A,10,10,,30,10,",
        "2026-01-01,A,0,0,,30,0,\n2026-01-02,A,0,0,,30,0,",
    ):
        assert number(analyze(dataset(data)), "stock_days", "A") is None


def test_drop_and_missing_daily_row():
    result = analyze(
        dataset("2026-01-01,A,10,100,,,,\n2026-01-02,A,8,100,,,,\n2026-01-02,B,0,0,,,,")
    )
    assert number(result, "orders_change", "A") == -20
    assert number(result, "orders_change", "B") is None
    assert result.metrics[result.store["orders_change"]].value is None
    assert [s.code for s in result.signals] == ["SALES_DROP"]
    zero = analyze(dataset("2026-01-01,A,0,0,,,,\n2026-01-02,A,8,100,,,,"))
    assert zero.metrics[zero.products["A"]["orders_change"]].assumption == "Появились продажи"


@pytest.mark.parametrize(
    ("spend", "expected"), [(15, []), (30, ["HIGH_DRR"]), (31, ["CRITICAL_DRR"])]
)
def test_drr_alert_boundaries(spend, expected):
    assert [s.code for s in analyze(dataset(f"2026-01-01,A,1,100,{spend},,,")).signals] == expected


def test_scenario_and_no_signal():
    result = analyze(dataset("2026-01-01,A,10,1000,100,300,,"), Settings())
    assert result.signals == ()
    answer = scenario(result, Decimal(-20))
    assert (answer["new_spend"], answer["delta_spend"], answer["new_drr"]) == (80, -20, 8)
    assert "неизменной выручке" in answer["assumption"]


async def test_cli_offline(tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("offline attempted a network connection")

    monkeypatch.setattr("socket.socket.connect", denied)
    for command in ("demo", "analyze"):
        target = tmp_path / f"{command}.json"
        assert (
            await run(
                SimpleNamespace(command=command, path=DEMO, send=False, dry_run=True, output=target)
            )
            == 0
        )
        assert '"209000"' in target.read_text()
    assert (tmp_path / "demo.json").read_bytes() == (tmp_path / "analyze.json").read_bytes()


def test_explicit_partial_date_requires_year():
    source = b"date,sku,orders,revenue\n29/02,A,1,123"
    with pytest.raises(ImportError, match="формат и год"):
        csv_dataset(source.replace(b"29/02", b"28/02"), "sales.csv", date_format="%d/%m")
    result = csv_dataset(source, "sales.csv", date_format="%d/%m", year=2024)
    assert result.rows[0].date.isoformat() == "2024-02-29"


def test_header_detection_does_not_discard_earlier_sales():
    source = b"2026-01-01,A,1,100\ndate,sku,orders,revenue\n2026-01-02,A,2,200"
    with pytest.raises(ImportError, match="Строка 1"):
        csv_dataset(source, "sales.csv")


def test_csv_rejects_record_that_shifts_amounts_past_the_header():
    source = b"date,sku,orders,revenue,ad_spend,stock\n2026-01-01,A,1,100,50,5,20"
    with pytest.raises(ImportError, match=r"Строка 2.*больше столбцов"):
        csv_dataset(source, "sales.csv")


def test_csv_accepts_quoted_decimal_and_omitted_optional_tail():
    source = b'date,sku,orders,revenue,ad_spend,stock\n2026-01-01,A,1,"100,50",5'
    (row,) = csv_dataset(source, "sales.csv").rows
    assert row.revenue == Decimal("100.50")
    assert row.ad_spend == 5
    assert row.stock is None

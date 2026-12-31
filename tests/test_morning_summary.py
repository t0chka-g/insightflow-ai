from insightflow.analytics import analyze
from insightflow.config import DEMO
from insightflow.ingestion import csv_dataset
from insightflow.models import Advice
from insightflow.text import signal_text, summary


def brief(rows):
    csv = "date,sku,orders,revenue,ad_spend,stock,units_sold\n" + rows
    return summary(analyze(csv_dataset(csv.encode(), "morning.csv")), Advice(status="offline"))


def test_demo_brief_shows_stock_ads_and_sales_on_first_pass():
    analysis = analyze(csv_dataset(DEMO.read_bytes(), DEMO.name))
    rendered = summary(analysis, Advice(status="offline"))
    assert rendered.index("TOWEL-03") < rendered.index("MUG-12") < rendered.index("LAMP-01")
    assert "День к дню: заказы −1,4% · выручка −1,4%" in rendered
    assert "MAT-05" in rendered and "−20,0%" in rendered
    assert "42/45 строк с расходами" in rendered
    assert "Ещё 2 SKU" in rendered
    assert len(rendered) < 880


def test_missing_observations_are_visible_and_block_store_change():
    rendered = brief(
        "2026-01-01,A,1,100,10,5,1\n2026-01-01,B,1,100,20,5,1\n2026-01-02,A,2,200,40,,2"
    )
    assert "День к дню: нет сопоставимой пары дней" in rendered
    assert "3/4 строк дата×SKU" in rendered
    assert "Остатки на 2026-01-02: 0/2 SKU" in rendered
    assert "+100,0%" not in rendered


def test_zero_base_shows_sales_appeared_with_no_percent():
    rendered = brief("2026-01-01,A,0,0,0,5,0\n2026-01-02,A,1,100,0,5,1")
    assert "День к дню: появились продажи" in rendered
    assert "+100,0%" not in rendered


def test_hidden_critical_items_are_counted_before_any_extra_sales_signal():
    rows = "".join(
        f"2026-01-01,A{i},1,100,10,10,1\n2026-01-02,A{i},1,100,10,0,1\n" for i in range(5)
    )
    rendered = brief(rows + "2026-01-01,B,10,100,10,100,10\n2026-01-02,B,5,50,5,100,5")
    assert "Ещё критических SKU: 2" in rendered
    assert "A0" in rendered and "A2" in rendered and "A3" not in rendered


def test_signal_preserves_precision_near_a_strict_threshold():
    data = csv_dataset(b"date,sku,orders,revenue,ad_spend\n2026-01-01,A,1,1000,300.01", "sales.csv")
    analysis = analyze(data)
    (signal,) = analysis.signals
    assert signal.code == "CRITICAL_DRR"
    assert "30,001%" in signal_text(analysis, signal)

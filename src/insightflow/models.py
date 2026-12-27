from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", validate_default=True)


class Settings(Snapshot):
    drr_warning_pct: Decimal = Field(15, ge=1, le=100)
    drr_critical_pct: Decimal = Field(30, ge=1, le=300)
    stock_warning_days: Decimal = Field(7, ge=1, le=60)
    stock_critical_days: Decimal = Field(3, ge=1, le=30)
    sales_drop_pct: Decimal = Field(20, ge=1, le=100)
    no_sales_days: int = Field(3, ge=2, le=14)
    ai_enabled: bool = False

    @model_validator(mode="after")
    def check_thresholds(self):
        if self.drr_warning_pct >= self.drr_critical_pct:
            raise ValueError("Критический порог ДРР должен быть выше обычного")
        if self.stock_critical_days >= self.stock_warning_days:
            raise ValueError("Критический порог запаса должен быть ниже обычного")
        return self


class Row(Snapshot):
    date: date
    sku: str
    orders: int
    revenue: Decimal
    ad_spend: Decimal | None = None
    stock: int | None = None
    units_sold: int | None = None
    product_name: str | None = None
    category: str | None = None
    ad_revenue: Decimal | None = None


class Quality(Snapshot):
    read: int
    accepted: int
    duplicates: int
    ignored: tuple[str, ...]
    coverage: dict[str, int]
    dates_observed: int
    dates_expected: int
    warnings: tuple[str, ...]


class Dataset(Snapshot):
    source: str
    sheet: str | None = None
    currency: Literal["RUB", "USD", "EUR", "KZT", "BYN", "CNY"]
    rows: tuple[Row, ...]
    mapping: dict[str, str]
    quality: Quality
    schema_version: int = 1

    @property
    def period(self):
        return self.rows[0].date, self.rows[-1].date


class Metric(Snapshot):
    name: str
    value: Decimal | int | None
    unit: str
    formula: str
    period: str
    coverage: str
    reason: str | None = None
    assumption: str | None = None


class Signal(Snapshot):
    id: str
    sku: str
    code: str
    severity: Literal["critical", "warning"]
    refs: tuple[str, ...]
    threshold: str
    period: str
    action: str
    limitation: str | None = None


class Analysis(Snapshot):
    settings: Settings
    currency: str
    period: tuple[date, date]
    metrics: dict[str, Metric]
    products: dict[str, dict[str, str]]
    store: dict[str, str]
    signals: tuple[Signal, ...]
    daily: dict[date, tuple[Decimal, int]]
    quality: Quality
    analysis_version: int = 1


class Advice(Snapshot):
    status: str
    actions: dict[str, str] = Field(default_factory=dict)
    model: str | None = None
    provider: str | None = None
    seconds: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost: Decimal | None = None


class Report(Snapshot):
    id: str
    dataset_id: str
    created_at: str
    source: str
    analysis: Analysis
    advice: Advice

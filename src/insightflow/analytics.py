from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote

from insightflow.models import Analysis, Metric, Settings, Signal

RULES = {
    "OUT_OF_STOCK": ("Нет остатка", "Проверить наличие, срок поставки и доступность карточки"),
    "CRITICAL_STOCK": ("Критический запас", "Уточнить ближайшую поставку, оценить пополнение"),
    "LOW_STOCK": ("Малый запас", "Проверить план пополнения"),
    "CRITICAL_DRR": ("Критическая ДРР", "Проверить настройки кампаний, атрибуцию и экономику"),
    "HIGH_DRR": ("Повышенная ДРР", "Проверить рекламные расходы и эффективность"),
    "AD_WITHOUT_SALES": ("Реклама без заказов", "Проверить рекламу и доступность товара"),
    "SALES_DROP": ("Снижение заказов", "Проверить наличие, цены, карточку и рекламу"),
    "REVENUE_DROP": ("Снижение выручки", "Проверить изменение заказов и среднего чека"),
    "NO_SALES": ("Нет заказов при наличии", "Проверить карточку, цену, видимость и спрос"),
}
CRITICAL = {"OUT_OF_STOCK", "CRITICAL_STOCK", "CRITICAL_DRR"}
PROXY = "Оценка по заказам: 1 заказ ≈ 1 единица"
CONSTANT = "Сценарий при неизменной выручке. Это условный расчёт"
DAY = timedelta(days=1)


def labels(first, last):
    return str(first) if first == last else f"{first} — {last}"


def ratio(numerator, denominator, scale=1):
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return Decimal(numerator) * scale / denominator


def delta(current, previous):
    return ratio(current - previous, previous, 100)


def totals(rows):
    return sum(row.revenue for row in rows), sum(row.orders for row in rows)


def days_since(first, count):
    return (first + DAY * step for step in range(count))


def aggregate(rows, currency, period, expected):
    revenue, orders = totals(rows)
    coverage = f"{len(rows)}/{expected} строк дата×SKU"
    result = {}

    def add(key, name, value, unit, formula, *, covered=coverage, reason=None):
        result[key] = Metric(
            name=name,
            value=value,
            unit=unit,
            formula=formula,
            period=period,
            coverage=covered,
            reason=reason if value is None else None,
        )

    add("revenue", "Выручка", revenue, currency, "M01")
    add("orders", "Заказы", orders, "заказов", "M02")
    add("aov", "Средний чек", ratio(revenue, orders), currency, "M03", reason="нет заказов")
    optional = {}
    for key, name, unit, formula in (
        ("ad_spend", "Расходы на рекламу", currency, "M11"),
        ("ad_revenue", "Атрибутированная выручка", currency, "M05-input"),
        ("units_sold", "Продано единиц", "шт.", "M12"),
    ):
        filled = [getattr(row, key) for row in rows if getattr(row, key) is not None]
        optional[key] = sum(filled) if len(filled) == len(rows) else None
        add(
            key,
            name,
            optional[key],
            unit,
            formula,
            covered=f"{len(filled)}/{len(rows)} строк",
            reason="неполное покрытие " + key,
        )
    spend, attributed = optional["ad_spend"], optional["ad_revenue"]
    add(
        "drr",
        "ДРР",
        ratio(spend, revenue, 100),
        "%",
        "M04",
        reason=result["ad_spend"].reason or "выручка равна нулю",
    )
    add(
        "roas",
        "ROAS",
        ratio(attributed, spend),
        "×",
        "M05",
        reason=result["ad_spend"].reason or result["ad_revenue"].reason or "расходы равны нулю",
    )
    return result


def analyze(dataset, settings=None):
    settings = settings or Settings()
    first, last = dataset.period
    period = labels(first, last)
    previous_day = last - DAY if last > date.min else None
    days = (last - first).days + 1
    by_product = defaultdict(dict)
    by_day = defaultdict(list)
    for row in dataset.rows:
        by_product[row.sku][row.date] = row
        by_day[row.date].append(row)

    metrics = {}
    signals = []

    def register(prefix, group):
        refs = {key: f"{prefix}/{key}" for key in group}
        metrics.update({refs[key]: metric for key, metric in group.items()})
        return refs

    def changes(group, current, previous):
        for key, name, index in (("orders", "Заказы", 1), ("revenue", "Выручка", 0)):
            values = (current[index], previous[index]) if current and previous else None
            value = delta(*values) if values else None
            assumption = "Появились продажи" if values and values[1] == 0 < values[0] else None
            reason = None
            if value is None:
                reason = (
                    "предыдущий показатель равен нулю" if values else "нет сопоставимой пары дней"
                )
            group[key + "_change"] = Metric(
                name=f"{name}: изменение за день",
                value=value,
                unit="%",
                formula="M06",
                period=labels(previous_day or last, last),
                coverage="2/2 сопоставимых дней" if values else "неполное",
                reason=reason,
                assumption=assumption,
            )

    store_group = aggregate(dataset.rows, dataset.currency, period, days * len(by_product))
    current = by_day[last]
    previous = by_day.get(previous_day, [])
    comparable = {row.sku for row in current} == {row.sku for row in previous}
    changes(
        store_group,
        totals(current) if comparable else None,
        totals(previous) if comparable else None,
    )
    store = register("store", store_group)
    products = {}
    for sku, indexed in by_product.items():
        current, previous = indexed.get(last), indexed.get(previous_day)
        group = aggregate(tuple(indexed.values()), dataset.currency, period, days)
        changes(
            group, totals([current]) if current else None, totals([previous]) if previous else None
        )
        group["share"] = Metric(
            name="Доля в выручке",
            value=ratio(group["revenue"].value, store_group["revenue"].value, 100),
            unit="%",
            formula="M07",
            period=period,
            coverage=group["revenue"].coverage,
            reason="выручка магазина равна нулю" if not store_group["revenue"].value else None,
        )
        stock_metrics(group, indexed, last, min(days, 7))
        n = settings.no_sales_days
        window = (
            [indexed.get(day) for day in days_since(last - DAY * (n - 1), n)] if days >= n else []
        )
        no_sales = bool(window) and all(
            row and row.orders == 0 and row.stock is not None and row.stock > 0 for row in window
        )
        if no_sales:
            group["no_sales_days"] = Metric(
                name="Дни без заказов при наличии",
                value=n,
                unit="дн.",
                formula="NO_SALES",
                period=labels(last - DAY * (n - 1), last),
                coverage=f"{n}/{n} дней",
            )
        refs = register("sku/" + quote(sku, safe=""), group)
        products[sku] = refs
        signals.extend(detect(sku, group, refs, settings, no_sales))

    order = {code: index for index, code in enumerate(RULES)}
    signals.sort(key=lambda signal: (signal.severity != "critical", order[signal.code], signal.sku))
    return Analysis(
        settings=settings,
        period=dataset.period,
        currency=dataset.currency,
        metrics=metrics,
        products=products,
        store=store,
        signals=tuple(signals),
        daily={day: totals(rows) for day, rows in sorted(by_day.items())},
        quality=dataset.quality,
    )


def stock_metrics(group, indexed, last, size):
    current = indexed.get(last)
    stock = current.stock if current else None
    group["stock"] = Metric(
        name="Остаток",
        value=stock,
        unit="шт.",
        formula="M08",
        period=str(last),
        coverage="1/1" if stock is not None else "0/1",
        reason="остаток на дату данных отсутствует" if stock is None else None,
    )
    start = last - DAY * (size - 1)
    window = [indexed.get(day) for day in days_since(start, size)]
    velocity = None
    assumption = None
    reason = "нужно минимум два дня" if size < 2 else "неполное окно или частично заполнены единицы"
    if size >= 2 and all(window):
        if all(row.units_sold is not None for row in window):
            velocity = Decimal(sum(row.units_sold for row in window)) / size
        elif all(row.units_sold is None for row in window):
            velocity = Decimal(sum(row.orders for row in window)) / size
            assumption = PROXY
    covered = f"{sum(row is not None for row in window)}/{size} дней"
    group["velocity"] = Metric(
        name="Скорость продаж",
        value=velocity,
        unit="шт./день",
        formula="M09",
        period=labels(start, last),
        coverage=covered,
        assumption=assumption,
        reason=reason if velocity is None else None,
    )
    # Use integer-window totals for days of stock to avoid compounding rounding of velocity.
    sold = (
        sum(row.orders if assumption else row.units_sold for row in window)
        if velocity is not None
        else None
    )
    stock_days = ratio(stock, sold, size)
    unavailable = None
    if stock_days is None:
        unavailable = (
            "нет остатка" if stock is None else "нет продаж в окне" if velocity == 0 else reason
        )
    group["stock_days"] = Metric(
        name="Запас в днях",
        value=stock_days,
        unit="дн.",
        formula="M10",
        period=str(last),
        coverage=covered,
        reason=unavailable,
        assumption=assumption,
    )


def detect(sku, group, refs, settings, no_sales):
    signals = []

    def add(code, keys, threshold, limitation=None):
        signals.append(
            Signal(
                id=f"{refs[keys[0]].rsplit('/', 1)[0]}:{code}",
                sku=sku,
                code=code,
                severity="critical" if code in CRITICAL else "warning",
                refs=tuple(refs[key] for key in keys),
                threshold=threshold,
                period=group[keys[0]].period,
                action=RULES[code][1],
                limitation=limitation,
            )
        )

    stock, stock_days = group["stock"].value, group["stock_days"].value
    if stock == 0:
        add("OUT_OF_STOCK", ("stock",), "= 0 шт.")
    elif stock_days is not None:
        assumption = group["stock_days"].assumption
        if stock_days <= settings.stock_critical_days:
            add(
                "CRITICAL_STOCK",
                ("stock_days", "stock"),
                f"≤ {settings.stock_critical_days} дн.",
                assumption,
            )
        elif stock_days < settings.stock_warning_days:
            add(
                "LOW_STOCK",
                ("stock_days", "stock"),
                f"< {settings.stock_warning_days} дн.",
                assumption,
            )
    drr = group["drr"].value
    if drr is not None:
        if drr > settings.drr_critical_pct:
            add("CRITICAL_DRR", ("drr",), f"> {settings.drr_critical_pct}%")
        elif drr > settings.drr_warning_pct:
            add("HIGH_DRR", ("drr",), f"> {settings.drr_warning_pct}%")
    spend = group["ad_spend"].value
    if group["orders"].value == 0 and spend is not None and spend > 0:
        add(
            "AD_WITHOUT_SALES",
            ("ad_spend", "orders"),
            "расходы > 0 при 0 заказов",
            "Совпадение показателей не устанавливает причину",
        )
    for key, code in (("orders_change", "SALES_DROP"), ("revenue_change", "REVENUE_DROP")):
        change = group[key].value
        if change is not None and change <= -settings.sales_drop_pct:
            add(code, (key,), f"≤ −{settings.sales_drop_pct}%")
    if no_sales:
        add("NO_SALES", ("no_sales_days",), f"≥ {settings.no_sales_days} дн.")
    return signals


def scenario(analysis, pct, sku=None):
    refs = analysis.store if sku is None else analysis.products[sku]
    spend = analysis.metrics[refs["ad_spend"]].value
    revenue = analysis.metrics[refs["revenue"]].value
    if spend is None or revenue <= 0:
        return {"error": "Нужны полные расходы на рекламу и положительная выручка"}
    revised = spend * (1 + pct / Decimal(100))
    return {
        "new_spend": revised,
        "delta_spend": revised - spend,
        "new_drr": ratio(revised, revenue, 100),
        "assumption": CONSTANT,
    }

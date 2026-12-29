from collections import defaultdict
from decimal import Decimal

from insightflow.analytics import RULES, labels
from insightflow.config import CURRENCIES

LIMIT = 3500
BRIEF_PRIORITIES = 3
THRESHOLD_SETTINGS = {
    "CRITICAL_STOCK": "stock_critical_days",
    "LOW_STOCK": "stock_warning_days",
    "CRITICAL_DRR": "drr_critical_pct",
    "HIGH_DRR": "drr_warning_pct",
    "SALES_DROP": "sales_drop_pct",
    "REVENUE_DROP": "sales_drop_pct",
}


def bounded_prefix(text, units):
    # Telegram counts UTF-16 code units. Ignore a trailing partial surrogate pair.
    return text.encode("utf-16-le")[: units * 2].decode("utf-16-le", errors="ignore")


def chunks(text, size=LIMIT):
    while text:
        prefix = bounded_prefix(text, size)
        if len(prefix) == len(text):
            yield prefix
            return
        split = prefix.rfind("\n")
        if split < 1:
            split = len(prefix)
        yield text[:split]
        text = text[split:].lstrip("\n")


def value(metric, *, precision=None):
    if metric.value is None:
        return f"нет данных ({metric.reason})"
    if precision is None:
        precise = metric.unit in CURRENCIES or metric.unit == "×"
        precision = 2 if precise else (0 if isinstance(metric.value, int) else 1)
    unit = metric.unit
    if unit == "заказов":
        count = int(metric.value)
        if not 11 <= count % 100 <= 14:
            if count % 10 == 1:
                unit = "заказ"
            elif 2 <= count % 10 <= 4:
                unit = "заказа"
    return format_value(metric.value, unit, precision)


def format_value(amount, unit, precision):
    number = f"{Decimal(amount):,.{precision}f}".replace(",", " ").replace(".", ",")
    number = number.replace("-", "−", 1)
    return f"{number}{'' if unit == '%' else ' '}{unit}"


def compared_value(metric, threshold):
    amount = Decimal(metric.value)
    relation = amount.compare(threshold)
    for precision in range(1, 5):
        if round(amount, precision).compare(threshold) == relation:
            return value(metric, precision=precision)
    places = max(0, -threshold.normalize().as_tuple().exponent)
    boundary = format_value(threshold, metric.unit, places)
    if relation == 0:
        return boundary
    return ("чуть выше " if relation > 0 else "чуть ниже ") + boundary


def signal_text(analysis, signal):
    metrics = [analysis.metrics[ref] for ref in signal.refs]
    facts = [value(metric) for metric in metrics]
    if setting := THRESHOLD_SETTINGS.get(signal.code):
        threshold = getattr(analysis.settings, setting)
        if signal.code in {"SALES_DROP", "REVENUE_DROP"}:
            threshold = -threshold
        facts[0] = compared_value(metrics[0], threshold)
    return f"{RULES[signal.code][0]}: {', '.join(facts)} (порог {signal.threshold})"


def signed_change(metric):
    if metric.value is None:
        return metric.assumption.lower() if metric.assumption else "н/д"
    sign = "+" if metric.value > 0 else ""
    return sign + value(metric)


def daily_change(analysis):
    orders = analysis.metrics[analysis.store["orders_change"]]
    revenue = analysis.metrics[analysis.store["revenue_change"]]
    if all(metric.value is None for metric in (orders, revenue)):
        if orders.assumption or revenue.assumption:
            return "День к дню: появились продажи"
        return f"День к дню: {orders.reason}"
    return f"День к дню: заказы {signed_change(orders)} · выручка {signed_change(revenue)}"


def sales_spotlight(analysis, shown):
    # Prefer changes in orders, then the largest relative drop and finally SKU.
    return min(
        (
            signal
            for signal in analysis.signals
            if signal.code in {"SALES_DROP", "REVENUE_DROP"} and signal.sku not in shown
        ),
        key=lambda signal: (
            signal.code != "SALES_DROP",
            analysis.metrics[signal.refs[0]].value,
            signal.sku,
        ),
        default=None,
    )


def summary(analysis, advice, report_id=None):
    first, last = analysis.period
    store = analysis.store
    groups = defaultdict(list)
    for signal in analysis.signals:
        groups[signal.sku].append(signal)
    critical = {signal.sku for signal in analysis.signals if signal.severity == "critical"}
    product_count = len(analysis.products)
    title = f"Сводка · {labels(first, last)} · {product_count} SKU · {analysis.currency}"
    if report_id:
        title += f"\nОтчёт {report_id}"
    kpis = [
        f"{analysis.metrics[store[key]].name}: {value(analysis.metrics[store[key]])}"
        for key in ("revenue", "orders")
    ]
    drr = analysis.metrics[store["drr"]]
    ad_rows = analysis.quality.coverage.get("ad_spend")
    observed = analysis.quality.accepted
    if drr.value is None and ad_rows is not None and ad_rows < observed:
        kpis.append(f"ДРР: н/д ({ad_rows}/{observed} строк с расходами)")
    else:
        kpis.append(f"ДРР: {value(drr)}")
    lines = [
        title,
        " · ".join(kpis),
        daily_change(analysis),
        f"Требуют внимания: {len(groups)} SKU · критических: {len(critical)}.",
    ]
    if not groups:
        lines.append("По доступным показателям отклонений не найдено.")
    priorities = list(groups)[:BRIEF_PRIORITIES]
    shown = set(priorities)
    featured = [groups[sku][0] for sku in priorities]
    hidden = len(critical - shown)
    if not hidden and (drop := sales_spotlight(analysis, shown)):
        featured.append(drop)
        shown.add(drop.sku)
    for signal in featured:
        action = advice.actions.get(signal.id, signal.action)
        lines.append(f"\n{signal.sku} · {signal_text(analysis, signal)}\n→ {action}")
        if signal.limitation:
            lines.append(signal.limitation)
    if hidden:
        lines.append(f"Ещё критических SKU: {hidden}. Откройте «Все сигналы».")
    elif other := len(groups) - len(shown):
        lines.append(f"Ещё {other} SKU · «Все сигналы».")
    elif len(analysis.signals) > len(featured):
        lines.append("Дополнительные причины · «Все сигналы».")
    expected = analysis.quality.dates_expected * product_count
    if observed < expected:
        lines.append(f"Покрытие: {observed}/{expected} строк дата×SKU. Суммы по выгрузке.")
    stock_count = sum(
        analysis.metrics[refs["stock"]].value is not None for refs in analysis.products.values()
    )
    if stock_count < product_count:
        lines.append(f"Остатки на {last}: {stock_count}/{product_count} SKU.")
    ai = {
        "ok": "AI помог выбрать рекомендации.",
        "disabled": "Рекомендации по правилам.",
        "offline": "Offline · рекомендации по правилам.",
        "no_signals": "Рекомендации по правилам.",
    }
    lines.append("Расчёт Python · " + ai.get(advice.status, "AI недоступен. Действия по правилам."))
    if advice.estimated_cost is not None:
        lines.append(f"Оценка API: {advice.estimated_cost:.6f} USD по заданному тарифу.")
    output = "\n".join(lines)
    prefix = bounded_prefix(output, LIMIT)
    return output if len(prefix) == len(output) else bounded_prefix(output, LIMIT - 1) + "…"


def details(analysis):
    if not analysis.signals:
        return "По доступным показателям отклонений не найдено."
    return "\n\n".join(
        f"{signal.sku} · {'Критический' if signal.severity == 'critical' else 'Внимание'}\n"
        f"{signal.period} · {signal_text(analysis, signal)}\n→ {signal.action}"
        + (f"\n{signal.limitation}" if signal.limitation else "")
        for signal in analysis.signals
    )

from collections import defaultdict
from decimal import Decimal

from insightflow.analytics import RULES

LIMIT = 3500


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


def value(metric):
    if metric.value is None:
        return f"нет данных ({metric.reason})"
    precise = metric.unit in {"RUB", "USD", "EUR", "KZT", "BYN", "CNY"} or metric.unit == "×"
    # Counts are exact; percentages and estimates display one decimal place.
    decimals = 2 if precise else (0 if isinstance(metric.value, int) else 1)
    number = f"{Decimal(metric.value):,.{decimals}f}".replace(",", " ").replace(".", ",")
    return f"{number}{'' if metric.unit == '%' else ' '}{metric.unit}"


def signal_text(analysis, signal):
    facts = ", ".join(value(analysis.metrics[ref]) for ref in signal.refs)
    return f"{RULES[signal.code][0]}: {facts} (правило {signal.threshold})"


def summary(analysis, advice, report_id=None):
    first, last = analysis.period
    store = analysis.store
    groups = defaultdict(list)
    for signal in analysis.signals:
        groups[signal.sku].append(signal)
    critical = {signal.sku for signal in analysis.signals if signal.severity == "critical"}
    title = f"Сводка · {first} — {last} · {len(analysis.products)} SKU · {analysis.currency}"
    if report_id:
        title += f"\nОтчёт {report_id}"
    lines = [
        title,
        " • ".join(
            f"{analysis.metrics[store[key]].name}: {value(analysis.metrics[store[key]])}"
            for key in ("revenue", "orders", "drr")
        ),
        f"Требуют внимания: {len(groups)} SKU, критических: {len(critical)}.",
    ]
    if not groups:
        lines.append("По доступным показателям отклонений не найдено.")
    for sku in list(groups)[:5]:
        top = groups[sku][0]
        action = advice.actions.get(top.id, top.action)
        lines.append(f"\n{sku} · {signal_text(analysis, top)}\n→ {action}")
        if top.limitation:
            lines.append(top.limitation)
        if len(groups[sku]) > 1:
            lines.append(f"Других сигналов по SKU: {len(groups[sku]) - 1}.")
    if hidden := len(critical - set(list(groups)[:5])):
        lines.append(f"Ещё критических SKU: {hidden}. Откройте «Все сигналы».")
    if analysis.quality.dates_expected * len(analysis.products) > analysis.quality.accepted:
        lines.append("Неполное покрытие: суммы по наблюдаемым строкам.")
    lines.append(
        f"История: {analysis.quality.dates_observed} дн. Числа и приоритеты рассчитаны Python."
    )
    ai = {
        "ok": "AI помог выбрать рекомендации.",
        "disabled": "Рекомендации по правилам.",
        "offline": "Offline · рекомендации по правилам.",
        "no_signals": "Рекомендации по правилам.",
    }
    lines.append(ai.get(advice.status, "AI недоступен. Использованы рекомендации по правилам."))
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

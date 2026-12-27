import asyncio
import logging
import time
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from insightflow.ai import AI_ERRORS, json_data, prompt
from insightflow.analytics import aggregate, delta, labels, scenario
from insightflow.models import Metric, Snapshot
from insightflow.text import signal_text, value

LOG = logging.getLogger(__name__)

Sku = Annotated[str, StringConstraints(min_length=1, max_length=128, strict=True)]


class Empty(Snapshot):
    pass


class Product(Snapshot):
    sku: Sku


class Alerts(Snapshot):
    severity: Literal["critical", "warning"] | None = None
    limit: int = Field(10, strict=True, ge=1, le=20)


class Top(Snapshot):
    metric: Literal["revenue", "orders"]
    order: Literal["asc", "desc"] = "desc"
    limit: int = Field(5, strict=True, ge=1, le=10)


class Compare(Snapshot):
    start_a: date
    end_a: date
    start_b: date
    end_b: date
    sku: Sku | None = None


class Stock(Snapshot):
    limit: int = Field(10, strict=True, ge=1, le=20)


class WhatIf(Snapshot):
    sku: Sku | None = None
    ad_spend_change_pct: Decimal = Field(ge=-100, le=100)


TOOLS = {
    "get_summary": (Empty, "Общие показатели и покрытие."),
    "get_product_metrics": (Product, "Показатели одного известного SKU."),
    "get_alerts": (Alerts, "Приоритетные сигналы; используйте для вопросов о ДРР и падениях."),
    "get_top_products": (Top, "Рейтинг SKU по заказам или выручке."),
    "compare_periods": (Compare, "Сравнение двух непересекающихся равных периодов. Даты в ISO."),
    "get_stock_risks": (Stock, "Сигналы по запасам с допущениями."),
    "calculate_scenario": (
        WhatIf,
        "Условный расчёт изменения рекламных расходов при прежней выручке.",
    ),
}
EXPLANATIONS = {
    "facts": "Вот показатели из выбранного отчёта.",
    "check": "Начните с проверки показателей, которые попали в сигналы.",
    "insufficient": "Для такого вывода данных отчёта недостаточно.",
    "causality": "Причину по этим наблюдениям установить нельзя.",
    "scenario": "Это условный расчёт при неизменной выручке.",
}


class Section(Snapshot):
    text: Literal["facts", "check", "insufficient", "causality", "scenario"]
    metric_refs: list[str] = Field(max_length=8)


class Answer(Snapshot):
    sections: list[Section] = Field(min_length=1, max_length=3)


class Facts:
    def __init__(self, dataset, analysis):
        self.dataset = dataset
        self.analysis = analysis
        self.facts = {}
        self.errors = []

    def add(self, text):
        ref = f"f{len(self.facts) + 1}"
        self.facts[ref] = text
        return {"ref": ref, "fact": text}

    def metric(self, metric, prefix=""):
        info = f"{prefix}{metric.name}: {value(metric)} · {metric.period} · {metric.coverage}"
        if metric.assumption:
            info += f" · {metric.assumption}"
        return self.add(info)

    def error(self, text):
        if text not in self.errors:
            self.errors.append(text)
        return {"error": text}

    def dispatch(self, name, arguments):
        if name not in TOOLS or not isinstance(arguments, str) or len(arguments) > 2500:
            return self.error("Инструмент или аргументы недоступны")
        schema, _ = TOOLS[name]
        try:
            args = schema.model_validate_json(arguments)
        except ValueError:
            return self.error("Проверьте параметры инструмента")
        if getattr(args, "sku", None) is not None and args.sku not in self.analysis.products:
            return self.error("SKU не найден в выбранном отчёте. Уточните артикул")
        return getattr(self, name)(args)

    def get_summary(self, args):
        return [self.metric(self.analysis.metrics[ref]) for ref in self.analysis.store.values()]

    def get_product_metrics(self, args):
        return [
            self.metric(self.analysis.metrics[ref], args.sku + " · ")
            for ref in self.analysis.products[args.sku].values()
        ]

    def get_alerts(self, args):
        return self._signals(
            (
                s
                for s in self.analysis.signals
                if args.severity is None or s.severity == args.severity
            ),
            args.limit,
        )

    def get_stock_risks(self, args):
        return self._signals((s for s in self.analysis.signals if "STOCK" in s.code), args.limit)

    def _signals(self, signals, limit):
        picked = []
        for signal in signals:
            text = f"{signal.sku} · {signal_text(self.analysis, signal)} · {signal.period}"
            if signal.limitation:
                text += f" · {signal.limitation}"
            picked.append(self.add(text + f" → {signal.action}"))
            if len(picked) == limit:
                break
        return picked or [self.add("По доступным показателям таких сигналов нет")]

    def get_top_products(self, args):
        ranked = [
            (sku, self.analysis.metrics[refs[args.metric]])
            for sku, refs in self.analysis.products.items()
        ]
        direction = 1 if args.order == "asc" else -1
        ranked.sort(key=lambda item: (direction * item[1].value, item[0]))
        return [self.metric(metric, sku + " · ") for sku, metric in ranked[: args.limit]]

    def compare_periods(self, args):
        first, last = self.dataset.period
        length = (args.end_a - args.start_a).days + 1
        if not (
            first <= args.start_a <= args.end_a <= last
            and first <= args.start_b <= args.end_b <= last
            and length == (args.end_b - args.start_b).days + 1
            and (args.end_a < args.start_b or args.end_b < args.start_a)
        ):
            return self.error("Нужны два равных непересекающихся периода в пределах отчёта")
        sku_set = {args.sku} if args.sku else set(self.analysis.products)
        groups = []
        for start, end in ((args.start_a, args.end_a), (args.start_b, args.end_b)):
            rows = [
                row for row in self.dataset.rows if start <= row.date <= end and row.sku in sku_set
            ]
            expected = length * len(sku_set)
            if len(rows) != expected:
                return self.error("В одном из периодов отсутствуют наблюдения по датам или SKU")
            groups.append(aggregate(rows, self.analysis.currency, labels(start, end), expected))
        previous, current = groups
        facts = []
        for key in ("orders", "revenue"):
            facts.extend(
                (
                    self.metric(previous[key], "Период A · "),
                    self.metric(current[key], "Период B · "),
                )
            )
            change = delta(current[key].value, previous[key].value)
            facts.append(
                self.metric(
                    Metric(
                        name=f"{previous[key].name}: B к A",
                        value=change,
                        unit="%",
                        formula="M06",
                        period=f"{previous[key].period} / {current[key].period}",
                        coverage="полные сопоставимые периоды",
                        reason="нулевая база" if change is None else None,
                    )
                )
            )
        return facts

    def calculate_scenario(self, args):
        result = scenario(self.analysis, args.ad_spend_change_pct, args.sku)
        if "error" in result:
            return self.error(result["error"])
        data = []
        for key, name, unit in (
            ("new_spend", "Новые расходы", self.analysis.currency),
            ("delta_spend", "Изменение расходов", self.analysis.currency),
            ("new_drr", "Новая ДРР", "%"),
        ):
            data.append(
                self.metric(
                    Metric(
                        name=name,
                        value=result[key],
                        unit=unit,
                        formula="WHAT_IF",
                        period=labels(*self.analysis.period),
                        coverage="полные расходы",
                        assumption=result["assumption"],
                    ),
                    (args.sku or "Магазин") + " · ",
                )
            )
        return data


def tool_schemas():
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": schema.model_json_schema(),
            },
        }
        for name, (schema, description) in TOOLS.items()
    ]


def render_answer(content, facts):
    if not content or len(content) > 10000:
        raise ValueError
    parsed = Answer.model_validate_json(content)
    selected = set()
    parts = []
    for section in parsed.sections:
        if not section.metric_refs and section.text != "insufficient":
            raise ValueError
        parts.append(EXPLANATIONS[section.text])
        for ref in section.metric_refs:
            if ref not in facts.facts:
                raise ValueError
            if ref not in selected:
                parts.append("• " + facts.facts[ref])
                selected.add(ref)
    if not selected and facts.errors:
        parts.extend(facts.errors)
    return "\n".join(parts)


async def answer(provider, dataset, analysis, question, history=()):
    if not provider.available:
        return "AI недоступен. Откройте сигналы, графики или Excel."
    facts = Facts(dataset, analysis)
    messages = [
        {"role": "system", "content": prompt("dialogue")},
        {
            "role": "user",
            "content": json_data({"period": analysis.period, "currency": analysis.currency}),
        },
    ]
    for previous, response in history[-4:]:
        messages.extend(
            (
                {"role": "user", "content": previous[:1000]},
                {"role": "assistant", "content": response[:1800]},
            )
        )
    messages.append({"role": "user", "content": question[:1000]})
    count = 0
    started = time.monotonic()
    usage = []
    status = "fallback"
    try:
        async with asyncio.timeout(60):
            for _ in range(4):
                reply = await provider.complete(messages, tokens=1300, tools=tool_schemas())
                usage.append((reply.input_tokens, reply.output_tokens))
                message = reply.message
                calls = message.tool_calls or []
                if not calls:
                    rendered = render_answer(message.content, facts)
                    status = "validated"
                    return rendered
                count += len(calls)
                if count > 6:
                    break
                messages.append(
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [call.model_dump(exclude_none=True) for call in calls],
                    }
                )
                for call in calls:
                    result = facts.dispatch(call.function.name, call.function.arguments)
                    messages.append(
                        {"role": "tool", "tool_call_id": call.id, "content": json_data(result)}
                    )
    except AI_ERRORS:
        pass
    finally:
        LOG.info(
            "Dialogue status=%s seconds=%.3f tool_calls=%d token_usage=%s",
            status,
            time.monotonic() - started,
            count,
            usage,
        )
    if facts.facts:
        return "Связное пояснение AI недоступно. Факты из отчёта:\n" + "\n".join(
            "• " + fact for fact in list(facts.facts.values())[:8]
        )
    if facts.errors:
        return "Уточните запрос. " + " ".join(facts.errors)
    return "AI не подтвердил ответ данными отчёта. Откройте сигналы, графики или Excel."

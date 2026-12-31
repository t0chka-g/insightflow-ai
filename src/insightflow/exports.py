import io
import re
from threading import Lock

import matplotlib.dates as mdates
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from insightflow.analytics import CONSTANT, PROXY, RULES, labels
from insightflow.ingestion import ALIASES
from insightflow.text import signal_text

CHART_LOCK = Lock()
DANGEROUS = re.compile(r"^[=+\-@\t\r]")


def write(sheet, headers, rows, highlight=False):
    for row_index, line in enumerate(prepend(headers, rows), 1):
        for column, original in enumerate(line, 1):
            cell = sheet.cell(row_index, column)
            if isinstance(original, str):
                dangerous = bool(DANGEROUS.match(original.lstrip(" ")))
                cell.value = "'" + original if dangerous else original
                cell.data_type = "s"
            else:
                cell.value = original
                if cell.data_type == "n" and original is not None and not isinstance(original, int):
                    cell.number_format = "#,##0.00"
        if highlight and row_index > 1:
            color = "FFE1E0" if line[1] == "critical" else "FFF2CE"
            sheet.cell(row_index, 2).fill = PatternFill("solid", fgColor=color)
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="173653")
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.column_dimensions[get_column_letter(cell.column)].width = min(
            45, max(17, len(str(cell.value)) + 2)
        )
    sheet.row_dimensions[1].height = 30


def prepend(header, rows):
    yield header
    yield from rows


def workbook_bytes(book):
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def template():
    book = Workbook()
    sheet = book.active
    sheet.title = "Пример"
    write(
        sheet, tuple(ALIASES), [("2026-12-24", "001", 10, 5000, 350, 50, 10, "Лампа", "Дом", None)]
    )
    return workbook_bytes(book)


def excel(report, dataset):
    analysis = report.analysis
    book = Workbook()
    sheet = book.active
    sheet.title = "Сводка"
    meta = [
        ("Отчёт", report.id, None, report.created_at),
        ("Источник", report.source, None, dataset.sheet),
        ("Период", labels(*analysis.period), None, dataset.currency),
        ("Проблемные SKU", len({s.sku for s in analysis.signals}), "SKU", "Без повторов"),
        ("AI", report.advice.status, None, report.advice.model),
        (
            "Строк принято",
            dataset.quality.accepted,
            "строк",
            f"Дубликатов: {dataset.quality.duplicates}",
        ),
        (
            "Покрытие дат",
            dataset.quality.dates_observed,
            "дн.",
            f"Из {dataset.quality.dates_expected}",
        ),
    ]
    for ref in analysis.store.values():
        metric = analysis.metrics[ref]
        meta.append(
            (
                metric.name,
                metric.value,
                metric.unit,
                " · ".join(filter(None, (metric.reason, metric.coverage, metric.assumption))),
            )
        )
    write(sheet, ("Показатель", "Значение", "Единица", "Примечание"), meta)
    keys = list(next(iter(analysis.products.values())))
    keys = [key for key in keys if key != "no_sales_days"]
    first = next(iter(analysis.products.values()))
    header = ("SKU", *(analysis.metrics[first[key]].name for key in keys), "Причины и допущения")

    def product_rows():
        for sku, refs in sorted(analysis.products.items()):
            metrics = [analysis.metrics[refs[k]] for k in keys]
            return_row = [m.value for m in metrics]
            reason = " | ".join(
                f"{m.name}: {m.reason or m.assumption}" for m in metrics if m.reason or m.assumption
            )
            yield (sku, *return_row, reason)

    write(book.create_sheet("Товары"), header, product_rows())
    write(
        book.create_sheet("Сигналы"),
        ("SKU", "Уровень", "Код", "Период", "Факты", "Действие", "Ограничение"),
        (
            (
                s.sku,
                s.severity,
                s.code,
                s.period,
                signal_text(analysis, s),
                report.advice.actions.get(s.id, s.action),
                s.limitation,
            )
            for s in analysis.signals
        ),
        highlight=True,
    )
    write(
        book.create_sheet("Данные"),
        tuple(ALIASES),
        (tuple(getattr(row, field) for field in ALIASES) for row in dataset.rows),
    )
    methods = [
        ("Выручка и заказы", "Суммы наблюдаемых строк"),
        ("ДРР", "100 × расходы / выручка при полном покрытии"),
        ("ROAS", "Атрибутированная выручка / расходы при полном покрытии"),
        ("Изменение за день", "Соседние сопоставимые даты с положительной базой"),
        ("Запас", "Остаток на последнюю дату / средние продажи за окно до 7 дней"),
        ("Приближение", PROXY),
        ("Рекламный сценарий", CONSTANT),
        ("Границы", "Себестоимость, комиссии, прибыль и причинность не оцениваются"),
        *analysis.settings.model_dump().items(),
        *(("Качество", w) for w in dataset.quality.warnings),
        *(
            (key, f"{filled}/{dataset.quality.accepted}")
            for key, filled in dataset.quality.coverage.items()
        ),
        *((code, name) for code, (name, _) in RULES.items()),
    ]
    write(book.create_sheet("Методика"), ("Правило", "Значение"), methods)
    return workbook_bytes(book)


def daily_series(analysis):
    dates, revenue, orders = [], [], []
    for day, (amount, count) in sorted(analysis.daily.items()):
        if dates and (day - dates[-1]).days > 1:
            missing = day.fromordinal(day.toordinal() - 1)
            dates.append(missing)
            revenue.append(float("nan"))
            orders.append(float("nan"))
        dates.append(day)
        revenue.append(amount)
        orders.append(count)
    return dates, revenue, orders


def png(figure):
    buffer = io.BytesIO()
    FigureCanvasAgg(figure).print_png(buffer)
    figure.clear()
    return buffer.getvalue()


def charts(analysis):
    with CHART_LOCK:
        period = labels(*analysis.period)
        figure = Figure(figsize=(8, 6), dpi=120, layout="constrained")
        axes = figure.subplots(2, 1, sharex=True)
        days, revenue, orders = daily_series(analysis)
        for ax, series, title, tint in zip(
            axes,
            (revenue, orders),
            (f"Выручка, {analysis.currency}", "Заказы, шт."),
            ("#135B83", "#197261"),
        ):
            ax.plot(days, series, color=tint, marker="o" if len(days) <= 30 else None)
            ax.set_title(title, loc="left")
            ax.grid(alpha=0.25)
        locator = mdates.AutoDateLocator()
        axes[-1].xaxis.set_major_locator(locator)
        axes[-1].xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
        figure.suptitle(f"{period}\nНаблюдаемые суммы; пропущенные дни разрывают линию")
        output = {"daily": png(figure)}
        figure = Figure(figsize=(8, 4), dpi=120, layout="constrained")
        ax = figure.subplots()
        items = sorted(
            analysis.products,
            key=lambda sku: (-analysis.metrics[analysis.products[sku]["revenue"]].value, sku),
        )[:5]
        sku_labels = [sku[:24].replace("$", "＄") for sku in items]
        ax.barh(
            range(len(items)),
            [analysis.metrics[analysis.products[sku]["revenue"]].value for sku in items],
            color="#135B83",
        )
        ax.set_yticks(range(len(items)), sku_labels)
        ax.invert_yaxis()
        ax.set_title(f"Топ SKU по выручке · {period}")
        ax.set_xlabel(analysis.currency)
        output["revenue"] = png(figure)
        drr = [
            (analysis.metrics[refs["drr"]].value, sku)
            for sku, refs in analysis.products.items()
            if analysis.metrics[refs["drr"]].value is not None
        ]
        if drr:
            items = sorted(drr, key=lambda item: (-item[0], item[1]))[:5]
            figure = Figure(figsize=(8, 4), dpi=120, layout="constrained")
            ax = figure.subplots()
            ax.barh(range(len(items)), [float(value) for value, _ in items], color="#A44D24")
            ax.set_yticks(range(len(items)), [sku[:24].replace("$", "＄") for _, sku in items])
            ax.invert_yaxis()
            ax.set_title(f"ДРР SKU с доступными данными · {period}")
            ax.set_xlabel("%")
            output["drr"] = png(figure)
    return output

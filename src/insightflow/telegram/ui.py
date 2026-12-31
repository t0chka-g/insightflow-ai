from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

MENU = (
    (("Загрузить отчёт", "m:upload"), ("Демо", "m:demo")),
    (("Последний отчёт", "m:last"), ("История", "m:reports")),
    (("Настройки", "m:settings"), ("Шаблон", "m:template")),
    (("Помощь", "m:help"),),
)
BACK = (("В меню", "m:start"),)
FIELD_NAMES = {
    "date": "Дата",
    "sku": "Артикул",
    "orders": "Заказы",
    "revenue": "Выручка",
    "ad_spend": "Расходы на рекламу",
    "stock": "Остаток",
    "units_sold": "Продано единиц",
    "product_name": "Название",
    "category": "Категория",
    "ad_revenue": "Выручка от рекламы",
}
SETTING_NAMES = {
    "drr_warning_pct": "ДРР: внимание, %",
    "drr_critical_pct": "ДРР: критический, %",
    "stock_warning_days": "Запас: внимание, дн.",
    "stock_critical_days": "Запас: критический, дн.",
    "sales_drop_pct": "Падение за день, %",
    "no_sales_days": "Без заказов, дн.",
}


def keyboard(*rows):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
            for row in rows
        ]
    )


def report_keyboard(report_id):
    return keyboard(
        (("Все сигналы", f"r:{report_id}:signals:0"), ("Excel", f"r:{report_id}:excel")),
        (("Графики", f"r:{report_id}:charts"), ("Спросить AI", f"r:{report_id}:ask")),
        (
            ("Повторить анализ", f"r:{report_id}:reanalyze"),
            ("Удалить отчёт", f"r:{report_id}:delete"),
        ),
        BACK,
    )

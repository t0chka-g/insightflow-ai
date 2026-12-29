import csv
import io
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal
from pathlib import PurePath

from insightflow.config import CURRENCIES, MAX_BYTES, MAX_COLS, MAX_ROWS
from insightflow.models import Dataset, Quality, Row

REQUIRED = ("date", "sku", "orders", "revenue")
ALIASES = {
    "date": ("дата", "дата отчёта"),
    "sku": ("артикул", "артикул продавца", "код товара"),
    "orders": ("заказы", "количество заказов"),
    "revenue": ("выручка", "сумма заказов"),
    "ad_spend": ("реклама", "расходы на рекламу", "затраты на рекламу"),
    "stock": ("остаток", "остатки", "остаток на складе"),
    "units_sold": ("продано штук", "проданные единицы"),
    "product_name": ("название товара", "наименование"),
    "category": ("категория",),
    "ad_revenue": ("выручка от рекламы",),
}
MONEY = {"revenue", "ad_spend", "ad_revenue"}
COUNTS = {"orders", "stock", "units_sold"}
SYMBOLS = {"₽": "RUB", "руб.": "RUB", "$": "USD", "€": "EUR", "₸": "KZT", "¥": "CNY"}
TABLE_LIMIT = MAX_ROWS + 10


class InvalidCell:
    """Spreadsheet cell without a usable value."""

    def __str__(self):
        return "[ошибка Excel]"


class ImportError(ValueError):
    """User-facing import error."""


def clean(value):
    return "".join(
        char for char in str(value) if unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
    ).strip()


def label(name):
    return clean(PurePath(name.replace(chr(92), "/")).name)[:128] or "Таблица"


def nonblank(value):
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def text_table(data, suffix):
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            content = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ImportError("Сохраните таблицу в UTF-8 или Windows-1251")
    if any(ord(char) < 32 and char not in "\r\n\t" for char in content) or re.match(
        r"\s*<\s*[!?a-zA-Z]", content
    ):
        raise ImportError("Ожидается текстовая таблица, без HTML и двоичных данных")
    candidates = []
    delimiters = ("\t",) if suffix == ".tsv" else (",", ";", "\t")
    limit_error = None
    for delimiter in delimiters:
        reader = csv.reader(io.StringIO(content, newline=""), delimiter=delimiter, strict=True)
        table = []
        try:
            for cells in reader:
                if any(map(nonblank, cells)):
                    if len(cells) > MAX_COLS or len(table) >= TABLE_LIMIT:
                        limit_error = ImportError("Лимит: 20 000 строк и 64 столбца")
                        break
                    table.append((reader.line_num, tuple(cells)))
            else:
                if table and max(len(cells) for _, cells in table) > 1:
                    candidates.append(table)
        except csv.Error:
            continue
    if len(candidates) > 1:
        recognized = [table for table in candidates if len(header_candidates(table)) == 1]
        if len(recognized) == 1:
            return recognized[0]
        raise ImportError("Разделитель неоднозначен. Сохраните файл как TSV или используйте шаблон")
    if not candidates:
        raise limit_error or ImportError(
            "Файл пуст или разделитель не распознан. Используйте шаблон"
        )
    return candidates[0]


def norm(value):
    return re.sub(r"[\s_\-]+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def recognize(headers):
    matches = {}
    for key, aliases in ALIASES.items():
        choices = {norm(name) for name in (key, *aliases)}
        indices = [index for index, name in enumerate(headers) if norm(name) in choices]
        if len(indices) == 1:
            matches[key] = indices[0]
    return matches


def header_candidates(table):
    return [
        number
        for number, cells in table
        if number <= 10
        and set(REQUIRED) <= recognize(tuple(clean(cell or "") for cell in cells)).keys()
    ]


def inspect(table, header_row=None):
    if not table:
        raise ImportError("Лист пуст")
    if header_row is None:
        candidates = header_candidates(table)
        if len(candidates) > 1:
            raise ImportError("Найдено несколько заголовков. Укажите номер строки")
        header_row = candidates[0] if candidates else table[0][0]
    for number, cells in table:
        if number == header_row:
            headers = tuple(clean("" if cell is None else cell) for cell in cells)
            if any(len(name) > 128 for name in headers):
                raise ImportError("Заголовок столбца длиннее 128 символов")
            return header_row, headers, recognize(headers)
    raise ImportError("Указанная строка заголовка пуста или отсутствует")


def parse_date(value, date_format=None, year=None):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if date_format:
        directives = set(re.findall(r"%%|%[A-Za-z]", date_format))
        if directives.isdisjoint({"%Y", "%y", "%G"}):
            if year is None:
                raise ValueError("укажите год явно")
            text, date_format = f"{text} {year}", f"{date_format} %Y"
        return datetime.strptime(text, date_format).date()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", text):
        return datetime.strptime(text, "%d.%m.%Y").date()
    if year and re.fullmatch(r"\d{1,2}\.\d{1,2}", text):
        return datetime.strptime(f"{text}.{year}", "%d.%m.%Y").date()
    raise ValueError("укажите полную дату ISO или явный формат и год")


def parse_number(value, key, currency):
    if isinstance(value, bool):
        raise ValueError("ожидается число")
    if isinstance(value, str):
        text = value.strip()
        for symbol, code in (*SYMBOLS.items(), *((code, code) for code in CURRENCIES)):
            if text.upper().startswith(symbol.upper()) or text.upper().endswith(symbol.upper()):
                if key not in MONEY or code != currency:
                    raise ValueError("валюта не совпадает с выбранной")
                text = (
                    text[len(symbol) :]
                    if text.upper().startswith(symbol.upper())
                    else text[: -len(symbol)]
                ).strip()
                break
        text = re.sub(r"[\u00a0\u202f]", " ", text)
        if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?: [0-9]{3})+)(?:[.,][0-9]+)?", text):
            raise ValueError("ожидается неотрицательное число")
        if re.search(r",[0-9]{3}$", text):
            raise ValueError("неоднозначная запятая, используйте пробел для тысяч")
        number = Decimal(text.replace(" ", "").replace(",", "."))
    else:
        try:
            number = Decimal(str(value))
        except ArithmeticError as exc:
            raise ValueError("ожидается число") from exc
    if not number.is_finite() or number < 0 or number > 10**12:
        raise ValueError("ожидается конечное неотрицательное число до 10¹²")
    if key in COUNTS:
        if number != number.to_integral_value():
            raise ValueError("ожидается целое число")
        return int(number)
    if number.as_tuple().exponent < -2:
        raise ValueError("допустимы до двух десятичных знаков")
    return number


def normalize(
    table,
    *,
    source,
    currency="RUB",
    sheet=None,
    header_row=None,
    mapping=None,
    date_format=None,
    year=None,
    warnings=(),
):
    if currency not in CURRENCIES:
        raise ImportError("Выберите поддерживаемую валюту")
    header, headers, detected = inspect(table, header_row)
    selected = detected | (mapping or {})
    if any(
        key not in ALIASES or type(index) is not int or not 0 <= index < len(headers)
        for key, index in selected.items()
    ) or len(set(selected.values())) != len(selected):
        raise ImportError("Проверьте поля и номера столбцов. Каждый столбец используется один раз")
    if missing := set(REQUIRED) - selected.keys():
        raise ImportError("Назначьте обязательные поля: " + ", ".join(sorted(missing)))
    raw = [(number, cells) for number, cells in table if number > header]
    if not raw or len(raw) > MAX_ROWS:
        raise ImportError("Нужно от 1 до 20 000 строк с данными")
    seen = {}
    errors = []
    error_count = duplicates = 0
    remarks = list(warnings)
    preamble = [(number, cells) for number, cells in table if number < header]
    for number, cells in preamble:
        try:
            parse_date(cells[selected["date"]], date_format, year)
            parse_number(cells[selected["orders"]], "orders", currency)
            parse_number(cells[selected["revenue"]], "revenue", currency)
            looks_like_sale = nonblank(cells[selected["sku"]])
        except (IndexError, ValueError):
            continue
        if looks_like_sale:
            raise ImportError(
                f"Строка {number} перед заголовком похожа на продажу. "
                "Поместите заголовок перед всеми строками данных"
            )
    if preamble:
        remarks.append(f"Строки до заголовка {header} пропущены как служебные")
    ignored = tuple(
        name or f"столбец {i + 1}" for i, name in enumerate(headers) if i not in selected.values()
    )
    if ignored:
        remarks.append("Неиспользуемые столбцы: " + ", ".join(ignored))
    numeric_sku = False
    delimited = PurePath(source).suffix.lower() in {".csv", ".tsv"}
    for number, cells in raw:
        extra = cells[len(headers) :]
        if extra and (delimited or any(map(nonblank, extra))):
            error_count += 1
            if len(errors) < 10:
                hint = (
                    "Проверьте разделитель и кавычки вокруг чисел с запятой"
                    if delimited
                    else "Добавьте заголовки для заполненных столбцов"
                )
                errors.append(f"Строка {number}: больше столбцов, чем в заголовке. {hint}")
            continue
        values = {}
        row_invalid = False
        for key, index in selected.items():
            value = cells[index] if index < len(cells) else None
            try:
                if isinstance(value, InvalidCell):
                    raise ValueError("ошибка Excel или отсутствует кэш формулы, вставьте значение")
                if not nonblank(value):
                    if key in REQUIRED:
                        raise ValueError("обязательное значение отсутствует")
                    continue
                if key == "date":
                    values[key] = parse_date(value, date_format, year)
                elif key in MONEY or key in COUNTS:
                    values[key] = parse_number(value, key, currency)
                else:
                    if key == "sku":
                        if isinstance(value, bool) or isinstance(value, date):
                            raise ValueError("артикул должен быть текстом или числом")
                        if isinstance(value, float) and value.is_integer():
                            value = int(value)
                        numeric_sku |= not isinstance(value, str)
                    value = clean(unicodedata.normalize("NFKC", str(value)))
                    if not value or len(value) > (128 if key == "sku" else 256):
                        raise ValueError("пустое или слишком длинное текстовое поле")
                    values[key] = value
            except ValueError as exc:
                row_invalid = True
                error_count += 1
                if len(errors) < 10:
                    detail = "некорректная дата, проверьте формат и год" if key == "date" else exc
                    errors.append(f"Строка {number}, {key}: {detail}")
        if row_invalid:
            continue
        row = Row(**values)
        pair = row.date, row.sku
        if pair not in seen:
            seen[pair] = row
        elif seen[pair] == row:
            duplicates += 1
        else:
            error_count += 1
            if len(errors) < 10:
                errors.append(f"Строка {number}: конфликт строк с одинаковой датой и SKU")
    if errors:
        raise ImportError(f"Ошибок: {error_count}\n" + "\n".join(errors))
    if duplicates:
        remarks.append(f"Удалено точных дублей: {duplicates}")
    if numeric_sku:
        remarks.append("Числовые SKU могли утратить ведущие нули")
    rows = tuple(seen[pair] for pair in sorted(seen))
    dates = len({row.date for row in rows})
    span = (rows[-1].date - rows[0].date).days + 1
    sku_count = len({row.sku for row in rows})
    if len(rows) < span * sku_count:
        remarks.append("Неполное покрытие дат/SKU: суммы только по наблюдаемым строкам")
    quality = Quality(
        read=len(raw),
        accepted=len(rows),
        duplicates=duplicates,
        ignored=ignored,
        coverage={key: sum(getattr(row, key) is not None for row in rows) for key in ALIASES},
        dates_observed=dates,
        dates_expected=span,
        warnings=tuple(remarks),
    )
    return Dataset(
        source=label(source),
        sheet=sheet,
        currency=currency,
        rows=rows,
        mapping={key: headers[i] or f"столбец {i + 1}" for key, i in selected.items()},
        quality=quality,
    )


def csv_dataset(data, source, **options):
    if len(data) > MAX_BYTES:
        raise ImportError("Файл превышает лимит 5 МиБ")
    return normalize(text_table(data, PurePath(source).suffix.lower()), source=source, **options)

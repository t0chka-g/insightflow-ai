import io
import posixpath
import re
from contextlib import contextmanager
from pathlib import PurePath
from struct import error as StructError
from zipfile import BadZipFile, ZipFile

import xlrd
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import iterparse
from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string
from openpyxl.utils.exceptions import InvalidFileException
from xlrd.compdoc import CompDocError

from insightflow.config import MAX_BYTES, MAX_COLS, MAX_SHEETS
from insightflow.ingestion import TABLE_LIMIT, ImportError, InvalidCell, nonblank, text_table

OLE = bytes.fromhex("D0CF11E0A1B11AE1")
CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,5})")
MAX_ROW_POSITION = TABLE_LIMIT + 500
READ_ERRORS = (
    BadZipFile,
    CompDocError,
    StructError,
    DefusedXmlException,
    InvalidFileException,
    xlrd.XLRDError,
    KeyError,
    TypeError,
    IndexError,
    OSError,
    SyntaxError,
    EOFError,
    ValueError,
)


def guard_xml(stream):
    row_number = 0
    last_column = 0
    root = None
    sheet_data = None
    for event, elem in iterparse(stream, events=("start", "end")):
        tag = elem.tag.rsplit("}", 1)[-1]
        if root is None:
            root = elem
        if tag == "sheetData" and event == "start":
            sheet_data = elem
        if tag == "row" and event == "start":
            next_row = int(elem.get("r", row_number + 1))
            if not row_number < next_row <= MAX_ROW_POSITION:
                raise ImportError("XLSX: слишком разреженные строки или неверный порядок строк")
            row_number = next_row
            last_column = 0
        if tag == "c" and event == "start":
            if ref := elem.get("r"):
                match = CELL.fullmatch(ref)
                if not match or int(match[2]) != row_number:
                    raise ImportError("XLSX: неверный адрес ячейки")
                column = column_index_from_string(match[1])
            else:
                column = last_column + 1
            if not last_column < column <= MAX_COLS:
                raise ImportError("XLSX: предел 64 столбца и последовательные координаты")
            last_column = column
        if tag == "row" and event == "end" and sheet_data is not None:
            sheet_data.remove(elem)
        if event == "end":
            elem.clear()


def guard_zip(data):
    with ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        names = {member.filename for member in members}
        if (
            len(members) > 2000
            or len(names) != len(members)
            or sum(member.file_size for member in members) > 50 * 1024**2
        ):
            raise ImportError("XLSX превышает безопасные лимиты распаковки")
        for member in members:
            name = member.filename
            if (
                member.flag_bits & 1
                or name.startswith("/")
                or chr(92) in name
                or ":" in name
                or ".." in name.split("/")
                or posixpath.normpath(name).startswith("../")
            ):
                raise ImportError("XLSX содержит небезопасную запись ZIP")
            lower = name.lower()
            if "vbaproject" in lower or lower.startswith(("xl/externallinks/", "xl/embeddings/")):
                raise ImportError("Сохраните XLSX без макросов, вложений и внешних связей")
        if not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
            raise ImportError("Файл не является книгой XLSX")
        with archive.open("[Content_Types].xml") as stream:
            if b"macroenabled" in stream.read().lower():
                raise ImportError("Книги с макросами не поддерживаются")


@contextmanager
def workbook(data, suffix):
    if suffix == ".xlsx" and data.startswith(b"PK\x03\x04"):
        guard_zip(data)
        book = load_workbook(io.BytesIO(data), read_only=True, keep_links=False, data_only=False)
        try:
            if len(book.sheetnames) > MAX_SHEETS:
                raise ImportError("Лимит: 20 листов")
            # Audit the paths chosen by openpyxl from workbook relationships.
            with ZipFile(io.BytesIO(data)) as archive:
                for sheet in book.worksheets:
                    with archive.open(sheet._worksheet_path) as xml:
                        guard_xml(xml)
                    sheet.reset_dimensions()
            yield book
        finally:
            book.close()
    elif suffix == ".xls" and data.startswith(OLE):
        book = xlrd.open_workbook(file_contents=data, on_demand=True, formatting_info=True)
        try:
            if book.nsheets > MAX_SHEETS:
                raise ImportError("Лимит: 20 листов")
            yield book
        finally:
            book.release_resources()
    else:
        raise ImportError("Содержимое не соответствует формату Excel")


def has_data(sheet, suffix):
    if suffix == ".xlsx":
        return any(any(map(nonblank, row)) for row in sheet.values)
    check_xls(sheet)
    return any(any(map(nonblank, sheet.row_values(i))) for i in range(sheet.nrows))


def check_xls(sheet):
    if sheet.nrows > MAX_ROW_POSITION or sheet.ncols > MAX_COLS:
        raise ImportError("XLS превышает лимит строк или столбцов")


def sheets(data, source):
    suffix = PurePath(source).suffix.lower()
    if len(data) > MAX_BYTES:
        raise ImportError("Файл превышает лимит 5 МиБ")
    if suffix in (".csv", ".tsv"):
        return (None,)
    try:
        with workbook(data, suffix) as book:
            options = (
                book.worksheets
                if suffix == ".xlsx"
                else (book.sheet_by_index(i) for i in range(book.nsheets))
            )
            result = tuple(
                (sheet.title if suffix == ".xlsx" else sheet.name)
                for sheet in options
                if has_data(sheet, suffix)
            )
    except ImportError:
        raise
    except READ_ERRORS as exc:
        raise ImportError("Excel не читается. Сохраните новую копию или экспортируйте CSV") from exc
    if not result:
        raise ImportError("Книга не содержит непустых листов")
    return result


def formatted(value, number_format):
    if (
        type(value) in (float, int)
        and float(value).is_integer()
        and value >= 0
        and re.fullmatch("0{2,128}", number_format or "")
    ):
        return str(int(value)).zfill(len(number_format))
    return value


def xlsx_rows(source_sheet, cached_sheet):
    for number, (row, cached) in enumerate(
        zip(source_sheet.iter_rows(), cached_sheet.iter_rows()), 1
    ):
        cells = []
        formula_columns = set()
        for index, cell in enumerate(row):
            value = cell.value
            if cell.data_type == "f":
                formula_columns.add(index)
                cached_cell = cached[index] if index < len(cached) else None
                value = cached_cell.value if cached_cell is not None else None
                if value is None or cached_cell.data_type == "e":
                    value = InvalidCell()
            elif cell.data_type == "e":
                value = InvalidCell()
            cells.append(formatted(value, getattr(cell, "number_format", None)))
        if any(map(nonblank, cells)):
            yield number, tuple(cells), formula_columns


def xls_rows(book, sheet):
    check_xls(sheet)
    for index in range(sheet.nrows):
        cells = []
        for column, cell in enumerate(sheet.row(index)):
            value = cell.value
            if cell.ctype == xlrd.XL_CELL_DATE:
                value = xlrd.xldate_as_datetime(value, book.datemode)
            elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                value = bool(value)
            elif cell.ctype == xlrd.XL_CELL_ERROR:
                value = InvalidCell()
            if cell.ctype == xlrd.XL_CELL_NUMBER:
                style = book.xf_list[sheet.cell_xf_index(index, column)]
                number_format = book.format_map.get(style.format_key)
                value = formatted(value, number_format.format_str if number_format else None)
            cells.append(value)
        if any(map(nonblank, cells)):
            yield index + 1, tuple(cells), set()


def read_table(data, source, sheet=None):
    if len(data) > MAX_BYTES:
        raise ImportError("Файл превышает лимит 5 МиБ")
    suffix = PurePath(source).suffix.lower()
    if suffix in (".csv", ".tsv"):
        return text_table(data, suffix), ()
    if sheet is None:
        raise ImportError("Выберите лист")
    try:
        with workbook(data, suffix) as book:
            if suffix == ".xlsx":
                cached = load_workbook(
                    io.BytesIO(data), read_only=True, data_only=True, keep_links=False
                )
                try:
                    cached[sheet].reset_dimensions()
                    return collect(xlsx_rows(book[sheet], cached[sheet]), xlsx=True)
                finally:
                    cached.close()
            return collect(xls_rows(book, book.sheet_by_name(sheet)), xlsx=False)
    except ImportError:
        raise
    except READ_ERRORS as exc:
        raise ImportError("Лист не читается. Сохраните копию или экспортируйте CSV") from exc


def collect(rows, *, xlsx):
    table = []
    used_cache = False
    for number, cells, formulas in rows:
        if len(table) >= TABLE_LIMIT:
            raise ImportError("Лимит: 20 000 строк с данными")
        used_cache |= bool(formulas)
        table.append((number, cells))
    warning = (
        "Формулы XLSX не исполняются. Используется сохранённый кэш. "
        "Если расчёт не сохранён, вставьте значения."
    )
    return table, (warning,) if xlsx and used_cache else ()

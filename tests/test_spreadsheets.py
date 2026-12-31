from datetime import date
from io import BytesIO
from zipfile import ZipFile

import pytest
import xlwt
from openpyxl import Workbook

from insightflow.ingestion import ImportError, normalize
from insightflow.spreadsheets import read_table, sheets


def make_xlsx():
    book = Workbook()
    book.active.title = "Инструкция"
    book.active.append(["Заголовок"])
    sheet = book.create_sheet("Данные")
    sheet.append(["Инструкция"])
    sheet.append(["Дата", "Артикул", "Количество заказов", "Выручка"])
    sheet.append([date(2026, 12, 26), 12, 4, 500])
    sheet["B3"].number_format = "00000"
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_excel_and_tsv():
    xlsx = make_xlsx()
    assert sheets(xlsx, "x.xlsx") == ("Инструкция", "Данные")
    table, warnings = read_table(xlsx, "x.xlsx", "Данные")
    data = normalize(table, source="x.xlsx", warnings=warnings)
    assert data.rows[0].sku == "00012"
    assert data.rows[0].date == date(2026, 12, 26)
    assert "служебные" in data.quality.warnings[0]
    xls = xlwt.Workbook()
    sheet = xls.add_sheet("Один")
    for r, values in enumerate(
        (("date", "sku", "orders", "revenue"), ("2026-01-01", "004", 2, 20))
    ):
        for c, value in enumerate(values):
            sheet.write(r, c, value)
    buffer = BytesIO()
    xls.save(buffer)
    table, _ = read_table(buffer.getvalue(), "old.xls", "Один")
    assert normalize(table, source="old.xls").rows[0].sku == "004"
    table, _ = read_table(b"date\tsku\torders\trevenue\n2026-01-01\tA\t1\t2", "x.tsv")
    assert normalize(table, source="x.tsv").rows[0].revenue == 2


def test_ambiguous_mapping_and_size():
    table, _ = read_table(b"date,sku,orders,orders,revenue\n2026-01-01,A,2,3,200", "x.csv")
    with pytest.raises(ImportError, match="orders"):
        normalize(table, source="x.csv")
    assert normalize(table, source="x.csv", mapping={"orders": 3}).rows[0].orders == 3
    with pytest.raises(ImportError, match="5 МиБ"):
        sheets(b"x" * (5 * 1024**2 + 1), "x.csv")


def test_bad_excel_zip_and_formula():
    with pytest.raises(ImportError, match="формату"):
        sheets(b"date,sku,orders,revenue", "x.xlsx")
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("../bad", "x")
    with pytest.raises(ImportError, match="небезопасную"):
        sheets(buffer.getvalue(), "x.xlsx")
    book = Workbook()
    book.active.append(["date", "sku", "orders", "revenue"])
    book.active.append(["2026-01-01", "A", 2, "=1+2"])
    buffer = BytesIO()
    book.save(buffer)
    table, warnings = read_table(buffer.getvalue(), "x.xlsx", "Sheet")
    assert warnings and "кэш" in warnings[0]
    with pytest.raises(ImportError, match="кэш формулы"):
        normalize(table, source="x.xlsx", warnings=warnings)


def test_xlsx_does_not_trust_dimension():
    book = Workbook()
    book.active["XFD1"] = "SKU"
    buffer = BytesIO()
    book.save(buffer)
    with pytest.raises(ImportError, match="64"):
        sheets(buffer.getvalue(), "x.xlsx")


def test_truncated_legacy_workbook_gets_helpful_import_error():
    from insightflow.spreadsheets import OLE

    for operation in (
        lambda: sheets(OLE, "broken.xls"),
        lambda: read_table(OLE, "broken.xls", "Лист"),
    ):
        with pytest.raises(ImportError, match="не читается"):
            operation()

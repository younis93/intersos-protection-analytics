from datetime import date
from io import BytesIO
from pathlib import Path
import re
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .file_security import validate_xlsx_archive


HEADERS = (
    "month", "location", "population type", "indicators", "data provided", "indicator value",
    *(f"{sex} ({age} years)" for sex in ("males", "females")
      for age in ("0-4", "5-11", "12-17", "18-59", "60+")),
    "total per month",
)
IDP_CODES = {"IND26-26", "IND26-27", "IND26-28", "IND26-29"}
REFUGEE_CODES = {"IND26-08", "IND26-15", "IND26-16", "IND26-18", "IND26-19", "IND26-20"}


def _code(value):
    return str(value or "").partition("|")[0].strip().upper()


def _count(value, row_number):
    if value is None or str(value).strip().lower() in {"", "(blank)"}:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        numeric = -1.0
    if not numeric.is_integer() or numeric < 0:
        raise ValueError(f"Invalid count on Activity Info row {row_number}.")
    return int(numeric)


def parse_activity_info_workbook(raw: bytes, filename: str) -> dict:
    validate_xlsx_archive(raw)
    try:
        workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except (OSError, BadZipFile, InvalidFileException, KeyError) as exc:
        raise ValueError("Unable to read the Activity Info workbook.") from exc
    try:
        for sheet in workbook.worksheets:
            rows = sheet.values
            columns = {str(value).strip().lower(): index for index, value in enumerate(next(rows, ()))}
            origin_column = columns.get("country of origin", columns.get("county of origin"))
            if origin_column is not None and all(header in columns for header in HEADERS):
                break
        else:
            raise ValueError("Choose an Activity Info export with reporting dimensions, indicator values and age breakdown columns.")

        values = {}
        months = set()
        for row_number, row in enumerate(rows, 2):
            def value(header):
                index = columns[header]
                return row[index] if index < len(row) else None

            indicator = _code(value("indicators"))
            location = _code(value("location"))
            population = _code(value("population type"))
            origin = _code(row[origin_column] if origin_column < len(row) else None)
            if indicator in IDP_CODES and population == "PT02" and origin == "COO07" and location == "IQ":
                location = "AMAL"
            elif not (indicator in REFUGEE_CODES and population == "PT01" and origin == "COO09" and re.fullmatch(r"IQG\d{2}", location)):
                continue
            raw_month = value("month")
            month = raw_month.strftime("%Y-%m") if isinstance(raw_month, date) else str(raw_month or "").strip()
            if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
                raise ValueError(f"Invalid month on Activity Info row {row_number}.")
            months.add(month)
            if str(value("data provided")).strip().lower() not in {"true", "yes", "1"}:
                continue
            key = (month, location, indicator)
            if key in values:
                raise ValueError(f"Duplicate Activity Info entry for {month}, {location}, {indicator}.")
            if indicator == "IND26-29":
                count = _count(value("indicator value"), row_number)
                cells = [count if count is not None else _count(value("total per month"), row_number)]
            else:
                cells = [_count(value(header), row_number) for header in HEADERS[6:]]
            values[key] = cells

        if not months:
            raise ValueError("No supported Activity Info indicators were found in this workbook.")
        return {
            "filename": Path(filename).name,
            "months": sorted(months),
            "reportedMonths": sorted({key[0] for key, cells in values.items() if any(cell is not None for cell in cells)}),
            "rows": [
                {"month": month, "location": location, "indicator": indicator, "values": cells}
                for (month, location, indicator), cells in values.items()
            ],
        }
    finally:
        workbook.close()

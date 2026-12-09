"""Deterministic CSV/XLSX ingestion, normalization, reconciliation contracts, and holdout checks."""

import base64
import csv
import datetime
import io
import itertools
import re
import time
import zipfile
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_BYTES, MAX_ROWS, MAX_COLS = 524288, 2000, 64
ID_COLUMNS = ("order_id", "transaction_id", "invoice_id", "id")
SUGGESTED_ID_COLUMNS = ("order number", "order_no", "transaction reference", "txn_ref", "invoice no", "invoice no.", "invoice_no")
MAJOR_AMOUNT_COLUMNS = ("amount", "total", "value")
MINOR_AMOUNT_UNITS: dict[str, tuple[str, int]] = {
    "amount_paise": ("paise", 100),
    "amount (paise)": ("paise", 100),
    "paise": ("paise", 100),
    "amount_cents": ("cents", 100),
    "cents": ("cents", 100),
}
SUGGESTED_AMOUNT_COLUMNS = ("order amount", "gross amount", "net amount", "payment amount", "total amount")
CURRENCY_COLUMNS = (
    "currency",
    "currency_code",
    "curr",
    "ccy",
    "transaction_currency",
    "transaction_ccy",
    "ccy_code",
    "currency_iso",
    "currency_iso_code",
    "iso_currency",
    "iso_currency_code",
    "settlement_currency",
    "payment_currency",
)
SUGGESTED_CURRENCY_COLUMNS = ("currency_name", "currency_type")
UNIT_COLUMNS = ("amount_unit", "amount_units", "minor_unit", "currency_unit", "amount_scale")
NON_MONETARY_UNITS = {
    "kg", "kgs", "g", "gram", "grams", "l", "litre", "litres", "liter", "liters",
    "ml", "piece", "pieces", "pcs", "pc", "unit", "units", "box", "boxes", "item", "items", "qty",
}
MONETARY_UNIT_ALIASES = {
    "paise": "paise",
    "paisa": "paise",
    "cent": "cents",
    "cents": "cents",
    "rupee": "major",
    "rupees": "major",
    "inr": "major",
    "dollar": "major",
    "dollars": "major",
    "usd": "major",
    "eur": "major",
    "gbp": "major",
    "major": "major",
}
DATE_GROUPS: dict[str, str] = {
    "transaction_date": "transaction_date",
    "txn_date": "transaction_date",
    "transaction_timestamp": "transaction_date",
    "transaction_time": "transaction_date",
    "event_time": "transaction_date",
    "order_date": "order_date",
    "created_at": "created_at",
    "created_timestamp": "created_at",
    "updated_at": "updated_at",
    "settlement_date": "settlement_date",
    "settled_at": "settlement_date",
    "paid_at": "paid_at",
    "payment_date": "paid_at",
    "processed_at": "processed_at",
    "booked_at": "booked_at",
    "timestamp": "timestamp",
    "date": "date",
}


def _norm_header(name: str) -> str:
    """Normalize header names consistently across separators and case."""
    cleaned = re.sub(r"[().]", " ", name.lower())
    return re.sub(r"[\s_\-]+", "_", cleaned).strip("_")


ISO_CURRENCIES = {"USD", "INR", "EUR", "GBP", "CAD", "AUD", "SGD", "JPY", "CHF"}
SYMBOL_CURRENCIES = {"₹": "INR", "€": "EUR", "£": "GBP", "¥": "JPY"}
AMBIGUOUS_SYMBOLS = {"$"}
ALL_REPAIRS = ("Trim identifier", "Normalize amounts", "Standardize ISO dates", "Remove exact duplicates")


def _rows_from_reader(reader: Any) -> list[dict[str, str]]:
    """Validate tabular boundaries and return row dictionaries from a reader iterator."""
    values: list[list[str]] = []
    try:
        for row in reader:
            if len(values) > MAX_ROWS or len(row) > MAX_COLS:
                raise ValueError("Maximum 2,000 rows and 64 columns.")
            values.append(["" if x is None else str(x) for x in row])
    except csv.Error as error:
        raise ValueError("Malformed CSV quoting.") from error
    if len(values) < 2:
        raise ValueError("The file needs a header and at least one data row.")
    headers = [k.strip() for k in values[0]]
    if not all(headers) or len(set(headers)) != len(headers) or any(len(k) > 128 for k in headers):
        raise ValueError("Use distinct, nonempty headers under 129 characters.")
    if any(len(row) != len(headers) for row in values[1:]):
        raise ValueError("A row has a different number of cells than the header.")
    return [dict(zip(headers, row, strict=True)) for row in values[1:]]


def ingest_text(text: str) -> list[dict[str, str]]:
    """Parse bounded UTF-8 inline CSV text into row dictionaries."""
    raw = text.encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Inline CSV must be under 512 KiB.")
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    return _rows_from_reader(reader)


def _validate_xlsx_archive(raw: bytes) -> None:
    """Reject ZIP bombs and unsafe XML entities in XLSX workbooks before loading."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if len(archive.infolist()) > 150 or sum(x.file_size for x in archive.infolist()) > 3000000:
            raise ValueError("Workbook exceeds expanded size limit.")
        for entry in archive.namelist():
            if not entry.endswith((".xml", ".rels")):
                continue
            xml = archive.read(entry).lower()
            if b"<!doctype" in xml or b"<!entity" in xml or b"\x00" in xml:
                raise ValueError("Unsupported workbook XML.")


def _ingest_xlsx(raw: bytes) -> list[dict[str, str]]:
    """Safely open and extract the active sheet from a validated XLSX payload."""
    from openpyxl import load_workbook

    _validate_xlsx_archive(raw)
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        sheet = book.active
        if sheet is None:
            raise ValueError("Workbook has no active sheet.")
        sheet.reset_dimensions()
        return _rows_from_reader(sheet.values)
    finally:
        book.close()


def ingest(file: dict[str, Any]) -> list[dict[str, str]]:
    """Decode and ingest a base64-encoded CSV or XLSX upload payload."""
    if not isinstance(file, dict) or not isinstance(file.get("name"), str) or not isinstance(file.get("data"), str):
        raise ValueError("Select a CSV or XLSX file.")
    raw = base64.b64decode(file["data"], validate=True)
    if len(raw) > MAX_BYTES:
        raise ValueError("Each file must be under 512 KiB.")
    name_lower = file["name"].lower()
    if name_lower.endswith(".csv"):
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        return _rows_from_reader(reader)
    if name_lower.endswith(".xlsx"):
        return _ingest_xlsx(raw)
    raise ValueError("Select a CSV or XLSX file.")


def numeric(value: str) -> Decimal | None:
    """Parse canonical signed decimal strings without floating-point coercion."""
    stripped = value.strip()
    if not re.fullmatch(r"[+-]?\d{1,16}(?:\.\d{1,8})?", stripped):
        return None
    try:
        return Decimal(stripped)
    except InvalidOperation:
        return None


def _strip_money_decorators(raw: str) -> tuple[str, str | None, str | None, str | None]:
    """Extract optional ISO codes, sign, currency symbol, and remaining numeric body."""
    found_code: str | None = None
    found_symbol: str | None = None
    body = raw
    m_prefix = re.match(r"^(USD|INR|EUR|GBP|CAD|AUD|SGD|JPY|CHF)\b\s*(.*)$", body, flags=re.IGNORECASE)
    if m_prefix:
        found_code, body = m_prefix.group(1).upper(), m_prefix.group(2).strip()
    m_suffix = re.match(r"^(.*?)\s*\b(USD|INR|EUR|GBP|CAD|AUD|SGD|JPY|CHF)$", body, flags=re.IGNORECASE)
    if m_suffix:
        code = m_suffix.group(2).upper()
        if found_code and found_code != code:
            return "", None, None, f"Conflicting currency codes in cell ({found_code} vs {code})."
        found_code, body = code, m_suffix.group(1).strip()

    sign = ""
    if body.startswith(("+", "-")):
        sign, body = body[0], body[1:].strip()
    for sym in (*SYMBOL_CURRENCIES, *AMBIGUOUS_SYMBOLS):
        if body.startswith(sym):
            found_symbol, body = sym, body[len(sym):].strip()
            break
    if not sign and body.startswith(("+", "-")):
        sign, body = body[0], body[1:].strip()
    return sign + body if body else "", found_code, found_symbol, (None if body else "Amount contains no numeric digits.")


def _resolve_cell_currency(
    found_code: str | None,
    found_symbol: str | None,
    declared_currency: str | None,
) -> tuple[str | None, str | None]:
    """Resolve explicit vs symbol-derived currency without guessing ambiguous '$'."""
    resolved = found_code
    if found_symbol in SYMBOL_CURRENCIES:
        sym_code = SYMBOL_CURRENCIES[found_symbol]
        if resolved and resolved != sym_code:
            return None, f"Symbol {found_symbol} conflicts with {resolved}."
        resolved = sym_code
    elif found_symbol in AMBIGUOUS_SYMBOLS and not resolved:
        decl = declared_currency.strip().upper() if declared_currency else ""
        if decl in ISO_CURRENCIES:
            resolved = decl
        else:
            return "AMBIGUOUS:$", "Dollar sign '$' is ambiguous (USD/CAD/AUD/SGD) without explicit currency column."
    return resolved, None


def parse_money_cell(value: str, declared_currency: str | None = None) -> tuple[Decimal | None, str | None, str | None, str | None]:
    """Parse formatted currency amounts into exact Decimal magnitude plus currency status."""
    raw = str(value).strip()
    if not raw:
        return None, None, None, "Empty amount value."
    if numeric(raw) is not None:
        return numeric(raw), None, raw, None

    signed_body, found_code, found_symbol, strip_err = _strip_money_decorators(raw)
    if strip_err:
        return None, None, None, strip_err

    sign = signed_body[0] if signed_body.startswith(("+", "-")) else ""
    body = signed_body[1:] if sign else signed_body
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,8})?", body) or re.fullmatch(r"\d{1,16}(?:\.\d{1,8})?", body):
        normalized = sign + body.replace(",", "")
        dec = numeric(normalized)
        if dec is None:
            return None, None, None, "Numeric overflow or invalid decimal."
        resolved, ccy_err = _resolve_cell_currency(found_code, found_symbol, declared_currency)
        if ccy_err and resolved != "AMBIGUOUS:$":
            return None, None, None, ccy_err
        if ccy_err == "Dollar sign '$' is ambiguous (USD/CAD/AUD/SGD) without explicit currency column.":
            return dec, "AMBIGUOUS:$", normalized, ccy_err
        decl = declared_currency.strip().upper() if declared_currency else ""
        if resolved and decl and resolved != decl:
            return dec, resolved, normalized, f"Cell currency {resolved} disagrees with column currency {decl}."
        return dec, resolved, normalized, None

    if re.fullmatch(r"\d{1,3}(?:\.\d{3})*,\d{1,2}", body) or re.fullmatch(r"\d+,\d{1,2}", body):
        return None, None, None, "Ambiguous comma/decimal separator requires explicit locale format."
    return None, None, None, "Unsupported amount format."


def clean_amount_text(value: str, declared_currency: str | None = None) -> str | None:
    """Normalize valid formatted numbers to decimal strings when currency is already explicit."""
    dec, resolved_ccy, normalized, err = parse_money_cell(value, declared_currency=declared_currency)
    if dec is None or normalized is None or err:
        return None
    if resolved_ccy and not (declared_currency and declared_currency.strip()):
        return None
    return normalized if normalized != value else None


def amount_unit_for_column(col_name: str | None) -> str:
    """Infer minor vs major amount scale from an amount column header."""
    if not col_name:
        return "unknown"
    low = col_name.lower().strip()
    if low in MINOR_AMOUNT_UNITS:
        return MINOR_AMOUNT_UNITS[low][0]
    if "paise" in low:
        return "paise"
    if "cent" in low:
        return "cents"
    return "major"


def _date_columns(rows: list[dict[str, str]]) -> list[str]:
    """Identify recognized date/timestamp columns without blindly claiming generic _at headers."""
    if not rows:
        return []
    return [
        key for key in rows[0]
        if _norm_header(key) in DATE_GROUPS or "date" in key.lower() or "timestamp" in key.lower()
    ]


def _unmapped_temporal_candidates(rows: list[dict[str, str]], recognized: list[str]) -> list[str]:
    """Detect unrecognized *_at or *_time headers that require explicit user mapping."""
    if not rows:
        return []
    rec_set = set(recognized)
    return [key for key in rows[0] if key not in rec_set and (_norm_header(key).endswith("_at") or _norm_header(key).endswith("_time"))]


def _semantic_date_group(col_name: str) -> str:
    """Map temporal header aliases to their canonical event role."""
    norm = _norm_header(col_name)
    return DATE_GROUPS.get(norm, norm)


def _parse_iso_timestamp(s: str) -> tuple[str | None, str | None]:
    """Parse ISO-8601 timestamps and normalize timezone-aware values to UTC."""
    try:
        iso_candidate = s.replace(" ", "T")
        if iso_candidate.endswith("Z"):
            iso_candidate = iso_candidate[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is not None:
            return dt.astimezone(datetime.UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"), None
        return dt.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%S"), None
    except ValueError:
        return None, f"Invalid calendar timestamp '{s}'."


def _parse_slash_date(s: str, a: int, b: int, y: int, locale: str | None) -> tuple[str | None, str | None]:
    """Parse slash/dot/dash calendar dates without guessing ambiguous DD/MM vs MM/DD."""
    if a > 12 and 1 <= b <= 12:
        d, mo = a, b
    elif b > 12 and 1 <= a <= 12:
        mo, d = a, b
    elif (a == b and 1 <= a <= 12) or locale == "dayfirst":
        d, mo = a, b
    elif locale == "monthfirst":
        mo, d = a, b
    else:
        return None, f"Ambiguous date '{s}' requires explicit locale (DD/MM/YYYY vs MM/DD/YYYY)."
    try:
        return datetime.date(y, mo, d).isoformat(), None
    except ValueError:
        return None, f"Invalid calendar date '{s}'."


def parse_date_or_timestamp(value: str, locale: str | None = None) -> tuple[str | None, str | None]:
    """Parse dates or timestamps strictly, rejecting invalid calendar dates or ambiguous locales."""
    s = value.strip()
    if not s:
        return None, "Empty date value."
    if re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?", s):
        return _parse_iso_timestamp(s)
    m_iso = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return datetime.date(y, mo, d).isoformat(), None
        except ValueError:
            return None, f"Invalid calendar date '{s}'."
    m_slash = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
    if m_slash:
        return _parse_slash_date(s, int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3)), locale)
    return None, f"Unsupported date format '{s}'."


def _infer_dayfirst(values: list[str], locale: str | None = None) -> bool | None:
    """Infer unambiguous DD/MM vs MM/DD preference across column values when unconfigured."""
    if locale == "dayfirst":
        return True
    if locale == "monthfirst":
        return False
    day_votes = 0
    month_votes = 0
    for v in values:
        m_slash = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", v.strip())
        if not m_slash:
            continue
        a, b = int(m_slash.group(1)), int(m_slash.group(2))
        if a > 12 and 1 <= b <= 12:
            day_votes += 1
        elif b > 12 and 1 <= a <= 12:
            month_votes += 1
    if day_votes and not month_votes:
        return True
    if month_votes and not day_votes:
        return False
    return None


def normalize_date_value(value: str, dayfirst: bool | None) -> str | None:
    """Normalize a date or timestamp value to canonical ISO-8601 when unambiguous."""
    locale = "dayfirst" if dayfirst is True else ("monthfirst" if dayfirst is False else None)
    parsed, err = parse_date_or_timestamp(value, locale=locale)
    if err or parsed is None or parsed == value:
        return None
    return parsed


def _resolve_currency_columns(rows: list[dict[str, str]]) -> tuple[str | None, list[str], str | None]:
    """Identify ISO-validated currency columns, conflicts, and non-ISO candidates."""
    if not rows:
        return None, [], None
    recognized: list[str] = []
    suggested: str | None = None
    for key in rows[0]:
        norm = _norm_header(key)
        if norm in CURRENCY_COLUMNS:
            recognized.append(key)
        elif norm in SUGGESTED_CURRENCY_COLUMNS:
            vals = [r[key].strip().upper() for r in rows if r[key].strip()]
            if vals and all(v in ISO_CURRENCIES for v in vals):
                recognized.append(key)
            elif suggested is None:
                suggested = key
    primary = recognized[0] if recognized else None
    conflicts = recognized if len(recognized) > 1 else []
    return primary, conflicts, suggested


def _parse_unit_column_values(rows: list[dict[str, str]], ucol: str) -> tuple[str, str | None, str | None]:
    """Validate values in an explicit monetary unit column without guessing mixed scales."""
    vals = [r[ucol].strip().lower() for r in rows if r[ucol].strip()]
    if not vals:
        return "unknown", ucol, f"Unit column '{ucol}' has no values."
    mapped = {MONETARY_UNIT_ALIASES.get(v) for v in vals}
    if None in mapped:
        bad = sorted({v for v in vals if v not in MONETARY_UNIT_ALIASES})
        return "unknown", ucol, f"Unrecognized monetary unit values in '{ucol}': {bad}"
    if len(mapped) > 1:
        return "mixed", ucol, f"Mixed monetary units in '{ucol}': {sorted(x for x in mapped if x)}"
    return next(iter(mapped)) or "unknown", ucol, None


def _resolve_unit_contract(
    rows: list[dict[str, str]],
    amt_col: str | None,
    declared_unit: str | None = None,
) -> tuple[str, str | None, str | None]:
    """Resolve monetary scale from declarations, explicit unit columns, or amount headers."""
    if declared_unit:
        norm_decl = MONETARY_UNIT_ALIASES.get(declared_unit.strip().lower())
        return (norm_decl, None, None) if norm_decl else ("unknown", None, f"Unsupported declared unit '{declared_unit}'.")
    if rows:
        norm_map = {_norm_header(k): k for k in rows[0]}
        explicit_col = next((norm_map[uk] for uk in UNIT_COLUMNS if uk in norm_map), None)
        if explicit_col:
            return _parse_unit_column_values(rows, explicit_col)
        if "unit" in norm_map:
            ucol = norm_map["unit"]
            vals = [r[ucol].strip().lower() for r in rows if r[ucol].strip()]
            if vals and not all(v in NON_MONETARY_UNITS for v in vals):
                return "ambiguous", ucol, f"Generic 'unit' column ({vals[:3]}) requires explicit monetary unit confirmation."
    return amount_unit_for_column(amt_col), None, None


def _inspect_side_fields(rows: list[dict[str, str]], declared_unit: str | None, prefix: str = "") -> dict[str, Any]:
    """Inspect primary, amount, unit, currency, and temporal fields for one dataset."""
    headers = list(rows[0]) if rows else []
    low_map = {k.lower().strip(): k for k in headers}
    norm_map = {_norm_header(k): k for k in headers}
    norm_id = {_norm_header(k) for k in ID_COLUMNS}
    norm_amt = {_norm_header(k) for k in (*MAJOR_AMOUNT_COLUMNS, *MINOR_AMOUNT_UNITS)}
    primary_key = next((low_map[k] for k in ID_COLUMNS if k in low_map), None) or next(
        (norm_map[k] for k in norm_map if k in norm_id), None
    )
    amount_field = next((low_map[k] for k in (*MAJOR_AMOUNT_COLUMNS, *MINOR_AMOUNT_UNITS) if k in low_map), None) or next(
        (norm_map[k] for k in norm_map if k in norm_amt), None
    )
    currency_field, curr_conflicts, sugg_curr = _resolve_currency_columns(rows)
    unit, unit_field, unit_issue = _resolve_unit_contract(rows, amount_field, declared_unit=declared_unit)
    date_cols = _date_columns(rows)
    unmapped_temporal = _unmapped_temporal_candidates(rows, date_cols)

    suggested: dict[str, str] = {}
    if not primary_key:
        cand = next((low_map[k] for k in SUGGESTED_ID_COLUMNS if k in low_map), None)
        if cand:
            suggested[f"{prefix}{cand}"] = "primary_key"
    if not amount_field:
        cand = next((low_map[k] for k in SUGGESTED_AMOUNT_COLUMNS if k in low_map), None)
        if cand:
            suggested[f"{prefix}{cand}"] = "amount_field"
    if not currency_field and sugg_curr:
        suggested[f"{prefix}{sugg_curr}"] = "currency_field"
    for tc in unmapped_temporal:
        suggested[f"{prefix}{tc}"] = "temporal_field"
    if not prefix and unit_issue and unit_field:
        suggested[unit_field] = "amount_unit"

    return {
        "headers": headers,
        "primary_key": primary_key,
        "amount_field": amount_field,
        "unit": unit,
        "unit_field": unit_field,
        "unit_issue": unit_issue,
        "currency_field": currency_field,
        "curr_conflicts": curr_conflicts,
        "sugg_curr": sugg_curr,
        "date_cols": date_cols,
        "unmapped_temporal": unmapped_temporal,
        "suggested": suggested,
    }


def build_contract(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None = None,
    declared_currency: str | None = None,
    declared_unit: str | None = None,
) -> dict[str, Any]:
    """Build explicit source-to-reference reconciliation contract and surface ambiguities."""
    src = _inspect_side_fields(rows, declared_unit)
    ref_side = _inspect_side_fields(ref, declared_unit, prefix="ref:") if ref else None
    suggested = {**src["suggested"], **(ref_side["suggested"] if ref_side else {})}

    matched_dates: list[tuple[str, str, str]] = []
    if ref_side:
        ref_by_group = {_semantic_date_group(c): c for c in ref_side["date_cols"]}
        for src_col in src["date_cols"]:
            grp = _semantic_date_group(src_col)
            if grp in ref_by_group:
                matched_dates.append((grp, src_col, ref_by_group[grp]))

    required_fields = [f for f in (src["primary_key"], src["amount_field"]) if f]
    if src["currency_field"] or (ref_side and ref_side["currency_field"]):
        required_fields.extend([f for f in (src["currency_field"],) if f and f not in required_fields])
    for extra_field in [src["unit_field"], *(sc for _, sc, _ in matched_dates)]:
        if extra_field and extra_field not in required_fields:
            required_fields.append(extra_field)

    fields_compared = [f for f in (src["primary_key"], src["amount_field"], src["currency_field"], src["unit_field"]) if f] + [
        sc for _, sc, _ in matched_dates
    ]
    unmapped_material = (
        list(src["unmapped_temporal"])
        + ([src["sugg_curr"]] if src["sugg_curr"] else [])
        + ([src["unit_field"]] if src["unit_issue"] and src["unit_field"] else [])
    )
    unit_issue = src["unit_issue"] or (ref_side["unit_issue"] if ref_side else None)
    conflicts = src["curr_conflicts"] or (
        [f"ref:{c}" for c in ref_side["curr_conflicts"]] if ref_side and ref_side["curr_conflicts"] else []
    )
    needs_confirmation = bool(suggested or conflicts or unit_issue or not src["primary_key"] or not src["amount_field"])

    return {
        "primary_key": src["primary_key"],
        "amount_field": src["amount_field"],
        "amount_unit": src["unit"],
        "unit_field": src["unit_field"],
        "unit_issue": unit_issue,
        "currency_field": src["currency_field"],
        "declared_currency": declared_currency.strip().upper() if declared_currency else None,
        "conflicting_currency_fields": conflicts,
        "date_fields": src["date_cols"],
        "matched_date_fields": matched_dates,
        "unmapped_temporal_candidates": src["unmapped_temporal"],
        "unmapped_material_fields": unmapped_material,
        "recognized_fields": fields_compared,
        "fields_compared": fields_compared,
        "fields_not_compared": [h for h in src["headers"] if h not in fields_compared],
        "required_fields": required_fields,
        "optional_fields": [h for h in src["headers"] if h not in required_fields],
        "supported_transformations": list(ALL_REPAIRS),
        "expected_uniqueness": "unique_per_primary_key",
        "reference_fields": {
            "primary_key": ref_side["primary_key"] if ref_side else None,
            "amount_field": ref_side["amount_field"] if ref_side else None,
            "amount_unit": ref_side["unit"] if ref_side else None,
            "unit_field": ref_side["unit_field"] if ref_side else None,
            "currency_field": ref_side["currency_field"] if ref_side else None,
            "date_fields": ref_side["date_cols"] if ref_side else [],
        },
        "suggested_mappings": suggested,
        "needs_confirmation": needs_confirmation,
    }


def columns(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Summarize column missing-value counts and coarse numeric vs text types."""
    if not rows:
        return []
    return [
        {
            "name": key,
            "missing": sum(not r[key].strip() for r in rows),
            "type": "Numeric"
            if all(numeric(r[key]) is not None for r in rows if r[key].strip()) and any(r[key].strip() for r in rows)
            else "Text",
        }
        for key in rows[0]
    ]


def fields(rows: list[dict[str, str]]) -> tuple[str | None, str | None]:
    """Identify canonical primary-key and amount column headers."""
    if not rows:
        return None, None
    names = {key.lower().strip(): key for key in rows[0]}
    ident = next((names[k] for k in ID_COLUMNS if k in names), None)
    amount = next((names[k] for k in (*MAJOR_AMOUNT_COLUMNS, *MINOR_AMOUNT_UNITS) if k in names), None)
    return ident, amount


def _currency_field(rows: list[dict[str, str]]) -> str | None:
    """Return the primary recognized currency column header if present."""
    return _resolve_currency_columns(rows)[0]


def _date_issues(rows: list[dict[str, str]], locale: str | None = None) -> list[dict[str, str]]:
    """Collect mixed-format and invalid calendar date findings across temporal columns."""
    findings: list[dict[str, str]] = []
    for key in _date_columns(rows):
        values = [r[key].strip() for r in rows if r[key].strip()]
        patterns = {re.sub(r"[0-9]+", "N", x) for x in values}
        if len(patterns) > 1:
            findings.append({"issue": "Mixed date formats", "evidence": f"{key}: {len(patterns)} distinct value shapes"})
        dayfirst = _infer_dayfirst(values, locale=locale)
        eff_locale = "dayfirst" if dayfirst is True else ("monthfirst" if dayfirst is False else None)
        invalid_msgs = [err for val in values if (err := parse_date_or_timestamp(val, locale=eff_locale)[1])]
        if invalid_msgs:
            findings.append({"issue": "Date validation", "evidence": f"{key}: {invalid_msgs[0]}"})
    return findings


def _currency_issues(rows: list[dict[str, str]], ref: list[dict[str, str]] | None) -> list[dict[str, str]]:
    """Collect currency completeness, support, mixed-currency, and '$' symbol findings."""
    findings: list[dict[str, str]] = []
    curr_col = _currency_field(rows)
    if curr_col:
        present = [r[curr_col].strip().upper() for r in rows]
        missing_count = sum(not c for c in present)
        nonempty = {c for c in present if c}
        unsupported = sorted(c for c in nonempty if c not in ISO_CURRENCIES)
        if missing_count:
            findings.append({"issue": "Missing currency", "evidence": f"{curr_col}: {missing_count} row(s) missing ISO currency code"})
        if unsupported:
            findings.append({"issue": "Unsupported currency", "evidence": f"{curr_col}: unsupported currency {unsupported}"})
        if len(nonempty) > 1:
            findings.append({
                "issue": "Mixed currencies",
                "evidence": f"{curr_col}: {len(nonempty)} currency labels; implicit conversion disallowed",
            })
    elif ref and _currency_field(ref):
        findings.append({
            "issue": "Missing currency",
            "evidence": f"Reference defines '{_currency_field(ref)}' while source has no currency column",
        })

    _, amt_col = fields(rows)
    if amt_col and not curr_col and any("$" in r[amt_col] for r in rows):
        findings.append({
            "issue": "Ambiguous currency symbol",
            "evidence": f"{amt_col}: '$' requires an explicit ISO currency column (USD/CAD/AUD)",
        })
    return findings


def issues(rows: list[dict[str, str]], ref: list[dict[str, str]] | None = None, locale: str | None = None) -> list[dict[str, str]]:
    """Summarize structured schema, unit, temporal, and currency warnings for triage."""
    if not rows:
        return []
    findings: list[dict[str, str]] = []
    contract = build_contract(rows, ref)
    if ref:
        missing = sorted(set(ref[0]) - set(rows[0]))
        extra = sorted(set(rows[0]) - set(ref[0]))
        if missing or extra:
            findings.append({"issue": "Schema difference", "evidence": f"Reference-only columns: {missing}; source-only columns: {extra}"})
        ref_unit = contract["reference_fields"]["amount_unit"]
        if contract["amount_unit"] != ref_unit:
            findings.append({
                "issue": "Amount unit mismatch",
                "evidence": f"Source uses '{contract['amount_unit']}' vs reference '{ref_unit}'.",
            })
    if contract["suggested_mappings"]:
        findings.append({
            "issue": "Unconfirmed field mapping",
            "evidence": f"Suggested mappings require confirmation: {contract['suggested_mappings']}",
        })
    findings.extend(_date_issues(rows, locale=locale))
    findings.extend(_currency_issues(rows, ref))
    return findings


def ledger(rows: list[dict[str, str]] | None) -> dict[str, Decimal] | None:
    """Build an authoritative ID-to-Decimal map when keys are unique and trimmed."""
    if not rows:
        return None
    ident, amount = fields(rows)
    if not ident or not amount:
        return None
    out: dict[str, Decimal] = {}
    for row in rows:
        key = row[ident]
        val = numeric(row[amount])
        if not key or key != key.strip() or key in out or val is None:
            return None
        out[key] = val
    return out


def _effective_row_currency(
    row: dict[str, str],
    curr_col: str | None,
    amt_col: str | None,
    declared_currency: str | None = None,
) -> tuple[str | None, str | None]:
    """Resolve effective ISO currency for one row and flag missing, unsupported, or conflicting codes."""
    decl = row[curr_col].strip().upper() if curr_col else ""
    if curr_col and not decl:
        return None, "missing"
    if decl and decl not in ISO_CURRENCIES:
        return decl, "unsupported"
    eff_decl = decl or (declared_currency.strip().upper() if declared_currency else "")
    if eff_decl and eff_decl not in ISO_CURRENCIES:
        return eff_decl, "unsupported"
    if amt_col:
        _, cell_ccy, _, err = parse_money_cell(row[amt_col], declared_currency=eff_decl or None)
        if err == "Dollar sign '$' is ambiguous (USD/CAD/AUD/SGD) without explicit currency column.":
            return None, "ambiguous_symbol"
        if err and ("conflicts" in err or "disagrees" in err):
            return cell_ccy, "conflict"
        return eff_decl or cell_ccy, None
    return eff_decl or None, None


def _eval_identifiers_and_amounts(rows: list[dict[str, str]], contract: dict[str, Any]) -> dict[str, Any]:
    """Check key completeness, duplicate rows, Decimal parseability, and required fields."""
    ident = contract["primary_key"]
    amt_col = contract["amount_field"]
    curr_col = contract["currency_field"]
    keys = [r[ident] for r in rows] if ident else []
    bad_id_keys = [k or "<blank>" for k in keys if not k or k != k.strip()]
    dup_seen: set[str] = set()
    dup_keys: list[str] = []
    conflicting_dup_keys: list[str] = []
    key_rows: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        if not ident:
            continue
        k = r[ident].strip()
        if k in dup_seen:
            dup_keys.append(k)
        dup_seen.add(k)
        key_rows.setdefault(k, []).append(r)
    for k, group in key_rows.items():
        if len(group) > 1 and len({tuple(x.items()) for x in group}) > 1:
            conflicting_dup_keys.append(k)

    bad_amt_ids: list[str] = []
    ambig_amt_ids: list[str] = []
    parsed_amounts: list[Decimal] = []
    parsed_magnitude_by_key: dict[str, Decimal] = {}
    for i, r in enumerate(rows, 2):
        rid = r[ident].strip() if ident else f"row-{i}"
        val = numeric(r[amt_col]) if amt_col else None
        if val is None:
            decl_c = r[curr_col].strip().upper() if curr_col else None
            dec, resolved_ccy, _, perr = (
                parse_money_cell(r[amt_col], declared_currency=decl_c or None) if amt_col else (None, None, None, "No amount")
            )
            if dec is not None and resolved_ccy is not None and (resolved_ccy == "AMBIGUOUS:$" or perr is None):
                ambig_amt_ids.append(rid)
                parsed_amounts.append(dec)
                parsed_magnitude_by_key[rid] = dec
            else:
                bad_amt_ids.append(rid)
        else:
            parsed_amounts.append(val)
            parsed_magnitude_by_key[rid] = val

    missing_req_ids = [
        (r[ident] if ident else f"row-{i}")
        for i, r in enumerate(rows, 2)
        if any(not r[req].strip() for req in contract["required_fields"])
    ]
    return {
        "keys": keys,
        "bad_id_keys": bad_id_keys,
        "dup_keys": dup_keys,
        "conflicting_dup_keys": conflicting_dup_keys,
        "bad_amt_ids": bad_amt_ids,
        "ambig_amt_ids": ambig_amt_ids,
        "parsed_amounts": parsed_amounts,
        "parsed_magnitude_by_key": parsed_magnitude_by_key,
        "missing_req_ids": missing_req_ids,
    }


def _collect_currency_map(
    rows: list[dict[str, str]],
    id_col: str | None,
    curr_col: str | None,
    amt_col: str | None,
    declared_currency: str | None,
    prefix: str = "",
) -> tuple[dict[str, str | None], set[str], list[str], list[str]]:
    """Collect effective per-row ISO currency codes and currency validation errors."""
    by_key: dict[str, str | None] = {}
    seen: set[str] = set()
    issue_ids: list[str] = []
    reasons: list[str] = []
    for i, r in enumerate(rows, 2):
        rid = r[id_col].strip() if id_col else f"{prefix or 'row-'}{i}"
        ccy, c_err = _effective_row_currency(r, curr_col, amt_col, declared_currency=declared_currency)
        by_key[rid] = ccy
        if ccy:
            seen.add(ccy)
        if c_err:
            issue_ids.append(rid)
            reasons.append(f"{prefix}{rid}: {c_err}")
        elif ccy is None:
            issue_ids.append(rid)
            reasons.append(f"{prefix}{rid}: missing currency metadata")
    return by_key, seen, issue_ids, reasons


def _eval_unit_policy(
    ref: list[dict[str, str]] | None,
    contract: dict[str, Any],
) -> tuple[bool, str | None]:
    """Validate source and reference amount units without implicit scale conversion."""
    src_unit = contract["amount_unit"]
    ref_unit = contract["reference_fields"]["amount_unit"]
    amt_col = contract["amount_field"]
    if contract["unit_issue"]:
        return False, contract["unit_issue"]
    if ref and src_unit != ref_unit:
        ref_amt = contract["reference_fields"]["amount_field"]
        return False, f"Unit mismatch: source '{amt_col}' ({src_unit}) vs reference '{ref_amt}' ({ref_unit})."
    if src_unit in ("unknown", "mixed", "ambiguous"):
        return False, f"Source amount unit '{src_unit}' requires explicit confirmation."
    if src_unit in ("paise", "cents") and not ref:
        return True, f"Source uses minor unit ({src_unit}); confirm target unit before reconciliation."
    return True, None


def _eval_currency_and_unit(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    contract: dict[str, Any],
    fx_policy: dict[str, Any] | None,
    declared_currency: str | None,
) -> dict[str, Any]:
    """Evaluate currency consistency and unit compatibility across source and reference."""
    conflicts = contract["conflicting_currency_fields"]
    curr_reasons = [f"Conflicting currency columns in file: {conflicts}"] if conflicts else []
    src_curr_by_key, src_currencies_seen, curr_issue_ids, src_reasons = _collect_currency_map(
        rows, contract["primary_key"], contract["currency_field"], contract["amount_field"], declared_currency
    )
    curr_reasons.extend(src_reasons)
    if len(src_currencies_seen) > 1 and not fx_policy:
        curr_reasons.append(f"Mixed currencies in batch: {sorted(src_currencies_seen)}")
    if ref:
        ref_curr_by_key, _, ref_ids, ref_reasons = _collect_currency_map(
            ref,
            contract["reference_fields"]["primary_key"],
            contract["reference_fields"]["currency_field"],
            contract["reference_fields"]["amount_field"],
            declared_currency,
            prefix="ref ",
        )
        curr_issue_ids.extend(ref_ids)
        curr_reasons.extend(ref_reasons)
        for rid, s_ccy in src_curr_by_key.items():
            if rid in ref_curr_by_key and (s_ccy or "") != (ref_curr_by_key[rid] or ""):
                r_ccy = ref_curr_by_key[rid]
                curr_issue_ids.append(rid)
                msg = (
                    f"{rid}: missing currency metadata ({s_ccy or 'none'} vs {r_ccy or 'none'})"
                    if not s_ccy or not r_ccy
                    else f"{rid}: currency mismatch ({s_ccy} vs {r_ccy}); implicit conversion rejected"
                )
                curr_reasons.append(msg)

    unit_ok, unit_reason = _eval_unit_policy(ref, contract)
    return {
        "curr_issue_ids": curr_issue_ids,
        "curr_reasons": curr_reasons,
        "src_currencies_seen": src_currencies_seen,
        "unit_ok": unit_ok,
        "unit_reason": unit_reason,
    }


def _parse_date_column(
    rows: list[dict[str, str]],
    id_col: str | None,
    col: str,
    locale: str | None,
    prefix: str = "",
) -> tuple[dict[str, str], list[str], list[str]]:
    """Parse one temporal column strictly, capturing mixed formats, missing cells, and errors."""
    col_vals = [r[col].strip() for r in rows if r[col].strip()]
    dayfirst = _infer_dayfirst(col_vals, locale=locale)
    eff_locale = "dayfirst" if dayfirst is True else ("monthfirst" if dayfirst is False else None)
    col_shapes = {re.sub(r"[0-9]+", "N", v) for v in col_vals}
    err_msgs = [f"{col}: mixed date formats ({len(col_shapes)} shapes)"] if len(col_shapes) > 1 else []
    err_ids: list[str] = []
    parsed_map: dict[str, str] = {}
    for i, r in enumerate(rows, 2):
        rid = r[id_col].strip() if id_col else f"{prefix or 'row-'}{i}"
        val = r[col].strip()
        if not val:
            err_ids.append(rid)
            err_msgs.append(f"{prefix}{rid}: missing {col}")
            continue
        iso, derr = parse_date_or_timestamp(val, locale=eff_locale)
        if derr or iso is None:
            err_ids.append(rid)
            err_msgs.append(f"{prefix}{rid}: {derr}")
        else:
            parsed_map[rid] = iso
    return parsed_map, err_ids, err_msgs


def _compare_matched_dates(
    ref: list[dict[str, str]],
    contract: dict[str, Any],
    parsed_src_dates: dict[str, dict[str, str]],
    locale: str | None,
    declared_timezone: str | None,
) -> tuple[list[str], list[str]]:
    """Reconcile semantically matched temporal columns per transaction ID."""
    recon_ids: list[str] = []
    recon_msgs: list[str] = []
    ref_id = contract["reference_fields"]["primary_key"]
    for _, src_dcol, ref_dcol in contract["matched_date_fields"]:
        ref_map, ref_errs, ref_msgs = _parse_date_column(ref, ref_id, ref_dcol, locale, prefix="ref ")
        recon_ids.extend(ref_errs)
        recon_msgs.extend(ref_msgs)
        for rid, s_iso in parsed_src_dates.get(src_dcol, {}).items():
            if rid not in ref_map:
                continue
            r_iso = ref_map[rid]
            if ("T" in s_iso and "T" in r_iso) and (s_iso.endswith("Z") != r_iso.endswith("Z")) and not declared_timezone:
                recon_ids.append(rid)
                recon_msgs.append(f"{rid} {src_dcol}: naive vs timezone-aware timestamp requires explicit timezone policy")
            elif r_iso != s_iso:
                recon_ids.append(rid)
                recon_msgs.append(f"{rid} {src_dcol}: {s_iso} vs reference {ref_dcol} {r_iso}")
    return recon_ids, recon_msgs


def _eval_dates(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    contract: dict[str, Any],
    locale: str | None,
    declared_timezone: str | None,
) -> dict[str, Any]:
    """Validate source temporal formats and reconcile matched semantic event dates."""
    date_err_ids: list[str] = []
    date_err_msgs: list[str] = []
    parsed_src_dates: dict[str, dict[str, str]] = {}
    for col in contract["date_fields"]:
        parsed_map, eids, emsgs = _parse_date_column(rows, contract["primary_key"], col, locale)
        parsed_src_dates[col] = parsed_map
        date_err_ids.extend(eids)
        date_err_msgs.extend(emsgs)

    date_recon_ids: list[str] = []
    date_recon_msgs: list[str] = []
    if ref and contract["matched_date_fields"]:
        date_recon_ids, date_recon_msgs = _compare_matched_dates(ref, contract, parsed_src_dates, locale, declared_timezone)
    elif ref and contract["date_fields"] and contract["reference_fields"]["date_fields"] and not contract["matched_date_fields"]:
        date_recon_msgs.append(
            f"Temporal columns differ semantically ({contract['date_fields']} vs "
            f"{contract['reference_fields']['date_fields']}) and require explicit mapping"
        )
    return {
        "date_err_ids": date_err_ids,
        "date_err_msgs": date_err_msgs,
        "date_cols": contract["date_fields"],
        "date_recon_ids": date_recon_ids,
        "date_recon_msgs": date_recon_msgs,
    }


def _check_entry(
    name: str,
    passed: bool,
    status: str,
    evidence: str,
    failure_reason: str | None = None,
    affected_ids: list[str] | None = None,
    blocking: bool = True,
) -> dict[str, Any]:
    """Construct one structured verification check entry."""
    return {
        "name": name,
        "passed": passed,
        "status": status,
        "evidence": evidence,
        "failure_reason": failure_reason,
        "affected_ids": (affected_ids or [])[:10],
        "blocking": blocking,
    }


def _build_recon_checks(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    contract: dict[str, Any],
    id_amt: dict[str, Any],
    expected: dict[str, Decimal] | None,
    actual: dict[str, Decimal] | None,
) -> list[dict[str, Any]]:
    """Build primary identifier, numeric amount, and reference reconciliation checks."""
    ident, amt_col = contract["primary_key"], contract["amount_field"]
    keys, bad_ids, dup_keys = id_amt["keys"], id_amt["bad_id_keys"], id_amt["dup_keys"]
    bad_amts, ambig_amts = id_amt["bad_amt_ids"], id_amt["ambig_amt_ids"]
    parsed_amts, mag_by_key = id_amt["parsed_amounts"], id_amt["parsed_magnitude_by_key"]

    cov_ok = expected is not None and set(keys) == set(expected) and len(keys) == len(expected)
    cov_ids = sorted(set(expected or {}) - set(keys)) + sorted(set(keys) - set(expected or {})) if expected is not None else []
    amt_mis = [k for k in (actual or {}) if expected is not None and k in expected and actual and actual[k] != expected[k]]
    mag_mis = [k for k, v in mag_by_key.items() if expected is not None and k in expected and v != expected[k]]
    per_tx_ok = actual is not None and expected is not None and actual == expected
    total_ok = (
        expected is not None
        and len(parsed_amts) == len(rows)
        and bool(parsed_amts)
        and sum(parsed_amts, Decimal(0)) == sum(expected.values(), Decimal(0))
    )

    only_ccy = bool(ambig_amts) and not bad_amts
    amt_status = (
        "PASS"
        if (rows and amt_col and not bad_amts and not ambig_amts)
        else ("NEEDS_EVIDENCE" if only_ccy and amt_col else "FAIL")
    )
    per_tx_status = (
        "PASS"
        if per_tx_ok
        else (
            "NOT_APPLICABLE"
            if expected is None
            else ("NEEDS_EVIDENCE" if only_ccy and cov_ok and not dup_keys and not mag_mis else "FAIL")
        )
    )
    amt_reason = (
        f"Amount cells retain currency symbols requiring currency confirmation: {ambig_amts[:5]}"
        if only_ccy
        else (
            f"Non-canonical or invalid amount cells on {bad_amts[:5]}"
            if bad_amts
            else ("No amount column mapped." if not amt_col else None)
        )
    )
    per_tx_reason = (
        "No reference ledger."
        if expected is None
        else (
            f"Amount mismatch on {(mag_mis or amt_mis)[:5]}"
            if (mag_mis or amt_mis)
            else (
                "Currency symbol confirmation required before reconciling amounts."
                if per_tx_status == "NEEDS_EVIDENCE"
                else ("Duplicate or invalid source rows prevent per-row comparison." if not per_tx_ok else None)
            )
        )
    )
    return [
        _check_entry(
            "Identifier completeness",
            bool(keys) and not bad_ids,
            "PASS" if (keys and not bad_ids) else "FAIL",
            f"{len(keys)} primary keys checked",
            f"Missing or untrimmed IDs: {bad_ids[:5]}" if bad_ids else ("No identifier field mapped." if not ident else None),
            bad_ids,
        ),
        _check_entry(
            "Identifier uniqueness",
            bool(keys) and not dup_keys,
            "PASS" if (keys and not dup_keys) else "FAIL",
            f"{len(set(keys))}/{len(keys)} unique identifiers",
            f"Duplicate IDs present: {dup_keys[:5]}" if dup_keys else None,
            dup_keys,
        ),
        _check_entry(
            "Numeric amount validity",
            bool(rows) and bool(amt_col) and not bad_amts and not ambig_amts,
            amt_status,
            f"{len(parsed_amts)}/{len(rows)} valid Decimal amounts",
            amt_reason,
            bad_amts or ambig_amts,
        ),
        _check_entry(
            "Reference coverage", cov_ok, "PASS" if cov_ok else ("NOT_APPLICABLE" if expected is None else "FAIL"),
            f"{len(keys)} source vs {len(expected) if expected else 0} reference records",
            "No valid reference ledger." if expected is None else (f"Key mismatch: {cov_ids[:5]}" if not cov_ok else None), cov_ids,
        ),
        _check_entry(
            "Per-transaction amount reconciliation", per_tx_ok, per_tx_status,
            f"{len(actual or {}) - len(amt_mis)}/{len(expected or {})} exact per-transaction amount matches",
            per_tx_reason, mag_mis or amt_mis,
        ),
        _check_entry(
            "Total reconciliation", total_ok, "PASS" if total_ok else ("NOT_APPLICABLE" if expected is None else "FAIL"),
            f"Source sum {sum(parsed_amts, Decimal(0))} vs expected {sum(expected.values(), Decimal(0)) if expected else 'none'}",
            None if total_ok or expected is None else "Aggregate batch total disagrees with reference.",
        ),
    ]


def _build_metadata_and_holdout_checks(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    hold: list[dict[str, str]] | None,
    contract: dict[str, Any],
    id_amt: dict[str, Any],
    ccy_unit: dict[str, Any],
    dt_eval: dict[str, Any],
    hold_res: dict[str, Any],
    schema_issues: list[str],
) -> list[dict[str, Any]]:
    """Build currency, unit, temporal, schema, duplicate-conflict, and holdout checks."""
    curr_reasons, curr_ids, seen_ccy = ccy_unit["curr_reasons"], ccy_unit["curr_issue_ids"], ccy_unit["src_currencies_seen"]
    unit_ok, unit_reason = ccy_unit["unit_ok"], ccy_unit["unit_reason"]
    date_errs, date_msgs, date_cols = dt_eval["date_err_ids"], dt_eval["date_err_msgs"], dt_eval["date_cols"]
    recon_ids, recon_msgs = dt_eval["date_recon_ids"], dt_eval["date_recon_msgs"]
    missing_req, dup_keys, conflicts = id_amt["missing_req_ids"], id_amt["dup_keys"], id_amt["conflicting_dup_keys"]

    has_missing_or_ambig = any("missing" in r or "ambiguous" in r for r in curr_reasons)
    has_conflict = any("mismatch" in r or "conflict" in r for r in curr_reasons)
    curr_status = "PASS" if not curr_reasons else ("NEEDS_EVIDENCE" if has_missing_or_ambig and not has_conflict else "FAIL")
    date_status = (
        "PASS"
        if not date_msgs
        else ("FAIL" if any("Invalid calendar date" in m or "Invalid calendar timestamp" in m for m in date_msgs) else "NEEDS_EVIDENCE")
    )
    date_recon_status = (
        "NEEDS_EVIDENCE"
        if any("timezone policy" in m or "explicit mapping" in m for m in recon_msgs)
        else ("NOT_APPLICABLE" if not (ref and contract["matched_date_fields"]) else ("PASS" if not recon_msgs else "FAIL"))
    )
    dup_reason = (
        f"Conflicting duplicate IDs (differing amount/currency/date): {conflicts[:5]}"
        if conflicts
        else (f"Exact duplicate rows remain: {dup_keys[:5]}" if dup_keys else None)
    )
    unit_evidence = (
        f"Source unit '{contract['amount_unit']}'"
        + (f" vs reference '{contract['reference_fields']['amount_unit']}'" if ref else "")
    )
    matched_groups = [g for g, _, _ in contract["matched_date_fields"]] or ["none"]
    return [
        _check_entry(
            "Currency consistency",
            not curr_reasons,
            curr_status,
            f"Detected currencies: {sorted(seen_ccy) or ['implicit/none']}",
            curr_reasons[0] if curr_reasons else None,
            list(dict.fromkeys(curr_ids)),
        ),
        _check_entry(
            "Amount-unit consistency",
            unit_ok,
            "PASS" if unit_ok else "NEEDS_EVIDENCE",
            unit_evidence,
            unit_reason,
        ),
        _check_entry(
            "Date validity",
            not date_msgs,
            date_status,
            f"Date columns checked: {date_cols or ['none']}",
            date_msgs[0] if date_msgs else None,
            list(dict.fromkeys(date_errs)),
        ),
        _check_entry(
            "Per-transaction date reconciliation",
            bool(ref and contract["matched_date_fields"]) and not recon_msgs,
            date_recon_status,
            f"Matched date columns: {matched_groups}",
            recon_msgs[0] if recon_msgs else None,
            list(dict.fromkeys(recon_ids)),
        ),
        _check_entry(
            "Required-field completeness",
            not missing_req,
            "PASS" if not missing_req else "NEEDS_EVIDENCE",
            f"Required fields: {contract['required_fields']}",
            f"Missing required cells on {missing_req[:5]}" if missing_req else None,
            list(dict.fromkeys(missing_req)),
        ),
        _check_entry(
            "Schema compatibility",
            not schema_issues,
            "PASS" if not schema_issues else "NEEDS_EVIDENCE",
            f"{len(rows[0])} source columns",
            schema_issues[0] if schema_issues else None,
            blocking=bool(contract["needs_confirmation"]),
        ),
        _check_entry(
            "Duplicate transaction handling",
            not conflicts and not dup_keys,
            "PASS" if (not conflicts and not dup_keys) else "FAIL",
            f"{len(conflicts)} conflicting duplicate ID(s), {len(dup_keys)} total duplicate row(s)",
            dup_reason,
            list(dict.fromkeys(conflicts or dup_keys)),
        ),
        _check_entry(
            "Holdout verification",
            bool(hold_res["ok"]),
            hold_res["status"],
            "Provenance: separately_supplied_holdout" if hold is not None else "No separate holdout batch supplied",
            hold_res["reason"],
            hold_res["ids"],
            blocking=hold is not None,
        ),
    ]


def _legacy_checks_map(checks_list: list[dict[str, Any]], has_holdout: bool) -> dict[str, bool]:
    """Map structured 14-check details into legacy boolean keys for backward compatibility."""
    by_name = {c["name"]: c["passed"] for c in checks_list}
    return {
        "Identifier completeness": by_name["Identifier completeness"],
        "Unique identifiers": by_name["Identifier uniqueness"],
        "Numeric amounts": by_name["Numeric amount validity"],
        "Reference coverage": by_name["Reference coverage"],
        "Per-order reconciliation": by_name["Per-transaction amount reconciliation"],
        "Total reconciliation": by_name["Total reconciliation"],
        "Currency consistency": by_name["Currency consistency"],
        "Amount-unit consistency": by_name["Amount-unit consistency"],
        "Date validity": by_name["Date validity"],
        "Per-transaction date reconciliation": by_name["Per-transaction date reconciliation"],
        "Required-field completeness": by_name["Required-field completeness"],
        "Schema compatibility": by_name["Schema compatibility"],
        "Duplicate transaction handling": by_name["Duplicate transaction handling"],
        "Holdout verification": by_name["Holdout verification"] if has_holdout else False,
    }


def evaluate_checks(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None = None,
    hold: list[dict[str, str]] | None = None,
    holdref: list[dict[str, str]] | None = None,
    plan: list[str] | None = None,
    locale: str | None = None,
    fx_policy: dict[str, Any] | None = None,
    declared_currency: str | None = None,
    declared_unit: str | None = None,
    declared_timezone: str | None = None,
) -> dict[str, Any]:
    """Evaluate all 14 reconciliation, metadata, schema, and separate-holdout invariants."""
    contract = build_contract(rows, ref, declared_currency=declared_currency, declared_unit=declared_unit)
    id_amt = _eval_identifiers_and_amounts(rows, contract)
    expected, actual = (ledger(ref) if ref else None), ledger(rows)
    ccy_unit = _eval_currency_and_unit(rows, ref, contract, fx_policy, declared_currency)
    dt_eval = _eval_dates(rows, ref, contract, locale, declared_timezone)

    schema_issues = []
    if ref:
        m_cols, e_cols = sorted(set(ref[0]) - set(rows[0])), sorted(set(rows[0]) - set(ref[0]))
        if (m_cols or e_cols) and ccy_unit["unit_ok"]:
            schema_issues.append(f"Ref-only: {m_cols}; source-only: {e_cols}")
    if contract["needs_confirmation"]:
        schema_issues.append(f"Unconfirmed mapping: {contract['suggested_mappings'] or 'missing primary key or amount field'}")

    hold_res: dict[str, Any] = {"ok": None, "status": "NOT_APPLICABLE", "reason": None, "ids": []}
    if hold is not None and holdref is not None:
        hold_applied, _ = apply_plan(hold, plan or [], locale=locale) if plan else (hold, [])
        he = _evaluate_holdout_pair(
            rows, expected, hold_applied, holdref, locale=locale,
            declared_currency=declared_currency, declared_unit=declared_unit, declared_timezone=declared_timezone,
        )
        hold_res = {
            "ok": he["passed"],
            "status": "PASS" if he["passed"] else ("NEEDS_EVIDENCE" if he["needs_evidence"] else "FAIL"),
            "reason": he["reason"],
            "ids": he["affected_ids"],
        }

    checks_list = _build_recon_checks(rows, ref, contract, id_amt, expected, actual) + _build_metadata_and_holdout_checks(
        rows, ref, hold, contract, id_amt, ccy_unit, dt_eval, hold_res, schema_issues
    )
    check_counts = {
        "passed": sum(1 for c in checks_list if c["status"] == "PASS"),
        "applicable": sum(1 for c in checks_list if c["status"] != "NOT_APPLICABLE"),
        "not_applicable": sum(1 for c in checks_list if c["status"] == "NOT_APPLICABLE"),
        "total": len(checks_list),
    }
    return {
        "contract": contract,
        "checks": _legacy_checks_map(checks_list, hold is not None),
        "checks_detail": checks_list,
        "check_counts": check_counts,
        "holdout_passed": hold_res["ok"],
        "holdout_status": hold_res["status"],
        "holdout_provenance": "separately_supplied_holdout" if hold is not None else None,
        "conflicting_duplicates": id_amt["conflicting_dup_keys"],
    }


def _evaluate_holdout_pair(
    source: list[dict[str, str]],
    expected_source: dict[str, Decimal] | None,
    hold: list[dict[str, str]],
    holdref: list[dict[str, str]],
    locale: str | None = None,
    declared_currency: str | None = None,
    declared_unit: str | None = None,
    declared_timezone: str | None = None,
) -> dict[str, Any]:
    """Run identical verification invariants against a disjoint separately supplied holdout batch."""
    if not hold or not holdref:
        return {"passed": False, "needs_evidence": True, "reason": "Empty separate holdout batch or reference.", "affected_ids": []}
    if fields(hold) != fields(source) or set(hold[0]) != set(source[0]):
        return {
            "passed": False,
            "needs_evidence": True,
            "reason": "Holdout schema does not match primary source schema.",
            "affected_ids": [],
        }
    expected_hold = ledger(holdref)
    if expected_hold is None or expected_source is None or not set(expected_hold).isdisjoint(expected_source):
        return {
            "passed": False,
            "needs_evidence": False,
            "reason": "Holdout keys overlap primary batch or reference ledger is invalid.",
            "affected_ids": [],
        }
    sub = evaluate_checks(
        hold,
        ref=holdref,
        locale=locale,
        declared_currency=declared_currency,
        declared_unit=declared_unit,
        declared_timezone=declared_timezone,
    )
    blocking_fails = [
        c for c in sub["checks_detail"]
        if c["name"] != "Holdout verification" and c["blocking"] and not c["passed"] and c["status"] != "NOT_APPLICABLE"
    ]
    if blocking_fails:
        first = blocking_fails[0]
        need_ev = all(c["status"] == "NEEDS_EVIDENCE" for c in blocking_fails)
        return {
            "passed": False,
            "needs_evidence": need_ev,
            "reason": f"Holdout {first['name']}: {first['failure_reason'] or 'failed'}",
            "affected_ids": first["affected_ids"],
        }
    return {"passed": True, "needs_evidence": False, "reason": None, "affected_ids": []}


def checks(rows: list[dict[str, str]], expected: dict[str, Decimal] | None) -> dict[str, bool]:
    """Compute core boolean reconciliation checks for legacy callers."""
    actual = ledger(rows)
    ident, amount = fields(rows)
    keys = [r[ident] for r in rows] if ident else []
    vals = [numeric(r[amount]) for r in rows] if amount else []
    total_ok = False
    if expected is not None and vals and all(v is not None for v in vals):
        dec_vals = [v for v in vals if v is not None]
        total_ok = sum(dec_vals, Decimal(0)) == sum(expected.values(), Decimal(0))
    return {
        "Identifier completeness": bool(keys) and all(k and k == k.strip() for k in keys),
        "Unique identifiers": bool(keys) and len(keys) == len(set(keys)),
        "Numeric amounts": bool(vals) and None not in vals,
        "Reference coverage": expected is not None and set(keys) == set(expected) and len(keys) == len(expected),
        "Per-order reconciliation": actual is not None and actual == expected,
        "Total reconciliation": total_ok,
    }


def determine_verdict(eval_result: dict[str, Any], has_reference: bool, ref_invalid: bool = False) -> str:
    """Compute conservative final verdict strictly from deterministic check statuses."""
    if ref_invalid or not has_reference:
        invalid_cal = any(c["name"] == "Date validity" and c["status"] == "FAIL" for c in eval_result["checks_detail"])
        return "REJECTED" if (invalid_cal or eval_result.get("conflicting_duplicates")) else "NEEDS EVIDENCE"

    details = eval_result["checks_detail"]
    hold_entry = next((c for c in details if c["name"] == "Holdout verification"), None)
    primary_failed = [c for c in details if c["name"] != "Holdout verification" and c["status"] == "FAIL" and c["blocking"]]
    primary_needs_ev = [
        c for c in details if c["name"] != "Holdout verification" and c["status"] == "NEEDS_EVIDENCE" and c["blocking"]
    ]
    if primary_failed or (hold_entry and hold_entry["status"] == "FAIL"):
        return "REJECTED"
    if primary_needs_ev or (hold_entry and hold_entry["status"] == "NEEDS_EVIDENCE"):
        return "NEEDS EVIDENCE"
    if eval_result.get("holdout_passed") is True and not any(
        c["status"] in ("FAIL", "NEEDS_EVIDENCE") for c in details if c["name"] != "Holdout verification"
    ):
        return "VERIFIED"
    return "PARTIALLY VERIFIED"


def _repair_single_row(
    src: dict[str, str],
    plan: list[str],
    ident: str | None,
    amt_col: str | None,
    curr_col: str | None,
    dayfirst_map: dict[str, bool | None],
) -> tuple[dict[str, str], list[str], list[str], list[str]]:
    """Apply allowlisted field repairs on a copied row and record structured audit deltas."""
    row = src.copy()
    applied: list[str] = []
    reasons: list[str] = []
    changed_fields: list[str] = []
    if "Trim identifier" in plan and ident:
        trimmed = row[ident].strip()
        if trimmed != row[ident]:
            row[ident] = trimmed
            applied.append("Trim identifier")
            reasons.append("Removed leading/trailing identifier whitespace")
            changed_fields.append(ident)
    if "Normalize amounts" in plan and amt_col:
        decl_ccy = row[curr_col].strip().upper() if curr_col else None
        cleaned = clean_amount_text(row[amt_col], declared_currency=decl_ccy or None)
        if cleaned is not None:
            row[amt_col] = cleaned
            applied.append("Normalize amounts")
            reasons.append("Normalized numeric amount formatting while preserving decimal precision")
            changed_fields.append(amt_col)
    for col, dayfirst in dayfirst_map.items():
        iso = normalize_date_value(row[col], dayfirst)
        if iso is not None:
            row[col] = iso
            applied.append("Standardize ISO dates")
            reasons.append(f"Standardized {col} to ISO-8601")
            changed_fields.append(col)
    return row, applied, reasons, changed_fields


def apply_plan(rows: list[dict[str, str]], plan: list[str], locale: str | None = None) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Execute an allowlisted repair plan on an isolated copy with row-level audit trail."""
    ident, amt_col = fields(rows)
    curr_col = _currency_field(rows)
    date_cols = _date_columns(rows) if "Standardize ISO dates" in plan else []
    dayfirst_map = {col: _infer_dayfirst([r[col] for r in rows], locale=locale) for col in date_cols}
    out: list[dict[str, str]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    changes: list[dict[str, Any]] = []
    for index, src in enumerate(rows, 2):
        row, applied, reasons, changed_fields = _repair_single_row(src, plan, ident, amt_col, curr_col, dayfirst_map)
        rec_id = row[ident].strip() if ident and row.get(ident) else f"row-{index}"
        signature = tuple(row.items())
        if "Remove exact duplicates" in plan and signature in seen:
            changes.append({
                "row": index,
                "record_id": rec_id,
                "action": "Remove exact duplicates",
                "reason": "Removed identical full-row duplicate record",
                "before": src,
                "after": None,
                "changed_fields": [ident] if ident else list(src.keys())[:1],
            })
            continue
        seen.add(signature)
        if row != src:
            changes.append({
                "row": index,
                "record_id": rec_id,
                "action": ", ".join(dict.fromkeys(applied)),
                "reason": "; ".join(dict.fromkeys(reasons)),
                "before": src,
                "after": row,
                "changed_fields": list(dict.fromkeys(changed_fields)),
            })
        out.append(row)
    return out, changes


def needs_formatting(rows: list[dict[str, str]], locale: str | None = None) -> tuple[bool, bool]:
    """Detect whether amount or temporal normalization transformations apply to any row."""
    _, amount = fields(rows)
    curr_col = _currency_field(rows)
    amt_needed = bool(
        amount
        and any(
            clean_amount_text(r[amount], declared_currency=(r[curr_col].strip().upper() if curr_col else None)) is not None
            for r in rows
        )
    )
    date_cols = _date_columns(rows)
    date_needed = False
    for col in date_cols:
        dayfirst = _infer_dayfirst([r[col] for r in rows], locale=locale)
        if any(normalize_date_value(r[col], dayfirst) is not None for r in rows):
            date_needed = True
            break
    return amt_needed, date_needed


def candidate_plans_for_rows(rows: list[dict[str, str]], locale: str | None = None) -> list[list[str]]:
    """Enumerate minimal candidate subsets across applicable repair steps ordered by size."""
    ident, _ = fields(rows)
    trim = bool(ident and any(r[ident] != r[ident].strip() for r in rows))
    amt_fmt, date_fmt = needs_formatting(rows, locale=locale)
    dup = len(rows) - len({tuple(r.items()) for r in rows})
    available: list[str] = []
    if trim:
        available.append("Trim identifier")
    if amt_fmt:
        available.append("Normalize amounts")
    if date_fmt:
        available.append("Standardize ISO dates")
    if dup or trim or amt_fmt or date_fmt:
        available.append("Remove exact duplicates")
    combos: list[list[str]] = [[]]
    for size in range(1, len(available) + 1):
        for subset in itertools.combinations(available, size):
            combos.append(list(subset))
    return combos


def build_regression_test(
    source: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    plan: list[str],
    verified_status: str | None,
    hold: list[dict[str, str]] | None = None,
    holdref: list[dict[str, str]] | None = None,
    locale: str | None = None,
) -> str:
    """Render an executable unittest module pinning the observed verdict invariant."""
    expected_verdict = (
        verified_status if verified_status in ("VERIFIED", "PARTIALLY VERIFIED", "REJECTED") else "NEEDS EVIDENCE"
    )
    assertion = (
        "        repaired, _ = apply_plan(SOURCE, PLAN, locale=LOCALE)\n"
        "        res = evaluate_checks(repaired, ref=REFERENCE, hold=HOLDOUT, holdref=HOLDREF, plan=PLAN, locale=LOCALE)\n"
        "        verdict = determine_verdict(\n"
        "            res, has_reference=REFERENCE is not None, ref_invalid=REFERENCE is not None and ledger(REFERENCE) is None\n"
        "        )\n"
        f"        self.assertEqual(verdict, {expected_verdict!r})\n"
    )
    return (
        "import unittest\n"
        "from operations import apply_plan, determine_verdict, evaluate_checks, ledger\n\n"
        f"SOURCE = {source!r}\n"
        f"REFERENCE = {ref!r}\n"
        f"HOLDOUT = {hold!r}\n"
        f"HOLDREF = {holdref!r}\n"
        f"PLAN = {plan!r}\n"
        f"LOCALE = {locale!r}\n\n\n"
        "class TriageRegressionTest(unittest.TestCase):\n"
        "    def test_pipeline_invariant(self):\n"
        f"{assertion}\n"
        "if __name__ == '__main__':\n"
        "    unittest.main()\n"
    )


def compute_series(source: list[dict[str, str]], candidate: list[dict[str, str]], ref: list[dict[str, str]] | None) -> list[list[float]]:
    """Build downsampled cumulative ledger totals for UI chart comparison."""
    series: list[list[float]] = []
    for batch in (source, candidate, ref or []):
        amount = fields(batch)[1] if batch else None
        if not amount or any(numeric(r[amount]) is None for r in batch):
            series.append([])
            continue
        total = Decimal(0)
        points = [0.0]
        stride = max(1, len(batch) // 50)
        for i, r in enumerate(batch, 1):
            val = numeric(r[amount])
            if val is not None:
                total += val
            if i % stride == 0 or i == len(batch):
                points.append(float(total))
        series.append(points)
    return series


def _search_verified_plan(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    hold: list[dict[str, str]] | None,
    holdref: list[dict[str, str]] | None,
    candidates: list[list[str]],
    locale: str | None,
    record: Callable[[str, str, bool], None],
) -> tuple[list[str], list[dict[str, str]], list[dict[str, Any]], dict[str, Any], str]:
    """Evaluate bounded candidate plans and choose the minimal safe passing repair."""
    best_non_rejected: tuple[list[str], list[dict[str, str]], list[dict[str, Any]], dict[str, Any], str] | None = None
    for plan in candidates:
        trial, edits = apply_plan(rows, plan, locale=locale)
        eval_res = evaluate_checks(trial, ref=ref, hold=hold, holdref=holdref, plan=plan, locale=locale)
        verdict = determine_verdict(eval_res, has_reference=True, ref_invalid=False)
        passed_n = sum(eval_res["checks"].values())
        summary = f"{', '.join(plan) or 'Original import'} · {passed_n}/{len(eval_res['checks'])} checks ({verdict})"
        record("Replay candidate", summary, True)
        if verdict == "VERIFIED":
            record("Holdout replay", "Passed separate holdout batch", True)
            return plan, trial, edits, eval_res, verdict
        if verdict in ("PARTIALLY VERIFIED", "NEEDS EVIDENCE") and best_non_rejected is None:
            best_non_rejected = (plan, trial, edits, eval_res, verdict)
    if best_non_rejected is not None:
        return best_non_rejected
    fallback_eval = evaluate_checks(rows, ref=ref, hold=hold, holdref=holdref, plan=[], locale=locale)
    return [], rows, [], fallback_eval, "REJECTED"


def investigate(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None = None,
    hold: list[dict[str, str]] | None = None,
    holdref: list[dict[str, str]] | None = None,
    advisor: Callable[[dict[str, Any]], tuple[str, dict[str, Any]]] | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    """Run deterministic pipeline profiling, bounded repair search, and verification."""
    start = time.perf_counter()
    expected = ledger(ref) if ref else None
    ref_invalid = bool(ref and expected is None)
    initial_eval = evaluate_checks(rows, ref=ref, hold=hold, holdref=holdref, locale=locale)
    warnings = issues(rows, ref, locale=locale)
    trace: list[dict[str, Any]] = []

    def record(tool: str, message: str, ok: bool = True) -> None:
        """Append a timed execution trace event."""
        trace.append({"tool": tool, "message": message, "ok": ok, "ms": round(1000 * (time.perf_counter() - start), 2)})

    profile = columns(rows)
    record("Inspect schema", f"{len(rows)} records across {len(profile)} columns")
    dup = len(rows) - len({tuple(r.items()) for r in rows})
    record("Profile dataset", f"{dup} repeated rows; {sum(c['missing'] for c in profile)} empty cells")
    ident, _ = fields(rows)
    trim = bool(ident and any(r[ident] != r[ident].strip() for r in rows))
    candidates = candidate_plans_for_rows(rows, locale=locale)
    outcome = determine_verdict(initial_eval, has_reference=expected is not None, ref_invalid=ref_invalid)
    chosen: list[str] = []
    changes: list[dict[str, Any]] = []
    output: list[dict[str, str]] = rows
    final_eval = initial_eval
    tokens = 0
    source_mode = "demo"

    if advisor and expected is not None:
        try:
            choice, usage = advisor({"duplicates": dup, "noncanonical_identifiers": trim, "checks": initial_eval["checks"]})
            suggested = {
                "trim": ["Trim identifier"],
                "dedupe": ["Remove exact duplicates"],
                "combined": ["Trim identifier", "Remove exact duplicates"],
                "inspect": [],
            }[choice]
            candidates = [suggested] + [p for p in candidates if p != suggested]
            tokens, source_mode = usage.get("totalTokenCount", 0), "gemini"
            record("Gemini planner", "Selected " + choice)
        except Exception:
            source_mode = "fallback"
            record("Planner recovery", "Provider unavailable or proposal invalid. Using bounded local plans.", ok=False)

    if ref_invalid:
        record("Inspect reference", "Reference has ambiguous IDs, amounts or schema", ok=False)
    elif expected is not None:
        chosen, output, changes, final_eval, outcome = _search_verified_plan(
            rows, ref, hold, holdref, candidates, locale, record
        )
    else:
        chosen = max([c for c in candidates if c], key=len, default=[])
        output, changes = apply_plan(rows, chosen, locale=locale)
        final_eval = evaluate_checks(output, ref=None, hold=None, holdref=None, plan=chosen, locale=locale)
        outcome = determine_verdict(final_eval, has_reference=False, ref_invalid=False)

    record("Verification", outcome, ok=outcome != "REJECTED")
    return {
        "source": source_mode,
        "series": compute_series(rows, output, ref),
        "issues": warnings,
        "tokens": tokens,
        "status": outcome,
        "contract": final_eval["contract"],
        "checks_detail": final_eval["checks_detail"],
        "check_counts": final_eval["check_counts"],
        "profile": profile,
        "plan": chosen,
        "trace": trace,
        "before": initial_eval["checks"],
        "after": final_eval["checks"],
        "records": len(rows),
        "output_count": len(output),
        "duplicates": dup,
        "changes": changes[:30],
        "changed": len(changes),
        "output": output,
        "has_reference": expected is not None,
        "holdout": final_eval["holdout_passed"],
        "holdout_provenance": final_eval["holdout_provenance"],
        "preview": rows[:8],
        "regression_test": build_regression_test(rows, ref, chosen, outcome, hold=hold, holdref=holdref, locale=locale),
        "elapsed": round((time.perf_counter() - start) * 1000, 2),
    }


def demo(case: str) -> dict[str, Any]:
    """Run deterministic offline triage against a named synthetic settlement fixture."""
    import random

    def make(seed: int) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        """Generate paired synthetic source and clean reference rows."""
        rng = random.Random(seed)
        clean = [
            dict(order_id=f"TX-{seed+i}", amount=str(rng.randrange(1200, 9600)), currency="INR", channel=rng.choice(["Web", "Retail"]))
            for i in range(36)
        ]
        source = [r.copy() for r in clean]
        if case in ("duplicate", "mixed"):
            source += [r.copy() for r in source[5:9]]
        if case == "mixed":
            source[0]["order_id"] += " "
        if case == "mismatch":
            source[3]["amount"] = "100"
        return source, clean

    return investigate(*make(4100), *make(8100))

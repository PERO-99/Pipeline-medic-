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
    cleaned = re.sub(r"[().]", " ", name.lower())
    return re.sub(r"[\s_\-]+", "_", cleaned).strip("_")
ISO_CURRENCIES = {"USD", "INR", "EUR", "GBP", "CAD", "AUD", "SGD", "JPY", "CHF"}
SYMBOL_CURRENCIES = {"₹": "INR", "€": "EUR", "£": "GBP", "¥": "JPY"}
AMBIGUOUS_SYMBOLS = {"$"}
ALL_REPAIRS = ("Trim identifier", "Normalize amounts", "Standardize ISO dates", "Remove exact duplicates")


def _rows_from_reader(reader: Any) -> list[dict[str, str]]:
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
    raw = text.encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Inline CSV must be under 512 KiB.")
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    return _rows_from_reader(reader)


def ingest(file: dict[str, Any]) -> list[dict[str, str]]:
    if not isinstance(file, dict) or not isinstance(file.get("name"), str) or not isinstance(file.get("data"), str):
        raise ValueError("Select a CSV or XLSX file.")
    raw = base64.b64decode(file["data"], validate=True)
    if len(raw) > MAX_BYTES:
        raise ValueError("Each file must be under 512 KiB.")
    name_lower = file["name"].lower()
    book = None
    if name_lower.endswith(".csv"):
        reader: Any = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    elif name_lower.endswith(".xlsx"):
        from openpyxl import load_workbook

        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if len(archive.infolist()) > 150 or sum(x.file_size for x in archive.infolist()) > 3000000:
                raise ValueError("Workbook exceeds expanded size limit.")
            for entry in archive.namelist():
                if entry.endswith((".xml", ".rels")):
                    xml = archive.read(entry).lower()
                    if b"<!doctype" in xml or b"<!entity" in xml or b"\x00" in xml:
                        raise ValueError("Unsupported workbook XML.")
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        sheet = book.active
        if sheet is None:
            raise ValueError("Workbook has no active sheet.")
        sheet.reset_dimensions()
        reader = sheet.values
    else:
        raise ValueError("Select a CSV or XLSX file.")

    try:
        return _rows_from_reader(reader)
    finally:
        if book is not None:
            book.close()


def numeric(value: str) -> Decimal | None:
    stripped = value.strip()
    if not re.fullmatch(r"[+-]?\d{1,16}(?:\.\d{1,8})?", stripped):
        return None
    try:
        return Decimal(stripped)
    except InvalidOperation:
        return None


def parse_money_cell(value: str, declared_currency: str | None = None) -> tuple[Decimal | None, str | None, str | None, str | None]:
    raw = str(value).strip()
    if not raw:
        return None, None, None, "Empty amount value."
    if numeric(raw) is not None:
        return numeric(raw), None, raw, None

    found_code: str | None = None
    found_symbol: str | None = None
    body = raw
    m_prefix = re.match(r"^(USD|INR|EUR|GBP|CAD|AUD|SGD|JPY|CHF)\b\s*(.*)$", body, flags=re.IGNORECASE)
    if m_prefix:
        found_code = m_prefix.group(1).upper()
        body = m_prefix.group(2).strip()
    m_suffix = re.match(r"^(.*?)\s*\b(USD|INR|EUR|GBP|CAD|AUD|SGD|JPY|CHF)$", body, flags=re.IGNORECASE)
    if m_suffix:
        code = m_suffix.group(2).upper()
        if found_code and found_code != code:
            return None, None, None, f"Conflicting currency codes in cell ({found_code} vs {code})."
        found_code = code
        body = m_suffix.group(1).strip()

    sign = ""
    if body.startswith(("+", "-")):
        sign, body = body[0], body[1:].strip()

    for sym in (*SYMBOL_CURRENCIES, *AMBIGUOUS_SYMBOLS):
        if body.startswith(sym):
            found_symbol = sym
            body = body[len(sym):].strip()
            break
    if not sign and body.startswith(("+", "-")):
        sign, body = body[0], body[1:].strip()

    if not body:
        return None, None, None, "Amount contains no numeric digits."

    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,8})?", body) or re.fullmatch(r"\d{1,16}(?:\.\d{1,8})?", body):
        normalized = sign + body.replace(",", "")
        dec = numeric(normalized)
        if dec is None:
            return None, None, None, "Numeric overflow or invalid decimal."
        resolved_currency = found_code
        if found_symbol in SYMBOL_CURRENCIES:
            sym_code = SYMBOL_CURRENCIES[found_symbol]
            if resolved_currency and resolved_currency != sym_code:
                return None, None, None, f"Symbol {found_symbol} conflicts with {resolved_currency}."
            resolved_currency = sym_code
        elif found_symbol in AMBIGUOUS_SYMBOLS:
            if resolved_currency:
                pass
            elif declared_currency and declared_currency.strip().upper() in ISO_CURRENCIES:
                resolved_currency = declared_currency.strip().upper()
            else:
                return dec, "AMBIGUOUS:$", normalized, "Dollar sign '$' is ambiguous (USD/CAD/AUD/SGD) without explicit currency column."
        if declared_currency:
            decl = declared_currency.strip().upper()
            if resolved_currency and decl and resolved_currency != decl:
                return dec, resolved_currency, normalized, f"Cell currency {resolved_currency} disagrees with column currency {decl}."
        return dec, resolved_currency, normalized, None

    if re.fullmatch(r"\d{1,3}(?:\.\d{3})*,\d{1,2}", body) or re.fullmatch(r"\d+,\d{1,2}", body):
        return None, None, None, "Ambiguous comma/decimal separator requires explicit locale format."
    return None, None, None, "Unsupported amount format."


def clean_amount_text(value: str, declared_currency: str | None = None) -> str | None:
    dec, resolved_ccy, normalized, err = parse_money_cell(value, declared_currency=declared_currency)
    if dec is None or normalized is None or err:
        return None
    if resolved_ccy and not (declared_currency and declared_currency.strip()):
        return None
    if normalized != value:
        return normalized
    return None


def amount_unit_for_column(col_name: str | None) -> str:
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
    if not rows:
        return []
    return [
        key for key in rows[0]
        if _norm_header(key) in DATE_GROUPS or "date" in key.lower() or "timestamp" in key.lower()
    ]


def _unmapped_temporal_candidates(rows: list[dict[str, str]], recognized: list[str]) -> list[str]:
    if not rows:
        return []
    rec_set = set(recognized)
    candidates: list[str] = []
    for key in rows[0]:
        if key in rec_set:
            continue
        norm = _norm_header(key)
        if norm.endswith("_at") or norm.endswith("_time"):
            candidates.append(key)
    return candidates


def _semantic_date_group(col_name: str) -> str:
    norm = _norm_header(col_name)
    if norm in DATE_GROUPS:
        return DATE_GROUPS[norm]
    return norm


def parse_date_or_timestamp(value: str, locale: str | None = None) -> tuple[str | None, str | None]:
    s = value.strip()
    if not s:
        return None, "Empty date value."

    m_ts = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?", s)
    if m_ts:
        try:
            iso_candidate = s.replace(" ", "T")
            if iso_candidate.endswith("Z"):
                iso_candidate = iso_candidate[:-1] + "+00:00"
            dt = datetime.datetime.fromisoformat(iso_candidate)
            if dt.tzinfo is not None:
                dt_utc = dt.astimezone(datetime.UTC).replace(microsecond=0)
                return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), None
            return dt.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%S"), None
        except ValueError:
            return None, f"Invalid calendar timestamp '{s}'."

    m_iso = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return datetime.date(y, mo, d).isoformat(), None
        except ValueError:
            return None, f"Invalid calendar date '{s}'."

    m_slash = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
    if m_slash:
        a, b, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        if a > 12 and 1 <= b <= 12:
            d, mo = a, b
        elif b > 12 and 1 <= a <= 12:
            mo, d = a, b
        elif a == b and 1 <= a <= 12:
            d, mo = a, b
        elif locale == "dayfirst":
            d, mo = a, b
        elif locale == "monthfirst":
            mo, d = a, b
        else:
            return None, f"Ambiguous date '{s}' requires explicit locale (DD/MM/YYYY vs MM/DD/YYYY)."
        try:
            return datetime.date(y, mo, d).isoformat(), None
        except ValueError:
            return None, f"Invalid calendar date '{s}'."

    return None, f"Unsupported date format '{s}'."


def _infer_dayfirst(values: list[str], locale: str | None = None) -> bool | None:
    if locale == "dayfirst":
        return True
    if locale == "monthfirst":
        return False
    day_votes = 0
    month_votes = 0
    for v in values:
        m_slash = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", v.strip())
        if m_slash:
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
    locale = "dayfirst" if dayfirst is True else ("monthfirst" if dayfirst is False else None)
    parsed, err = parse_date_or_timestamp(value, locale=locale)
    if err or parsed is None:
        return None
    if parsed != value:
        return parsed
    return None


def _resolve_currency_columns(rows: list[dict[str, str]]) -> tuple[str | None, list[str], str | None]:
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


def _resolve_unit_contract(rows: list[dict[str, str]], amt_col: str | None, declared_unit: str | None = None) -> tuple[str, str | None, str | None]:
    if declared_unit:
        norm_decl = MONETARY_UNIT_ALIASES.get(declared_unit.strip().lower())
        if norm_decl:
            return norm_decl, None, None
        return "unknown", None, f"Unsupported declared unit '{declared_unit}'."
    if rows:
        norm_map = {_norm_header(k): k for k in rows[0]}
        for uk in UNIT_COLUMNS:
            if uk in norm_map:
                ucol = norm_map[uk]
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
        if "unit" in norm_map:
            ucol = norm_map["unit"]
            vals = [r[ucol].strip().lower() for r in rows if r[ucol].strip()]
            if vals and not all(v in NON_MONETARY_UNITS for v in vals):
                return "ambiguous", ucol, f"Generic 'unit' column ({vals[:3]}) requires explicit monetary unit confirmation."
    return amount_unit_for_column(amt_col), None, None


def build_contract(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None = None,
    declared_currency: str | None = None,
    declared_unit: str | None = None,
) -> dict[str, Any]:
    headers = list(rows[0]) if rows else []
    low_map = {k.lower().strip(): k for k in headers}
    norm_map = {_norm_header(k): k for k in headers}
    norm_id = {_norm_header(k) for k in ID_COLUMNS}
    norm_amt = {_norm_header(k) for k in (*MAJOR_AMOUNT_COLUMNS, *MINOR_AMOUNT_UNITS)}

    primary_key = next((low_map[k] for k in ID_COLUMNS if k in low_map), None) or next((norm_map[k] for k in norm_map if k in norm_id), None)
    amount_field = next((low_map[k] for k in (*MAJOR_AMOUNT_COLUMNS, *MINOR_AMOUNT_UNITS) if k in low_map), None) or next((norm_map[k] for k in norm_map if k in norm_amt), None)
    currency_field, curr_conflicts, sugg_curr = _resolve_currency_columns(rows)
    src_unit, unit_field, unit_issue = _resolve_unit_contract(rows, amount_field, declared_unit=declared_unit)
    date_cols = _date_columns(rows)
    unmapped_temporal = _unmapped_temporal_candidates(rows, date_cols)

    suggested: dict[str, str] = {}
    if not primary_key:
        cand = next((low_map[k] for k in SUGGESTED_ID_COLUMNS if k in low_map), None)
        if cand:
            suggested[cand] = "primary_key"
    if not amount_field:
        cand = next((low_map[k] for k in SUGGESTED_AMOUNT_COLUMNS if k in low_map), None)
        if cand:
            suggested[cand] = "amount_field"
    if not currency_field and sugg_curr:
        suggested[sugg_curr] = "currency_field"
    for tc in unmapped_temporal:
        suggested[tc] = "temporal_field"
    if unit_issue and unit_field:
        suggested[unit_field] = "amount_unit"

    ref_headers = list(ref[0]) if ref else []
    ref_low = {k.lower().strip(): k for k in ref_headers}
    ref_norm = {_norm_header(k): k for k in ref_headers}
    ref_primary = next((ref_low[k] for k in ID_COLUMNS if k in ref_low), None) or next((ref_norm[k] for k in ref_norm if k in norm_id), None)
    ref_amount = next((ref_low[k] for k in (*MAJOR_AMOUNT_COLUMNS, *MINOR_AMOUNT_UNITS) if k in ref_low), None) or next((ref_norm[k] for k in ref_norm if k in norm_amt), None)
    ref_currency, ref_curr_conflicts, ref_sugg_curr = _resolve_currency_columns(ref) if ref else (None, [], None)
    ref_unit, ref_unit_field, ref_unit_issue = _resolve_unit_contract(ref, ref_amount, declared_unit=declared_unit) if ref else (None, None, None)
    ref_date_cols = _date_columns(ref) if ref else []
    ref_unmapped_temporal = _unmapped_temporal_candidates(ref, ref_date_cols) if ref else []

    if ref and not ref_primary:
        cand = next((ref_low[k] for k in SUGGESTED_ID_COLUMNS if k in ref_low), None)
        if cand:
            suggested[f"ref:{cand}"] = "primary_key"
    if ref and not ref_amount:
        cand = next((ref_low[k] for k in SUGGESTED_AMOUNT_COLUMNS if k in ref_low), None)
        if cand:
            suggested[f"ref:{cand}"] = "amount_field"
    if ref and not ref_currency and ref_sugg_curr:
        suggested[f"ref:{ref_sugg_curr}"] = "currency_field"
    for tc in ref_unmapped_temporal:
        suggested[f"ref:{tc}"] = "temporal_field"

    matched_dates: list[tuple[str, str, str]] = []
    if ref:
        ref_by_group = {_semantic_date_group(c): c for c in ref_date_cols}
        for src_col in date_cols:
            grp = _semantic_date_group(src_col)
            if grp in ref_by_group:
                matched_dates.append((grp, src_col, ref_by_group[grp]))

    required_fields = [f for f in (primary_key, amount_field) if f]
    if currency_field or ref_currency:
        required_fields.extend([f for f in (currency_field,) if f and f not in required_fields])
    if unit_field:
        required_fields.append(unit_field)
    for _, src_col, _ in matched_dates:
        if src_col not in required_fields:
            required_fields.append(src_col)

    optional_fields = [h for h in headers if h not in required_fields]
    fields_compared = [f for f in (primary_key, amount_field, currency_field, unit_field) if f] + [src for _, src, _ in matched_dates]
    fields_not_compared = [h for h in headers if h not in fields_compared]
    unmapped_material = list(unmapped_temporal) + ([sugg_curr] if sugg_curr else []) + ([unit_field] if unit_issue and unit_field else [])
    needs_confirmation = bool(suggested or curr_conflicts or ref_curr_conflicts or unit_issue or ref_unit_issue or not primary_key or not amount_field)
    return {
        "primary_key": primary_key,
        "amount_field": amount_field,
        "amount_unit": src_unit,
        "unit_field": unit_field,
        "unit_issue": unit_issue or ref_unit_issue,
        "currency_field": currency_field,
        "declared_currency": declared_currency.strip().upper() if declared_currency else None,
        "conflicting_currency_fields": curr_conflicts or ([f"ref:{c}" for c in ref_curr_conflicts] if ref_curr_conflicts else []),
        "date_fields": date_cols,
        "matched_date_fields": matched_dates,
        "unmapped_temporal_candidates": unmapped_temporal,
        "unmapped_material_fields": unmapped_material,
        "recognized_fields": fields_compared,
        "fields_compared": fields_compared,
        "fields_not_compared": fields_not_compared,
        "required_fields": required_fields,
        "optional_fields": optional_fields,
        "supported_transformations": list(ALL_REPAIRS),
        "expected_uniqueness": "unique_per_primary_key",
        "reference_fields": {
            "primary_key": ref_primary,
            "amount_field": ref_amount,
            "amount_unit": ref_unit,
            "unit_field": ref_unit_field,
            "currency_field": ref_currency,
            "date_fields": ref_date_cols,
        },
        "suggested_mappings": suggested,
        "needs_confirmation": needs_confirmation,
    }


def columns(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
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
    if not rows:
        return None, None
    names = {key.lower().strip(): key for key in rows[0]}
    ident = next((names[k] for k in ID_COLUMNS if k in names), None)
    amount = next((names[k] for k in (*MAJOR_AMOUNT_COLUMNS, *MINOR_AMOUNT_UNITS) if k in names), None)
    return ident, amount


def _currency_field(rows: list[dict[str, str]]) -> str | None:
    return _resolve_currency_columns(rows)[0]


def _date_issues(rows: list[dict[str, str]], locale: str | None = None) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for key in _date_columns(rows):
        values = [r[key].strip() for r in rows if r[key].strip()]
        patterns = {re.sub(r"[0-9]+", "N", x) for x in values}
        if len(patterns) > 1:
            findings.append({"issue": "Mixed date formats", "evidence": f"{key}: {len(patterns)} distinct value shapes"})
        dayfirst = _infer_dayfirst(values, locale=locale)
        eff_locale = "dayfirst" if dayfirst is True else ("monthfirst" if dayfirst is False else None)
        invalid_msgs = []
        for val in values:
            _, err = parse_date_or_timestamp(val, locale=eff_locale)
            if err:
                invalid_msgs.append(err)
        if invalid_msgs:
            findings.append({"issue": "Date validation", "evidence": f"{key}: {invalid_msgs[0]}"})
    return findings


def issues(rows: list[dict[str, str]], ref: list[dict[str, str]] | None = None, locale: str | None = None) -> list[dict[str, str]]:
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
            findings.append({"issue": "Amount unit mismatch", "evidence": f"Source uses '{contract['amount_unit']}' vs reference '{ref_unit}'."})
    if contract["suggested_mappings"]:
        findings.append({"issue": "Unconfirmed field mapping", "evidence": f"Suggested mappings require confirmation: {contract['suggested_mappings']}"})
    findings.extend(_date_issues(rows, locale=locale))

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
            findings.append({"issue": "Mixed currencies", "evidence": f"{curr_col}: {len(nonempty)} currency labels; implicit conversion disallowed"})
    elif ref and _currency_field(ref):
        findings.append({"issue": "Missing currency", "evidence": f"Reference defines '{_currency_field(ref)}' while source has no currency column"})

    _, amt_col = fields(rows)
    if amt_col and not curr_col:
        ambig = [r[amt_col] for r in rows if "$" in r[amt_col]]
        if ambig:
            findings.append({"issue": "Ambiguous currency symbol", "evidence": f"{amt_col}: '$' requires an explicit ISO currency column (USD/CAD/AUD)"})
    return findings


def ledger(rows: list[dict[str, str]] | None) -> dict[str, Decimal] | None:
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
            dec, resolved_ccy, _, perr = parse_money_cell(r[amt_col], declared_currency=decl_c or None) if amt_col else (None, None, None, "No amount")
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


def _eval_currency_and_unit(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    contract: dict[str, Any],
    fx_policy: dict[str, Any] | None,
    declared_currency: str | None,
) -> dict[str, Any]:
    ident = contract["primary_key"]
    amt_col = contract["amount_field"]
    curr_col = contract["currency_field"]
    ref_curr_col = contract["reference_fields"]["currency_field"]
    src_unit = contract["amount_unit"]
    ref_unit = contract["reference_fields"]["amount_unit"]

    curr_issue_ids: list[str] = []
    curr_reasons: list[str] = []
    if contract["conflicting_currency_fields"]:
        curr_reasons.append(f"Conflicting currency columns in file: {contract['conflicting_currency_fields']}")
    src_curr_by_key: dict[str, str | None] = {}
    ref_curr_by_key: dict[str, str | None] = {}
    src_currencies_seen: set[str] = set()
    for i, r in enumerate(rows, 2):
        rid = r[ident].strip() if ident else f"row-{i}"
        ccy, c_err = _effective_row_currency(r, curr_col, amt_col, declared_currency=declared_currency)
        src_curr_by_key[rid] = ccy
        if ccy:
            src_currencies_seen.add(ccy)
        if c_err:
            curr_issue_ids.append(rid)
            curr_reasons.append(f"{rid}: {c_err}")
        elif ccy is None:
            curr_issue_ids.append(rid)
            curr_reasons.append(f"{rid}: missing currency metadata")
    if len(src_currencies_seen) > 1 and not fx_policy:
        curr_reasons.append(f"Mixed currencies in batch: {sorted(src_currencies_seen)}")
    if ref:
        ref_id = contract["reference_fields"]["primary_key"]
        ref_amt = contract["reference_fields"]["amount_field"]
        for i, r in enumerate(ref, 2):
            rid = r[ref_id].strip() if ref_id else f"ref-{i}"
            r_ccy, r_err = _effective_row_currency(r, ref_curr_col, ref_amt, declared_currency=declared_currency)
            ref_curr_by_key[rid] = r_ccy
            if r_err:
                curr_issue_ids.append(rid)
                curr_reasons.append(f"ref {rid}: {r_err}")
            elif r_ccy is None:
                curr_issue_ids.append(rid)
                curr_reasons.append(f"ref {rid}: missing currency metadata")
        for rid, s_ccy in src_curr_by_key.items():
            if rid in ref_curr_by_key:
                r_ccy = ref_curr_by_key[rid]
                if (s_ccy or "") != (r_ccy or ""):
                    curr_issue_ids.append(rid)
                    if not s_ccy or not r_ccy:
                        curr_reasons.append(f"{rid}: missing currency metadata ({s_ccy or 'none'} vs {r_ccy or 'none'})")
                    else:
                        curr_reasons.append(f"{rid}: currency mismatch ({s_ccy} vs {r_ccy}); implicit conversion rejected")

    unit_ok = True
    unit_reason = None
    if contract["unit_issue"]:
        unit_ok = False
        unit_reason = contract["unit_issue"]
    elif ref and src_unit != ref_unit:
        unit_ok = False
        unit_reason = f"Unit mismatch: source '{amt_col}' ({src_unit}) vs reference '{contract['reference_fields']['amount_field']}' ({ref_unit})."
    elif src_unit in ("unknown", "mixed", "ambiguous"):
        unit_ok = False
        unit_reason = f"Source amount unit '{src_unit}' requires explicit confirmation."
    elif src_unit in ("paise", "cents") and not ref:
        unit_reason = f"Source uses minor unit ({src_unit}); confirm target unit before reconciliation."
    return {
        "curr_issue_ids": curr_issue_ids,
        "curr_reasons": curr_reasons,
        "src_currencies_seen": src_currencies_seen,
        "unit_ok": unit_ok,
        "unit_reason": unit_reason,
    }


def _eval_dates(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    contract: dict[str, Any],
    locale: str | None,
    declared_timezone: str | None,
) -> dict[str, Any]:
    ident = contract["primary_key"]
    date_err_ids: list[str] = []
    date_err_msgs: list[str] = []
    date_cols = contract["date_fields"]
    parsed_src_dates: dict[str, dict[str, str]] = {}
    for col in date_cols:
        col_vals = [r[col].strip() for r in rows if r[col].strip()]
        dayfirst = _infer_dayfirst(col_vals, locale=locale)
        eff_locale = "dayfirst" if dayfirst is True else ("monthfirst" if dayfirst is False else None)
        col_shapes = {re.sub(r"[0-9]+", "N", v) for v in col_vals}
        if len(col_shapes) > 1:
            date_err_msgs.append(f"{col}: mixed date formats ({len(col_shapes)} shapes)")
        parsed_src_dates[col] = {}
        for i, r in enumerate(rows, 2):
            rid = r[ident].strip() if ident else f"row-{i}"
            val = r[col].strip()
            if not val:
                date_err_ids.append(rid)
                date_err_msgs.append(f"{rid}: missing {col}")
                continue
            iso, derr = parse_date_or_timestamp(val, locale=eff_locale)
            if derr or iso is None:
                date_err_ids.append(rid)
                date_err_msgs.append(f"{rid}: {derr}")
            else:
                parsed_src_dates[col][rid] = iso

    date_recon_ids: list[str] = []
    date_recon_msgs: list[str] = []
    if ref and contract["matched_date_fields"]:
        ref_id = contract["reference_fields"]["primary_key"]
        for _, src_dcol, ref_dcol in contract["matched_date_fields"]:
            r_vals = [r[ref_dcol].strip() for r in ref if r[ref_dcol].strip()]
            r_dayfirst = _infer_dayfirst(r_vals, locale=locale)
            r_locale = "dayfirst" if r_dayfirst is True else ("monthfirst" if r_dayfirst is False else None)
            ref_date_map: dict[str, str] = {}
            for i, r in enumerate(ref, 2):
                rid = r[ref_id].strip() if ref_id else f"ref-{i}"
                iso, derr = parse_date_or_timestamp(r[ref_dcol], locale=r_locale)
                if derr or iso is None:
                    date_recon_ids.append(rid)
                    date_recon_msgs.append(f"ref {rid}: {derr}")
                else:
                    ref_date_map[rid] = iso
            for rid, s_iso in parsed_src_dates.get(src_dcol, {}).items():
                if rid in ref_date_map:
                    r_iso = ref_date_map[rid]
                    if ("T" in s_iso and "T" in r_iso) and (s_iso.endswith("Z") != r_iso.endswith("Z")) and not declared_timezone:
                        date_recon_ids.append(rid)
                        date_recon_msgs.append(f"{rid} {src_dcol}: naive vs timezone-aware timestamp requires explicit timezone policy")
                    elif r_iso != s_iso:
                        date_recon_ids.append(rid)
                        date_recon_msgs.append(f"{rid} {src_dcol}: {s_iso} vs reference {ref_dcol} {r_iso}")
    elif ref and contract["date_fields"] and contract["reference_fields"]["date_fields"] and not contract["matched_date_fields"]:
        date_recon_msgs.append(
            f"Temporal columns differ semantically ({contract['date_fields']} vs {contract['reference_fields']['date_fields']}) and require explicit mapping"
        )
    return {
        "date_err_ids": date_err_ids,
        "date_err_msgs": date_err_msgs,
        "date_cols": date_cols,
        "date_recon_ids": date_recon_ids,
        "date_recon_msgs": date_recon_msgs,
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
    contract = build_contract(rows, ref, declared_currency=declared_currency, declared_unit=declared_unit)
    ident = contract["primary_key"]
    amt_col = contract["amount_field"]
    src_unit = contract["amount_unit"]
    ref_unit = contract["reference_fields"]["amount_unit"]

    id_amt = _eval_identifiers_and_amounts(rows, contract)
    keys = id_amt["keys"]
    bad_id_keys = id_amt["bad_id_keys"]
    dup_keys = id_amt["dup_keys"]
    conflicting_dup_keys = id_amt["conflicting_dup_keys"]
    bad_amt_ids = id_amt["bad_amt_ids"]
    ambig_amt_ids = id_amt["ambig_amt_ids"]
    parsed_amounts = id_amt["parsed_amounts"]
    parsed_magnitude_by_key = id_amt["parsed_magnitude_by_key"]
    missing_req_ids = id_amt["missing_req_ids"]

    expected = ledger(ref) if ref else None
    actual = ledger(rows)

    ccy_unit = _eval_currency_and_unit(rows, ref, contract, fx_policy, declared_currency)
    curr_issue_ids = ccy_unit["curr_issue_ids"]
    curr_reasons = ccy_unit["curr_reasons"]
    src_currencies_seen = ccy_unit["src_currencies_seen"]
    unit_ok = ccy_unit["unit_ok"]
    unit_reason = ccy_unit["unit_reason"]

    dt_eval = _eval_dates(rows, ref, contract, locale, declared_timezone)
    date_err_ids = dt_eval["date_err_ids"]
    date_err_msgs = dt_eval["date_err_msgs"]
    date_cols = dt_eval["date_cols"]
    date_recon_ids = dt_eval["date_recon_ids"]
    date_recon_msgs = dt_eval["date_recon_msgs"]

    coverage_ok = expected is not None and set(keys) == set(expected) and len(keys) == len(expected)
    missing_cov_ids = sorted(set(expected or {}) - set(keys)) + sorted(set(keys) - set(expected or {})) if expected is not None else []
    amt_mismatch_ids = [
        k for k in (actual or {}) if expected is not None and k in expected and actual and actual[k] != expected[k]
    ]
    per_tx_ok = actual is not None and expected is not None and actual == expected
    total_ok = expected is not None and len(parsed_amounts) == len(rows) and bool(parsed_amounts) and sum(parsed_amounts, Decimal(0)) == sum(expected.values(), Decimal(0))

    schema_issues = []
    if ref:
        m_cols = sorted(set(ref[0]) - set(rows[0]))
        e_cols = sorted(set(rows[0]) - set(ref[0]))
        if (m_cols or e_cols) and unit_ok:
            schema_issues.append(f"Ref-only: {m_cols}; source-only: {e_cols}")
    if contract["needs_confirmation"]:
        schema_issues.append(f"Unconfirmed mapping: {contract['suggested_mappings'] or 'missing primary key or amount field'}")

    hold_ok: bool | None = None
    hold_status = "NOT_APPLICABLE"
    hold_reason: str | None = None
    hold_ids: list[str] = []
    if hold is not None and holdref is not None:
        hold_applied, _ = apply_plan(hold, plan or [], locale=locale) if plan else (hold, [])
        hold_eval = _evaluate_holdout_pair(
            rows, expected, hold_applied, holdref, locale=locale,
            declared_currency=declared_currency, declared_unit=declared_unit, declared_timezone=declared_timezone,
        )
        hold_ok = hold_eval["passed"]
        hold_status = "PASS" if hold_ok else ("NEEDS_EVIDENCE" if hold_eval["needs_evidence"] else "FAIL")
        hold_reason = hold_eval["reason"]
        hold_ids = hold_eval["affected_ids"]

    only_currency_pending = bool(ambig_amt_ids) and not bad_amt_ids
    mag_mismatch_ids = [
        k for k, v in parsed_magnitude_by_key.items() if expected is not None and k in expected and v != expected[k]
    ]
    amt_status = "PASS" if (bool(rows) and bool(amt_col) and not bad_amt_ids and not ambig_amt_ids) else ("NEEDS_EVIDENCE" if only_currency_pending and amt_col else "FAIL")
    per_tx_status = "PASS" if per_tx_ok else ("NOT_APPLICABLE" if expected is None else ("NEEDS_EVIDENCE" if only_currency_pending and coverage_ok and not dup_keys and not mag_mismatch_ids else "FAIL"))
    total_status = "PASS" if total_ok else ("NOT_APPLICABLE" if expected is None else "FAIL")
    checks_list: list[dict[str, Any]] = [
        {
            "name": "Identifier completeness",
            "passed": bool(keys) and not bad_id_keys,
            "status": "PASS" if (bool(keys) and not bad_id_keys) else "FAIL",
            "evidence": f"{len(keys)} primary keys checked",
            "failure_reason": f"Missing or untrimmed IDs: {bad_id_keys[:5]}" if bad_id_keys else ("No identifier field mapped." if not ident else None),
            "affected_ids": bad_id_keys[:10],
            "blocking": True,
        },
        {
            "name": "Identifier uniqueness",
            "passed": bool(keys) and not dup_keys,
            "status": "PASS" if (bool(keys) and not dup_keys) else "FAIL",
            "evidence": f"{len(set(keys))}/{len(keys)} unique identifiers",
            "failure_reason": f"Duplicate IDs present: {dup_keys[:5]}" if dup_keys else None,
            "affected_ids": dup_keys[:10],
            "blocking": True,
        },
        {
            "name": "Numeric amount validity",
            "passed": bool(rows) and bool(amt_col) and not bad_amt_ids and not ambig_amt_ids,
            "status": amt_status,
            "evidence": f"{len(parsed_amounts)}/{len(rows)} valid Decimal amounts",
            "failure_reason": (
                f"Amount cells retain currency symbols requiring currency confirmation: {ambig_amt_ids[:5]}"
                if only_currency_pending
                else (f"Non-canonical or invalid amount cells on {bad_amt_ids[:5]}" if bad_amt_ids else ("No amount column mapped." if not amt_col else None))
            ),
            "affected_ids": (bad_amt_ids or ambig_amt_ids)[:10],
            "blocking": True,
        },
        {
            "name": "Reference coverage",
            "passed": coverage_ok,
            "status": "PASS" if coverage_ok else ("NOT_APPLICABLE" if expected is None else "FAIL"),
            "evidence": f"{len(keys)} source vs {len(expected) if expected else 0} reference records",
            "failure_reason": "No valid reference ledger." if expected is None else (f"Key mismatch: {missing_cov_ids[:5]}" if not coverage_ok else None),
            "affected_ids": missing_cov_ids[:10],
            "blocking": True,
        },
        {
            "name": "Per-transaction amount reconciliation",
            "passed": per_tx_ok,
            "status": per_tx_status,
            "evidence": f"{len(actual or {}) - len(amt_mismatch_ids)}/{len(expected or {})} exact per-transaction amount matches",
            "failure_reason": "No reference ledger." if expected is None else (f"Amount mismatch on {(mag_mismatch_ids or amt_mismatch_ids)[:5]}" if (mag_mismatch_ids or amt_mismatch_ids) else ("Currency symbol confirmation required before reconciling amounts." if per_tx_status == "NEEDS_EVIDENCE" else ("Duplicate or invalid source rows prevent per-row comparison." if not per_tx_ok else None))),
            "affected_ids": (mag_mismatch_ids or amt_mismatch_ids)[:10],
            "blocking": True,
        },
        {
            "name": "Total reconciliation",
            "passed": total_ok,
            "status": total_status,
            "evidence": f"Source sum {sum(parsed_amounts, Decimal(0))} vs expected {sum(expected.values(), Decimal(0)) if expected else 'none'}",
            "failure_reason": None if total_ok or expected is None else "Aggregate batch total disagrees with reference.",
            "affected_ids": [],
            "blocking": True,
        },
        {
            "name": "Currency consistency",
            "passed": not curr_reasons,
            "status": "PASS" if not curr_reasons else ("NEEDS_EVIDENCE" if any("missing" in r or "ambiguous" in r for r in curr_reasons) and not any("mismatch" in r or "conflict" in r for r in curr_reasons) else "FAIL"),
            "evidence": f"Detected currencies: {sorted(src_currencies_seen) or ['implicit/none']}",
            "failure_reason": curr_reasons[0] if curr_reasons else None,
            "affected_ids": list(dict.fromkeys(curr_issue_ids))[:10],
            "blocking": True,
        },
        {
            "name": "Amount-unit consistency",
            "passed": unit_ok,
            "status": "PASS" if unit_ok else "NEEDS_EVIDENCE",
            "evidence": f"Source unit '{src_unit}'" + (f" vs reference '{ref_unit}'" if ref else ""),
            "failure_reason": unit_reason,
            "affected_ids": [],
            "blocking": True,
        },
        {
            "name": "Date validity",
            "passed": not date_err_msgs,
            "status": "PASS" if not date_err_msgs else ("FAIL" if any("Invalid calendar date" in m or "Invalid calendar timestamp" in m for m in date_err_msgs) else "NEEDS_EVIDENCE"),
            "evidence": f"Date columns checked: {date_cols or ['none']}",
            "failure_reason": date_err_msgs[0] if date_err_msgs else None,
            "affected_ids": list(dict.fromkeys(date_err_ids))[:10],
            "blocking": True,
        },
        {
            "name": "Per-transaction date reconciliation",
            "passed": bool(ref and contract["matched_date_fields"]) and not date_recon_msgs,
            "status": (
                "NEEDS_EVIDENCE" if any("timezone policy" in m or "explicit mapping" in m for m in date_recon_msgs)
                else ("NOT_APPLICABLE" if not (ref and contract["matched_date_fields"]) else ("PASS" if not date_recon_msgs else "FAIL"))
            ),
            "evidence": f"Matched date columns: {[g for g, _, _ in contract['matched_date_fields']] or ['none']}",
            "failure_reason": date_recon_msgs[0] if date_recon_msgs else None,
            "affected_ids": list(dict.fromkeys(date_recon_ids))[:10],
            "blocking": True,
        },
        {
            "name": "Required-field completeness",
            "passed": not missing_req_ids,
            "status": "PASS" if not missing_req_ids else "NEEDS_EVIDENCE",
            "evidence": f"Required fields: {contract['required_fields']}",
            "failure_reason": f"Missing required cells on {missing_req_ids[:5]}" if missing_req_ids else None,
            "affected_ids": list(dict.fromkeys(missing_req_ids))[:10],
            "blocking": True,
        },
        {
            "name": "Schema compatibility",
            "passed": not schema_issues,
            "status": "PASS" if not schema_issues else "NEEDS_EVIDENCE",
            "evidence": f"{len(rows[0])} source columns",
            "failure_reason": schema_issues[0] if schema_issues else None,
            "affected_ids": [],
            "blocking": bool(contract["needs_confirmation"]),
        },
        {
            "name": "Duplicate transaction handling",
            "passed": not conflicting_dup_keys and not dup_keys,
            "status": "PASS" if (not conflicting_dup_keys and not dup_keys) else "FAIL",
            "evidence": f"{len(conflicting_dup_keys)} conflicting duplicate ID(s), {len(dup_keys)} total duplicate row(s)",
            "failure_reason": (
                f"Conflicting duplicate IDs (differing amount/currency/date): {conflicting_dup_keys[:5]}"
                if conflicting_dup_keys
                else (f"Exact duplicate rows remain: {dup_keys[:5]}" if dup_keys else None)
            ),
            "affected_ids": list(dict.fromkeys(conflicting_dup_keys or dup_keys))[:10],
            "blocking": True,
        },
        {
            "name": "Holdout verification",
            "passed": bool(hold_ok),
            "status": hold_status,
            "evidence": "Provenance: separately_supplied_holdout" if hold is not None else "No separate holdout batch supplied",
            "failure_reason": hold_reason,
            "affected_ids": hold_ids[:10],
            "blocking": hold is not None,
        },
    ]

    legacy_map = {
        "Identifier completeness": checks_list[0]["passed"],
        "Unique identifiers": checks_list[1]["passed"],
        "Numeric amounts": checks_list[2]["passed"],
        "Reference coverage": checks_list[3]["passed"],
        "Per-order reconciliation": checks_list[4]["passed"],
        "Total reconciliation": checks_list[5]["passed"],
        "Currency consistency": checks_list[6]["passed"],
        "Amount-unit consistency": checks_list[7]["passed"],
        "Date validity": checks_list[8]["passed"],
        "Per-transaction date reconciliation": checks_list[9]["passed"],
        "Required-field completeness": checks_list[10]["passed"],
        "Schema compatibility": checks_list[11]["passed"],
        "Duplicate transaction handling": checks_list[12]["passed"],
        "Holdout verification": checks_list[13]["passed"] if hold is not None else False,
    }
    check_counts = {
        "passed": sum(1 for c in checks_list if c["status"] == "PASS"),
        "applicable": sum(1 for c in checks_list if c["status"] != "NOT_APPLICABLE"),
        "not_applicable": sum(1 for c in checks_list if c["status"] == "NOT_APPLICABLE"),
        "total": len(checks_list),
    }
    return {
        "contract": contract,
        "checks": legacy_map,
        "checks_detail": checks_list,
        "check_counts": check_counts,
        "holdout_passed": hold_ok,
        "holdout_status": hold_status,
        "holdout_provenance": "separately_supplied_holdout" if hold is not None else None,
        "conflicting_duplicates": conflicting_dup_keys,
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
    if not hold or not holdref:
        return {"passed": False, "needs_evidence": True, "reason": "Empty separate holdout batch or reference.", "affected_ids": []}
    if fields(hold) != fields(source) or set(hold[0]) != set(source[0]):
        return {"passed": False, "needs_evidence": True, "reason": "Holdout schema does not match primary source schema.", "affected_ids": []}
    expected_hold = ledger(holdref)
    if expected_hold is None or expected_source is None or not set(expected_hold).isdisjoint(expected_source):
        return {"passed": False, "needs_evidence": False, "reason": "Holdout keys overlap primary batch or reference ledger is invalid.", "affected_ids": []}
    sub = evaluate_checks(
        hold, ref=holdref, locale=locale,
        declared_currency=declared_currency, declared_unit=declared_unit, declared_timezone=declared_timezone,
    )
    blocking_fails = [c for c in sub["checks_detail"] if c["name"] != "Holdout verification" and c["blocking"] and not c["passed"] and c["status"] != "NOT_APPLICABLE"]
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
    if ref_invalid or not has_reference:
        invalid_cal = any(
            c["name"] == "Date validity" and c["status"] == "FAIL"
            for c in eval_result["checks_detail"]
        )
        conflicts = eval_result.get("conflicting_duplicates")
        if invalid_cal or conflicts:
            return "REJECTED"
        return "NEEDS EVIDENCE"

    details = eval_result["checks_detail"]
    hold_entry = next((c for c in details if c["name"] == "Holdout verification"), None)
    primary_failed = [
        c for c in details
        if c["name"] != "Holdout verification" and c["status"] == "FAIL" and c["blocking"]
    ]
    primary_needs_ev = [
        c for c in details
        if c["name"] != "Holdout verification" and c["status"] == "NEEDS_EVIDENCE" and c["blocking"]
    ]
    if primary_failed or (hold_entry and hold_entry["status"] == "FAIL"):
        return "REJECTED"
    if primary_needs_ev or (hold_entry and hold_entry["status"] == "NEEDS_EVIDENCE"):
        return "NEEDS EVIDENCE"
    if eval_result.get("holdout_passed") is True and not any(c["status"] in ("FAIL", "NEEDS_EVIDENCE") for c in details if c["name"] != "Holdout verification"):
        return "VERIFIED"
    return "PARTIALLY VERIFIED"


def apply_plan(rows: list[dict[str, str]], plan: list[str], locale: str | None = None) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    ident, amt_col = fields(rows)
    curr_col = _currency_field(rows)
    date_cols = _date_columns(rows) if "Standardize ISO dates" in plan else []
    dayfirst_map = {col: _infer_dayfirst([r[col] for r in rows], locale=locale) for col in date_cols}
    out: list[dict[str, str]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    changes: list[dict[str, Any]] = []
    for index, src in enumerate(rows, 2):
        row = src.copy()
        applied: list[str] = []
        reasons: list[str] = []
        changed_fields: list[str] = []
        rec_id = row[ident].strip() if ident and row.get(ident) else f"row-{index}"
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
        if date_cols:
            for col in date_cols:
                iso = normalize_date_value(row[col], dayfirst_map[col])
                if iso is not None:
                    row[col] = iso
                    applied.append("Standardize ISO dates")
                    reasons.append(f"Standardized {col} to ISO-8601")
                    changed_fields.append(col)
        signature = tuple(row.items())
        if "Remove exact duplicates" in plan and signature in seen:
            changes.append(
                {
                    "row": index,
                    "record_id": rec_id,
                    "action": "Remove exact duplicates",
                    "reason": "Removed identical full-row duplicate record",
                    "before": src,
                    "after": None,
                    "changed_fields": [ident] if ident else list(src.keys())[:1],
                }
            )
            continue
        seen.add(signature)
        if row != src:
            changes.append(
                {
                    "row": index,
                    "record_id": rec_id,
                    "action": ", ".join(dict.fromkeys(applied)),
                    "reason": "; ".join(dict.fromkeys(reasons)),
                    "before": src,
                    "after": row,
                    "changed_fields": list(dict.fromkeys(changed_fields)),
                }
            )
        out.append(row)
    return out, changes


def needs_formatting(rows: list[dict[str, str]], locale: str | None = None) -> tuple[bool, bool]:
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
    if verified_status in ("VERIFIED", "PARTIALLY VERIFIED"):
        assertion = (
            "        repaired, _ = apply_plan(SOURCE, PLAN, locale=LOCALE)\n"
            "        res = evaluate_checks(repaired, ref=REFERENCE, hold=HOLDOUT, holdref=HOLDREF, plan=PLAN, locale=LOCALE)\n"
            "        verdict = determine_verdict(res, has_reference=REFERENCE is not None, ref_invalid=REFERENCE is not None and ledger(REFERENCE) is None)\n"
            f"        self.assertEqual(verdict, {verified_status!r})\n"
        )
    elif verified_status == "REJECTED":
        assertion = (
            "        repaired, _ = apply_plan(SOURCE, PLAN, locale=LOCALE)\n"
            "        res = evaluate_checks(repaired, ref=REFERENCE, hold=HOLDOUT, holdref=HOLDREF, plan=PLAN, locale=LOCALE)\n"
            "        verdict = determine_verdict(res, has_reference=REFERENCE is not None, ref_invalid=REFERENCE is not None and ledger(REFERENCE) is None)\n"
            "        self.assertEqual(verdict, 'REJECTED')\n"
        )
    else:
        assertion = (
            "        repaired, _ = apply_plan(SOURCE, PLAN, locale=LOCALE)\n"
            "        res = evaluate_checks(repaired, ref=REFERENCE, hold=HOLDOUT, holdref=HOLDREF, plan=PLAN, locale=LOCALE)\n"
            "        verdict = determine_verdict(res, has_reference=REFERENCE is not None, ref_invalid=REFERENCE is not None and ledger(REFERENCE) is None)\n"
            "        self.assertEqual(verdict, 'NEEDS EVIDENCE')\n"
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


def investigate(
    rows: list[dict[str, str]],
    ref: list[dict[str, str]] | None = None,
    hold: list[dict[str, str]] | None = None,
    holdref: list[dict[str, str]] | None = None,
    advisor: Callable[[dict[str, Any]], tuple[str, dict[str, Any]]] | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    start = time.perf_counter()
    expected = ledger(ref) if ref else None
    ref_invalid = bool(ref and expected is None)
    initial_eval = evaluate_checks(rows, ref=ref, hold=hold, holdref=holdref, locale=locale)
    warnings = issues(rows, ref, locale=locale)
    trace: list[dict[str, Any]] = []

    def record(tool: str, message: str, ok: bool = True) -> None:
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
            tokens = usage.get("totalTokenCount", 0)
            source_mode = "gemini"
            record("Gemini planner", "Selected " + choice)
        except Exception:
            source_mode = "fallback"
            record("Planner recovery", "Provider unavailable or proposal invalid. Using bounded local plans.", ok=False)

    if ref_invalid:
        record("Inspect reference", "Reference has ambiguous IDs, amounts or schema", ok=False)
    elif expected is not None:
        best_non_rejected: tuple[list[str], list[dict[str, str]], list[dict[str, Any]], dict[str, Any], str] | None = None
        for plan in candidates:
            trial, edits = apply_plan(rows, plan, locale=locale)
            eval_res = evaluate_checks(trial, ref=ref, hold=hold, holdref=holdref, plan=plan, locale=locale)
            verdict = determine_verdict(eval_res, has_reference=True, ref_invalid=False)
            passed_n = sum(eval_res["checks"].values())
            record("Replay candidate", f"{', '.join(plan) or 'Original import'} · {passed_n}/{len(eval_res['checks'])} checks ({verdict})")
            if verdict == "VERIFIED":
                chosen, output, changes, final_eval, outcome = plan, trial, edits, eval_res, verdict
                record("Holdout replay", "Passed separate holdout batch")
                break
            if verdict in ("PARTIALLY VERIFIED", "NEEDS EVIDENCE") and best_non_rejected is None:
                best_non_rejected = (plan, trial, edits, eval_res, verdict)
        else:
            if best_non_rejected is not None:
                chosen, output, changes, final_eval, outcome = best_non_rejected
            else:
                outcome = "REJECTED"
                final_eval = evaluate_checks(rows, ref=ref, hold=hold, holdref=holdref, plan=[], locale=locale)
    else:
        non_empty = [c for c in candidates if c]
        best_plan = max(non_empty, key=len) if non_empty else []
        chosen = best_plan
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
    import random

    def make(seed: int) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        rng = random.Random(seed)
        clean = [dict(order_id=f"TX-{seed+i}", amount=str(rng.randrange(1200, 9600)), currency="INR", channel=rng.choice(["Web", "Retail"])) for i in range(36)]
        source = [r.copy() for r in clean]
        if case in ("duplicate", "mixed"):
            source += [r.copy() for r in source[5:9]]
        if case == "mixed":
            source[0]["order_id"] += " "
        if case == "mismatch":
            source[3]["amount"] = "100"
        return source, clean

    return investigate(*make(4100), *make(8100))

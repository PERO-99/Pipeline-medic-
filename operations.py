import base64
import csv
import datetime
import io
import re
import time
import zipfile
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_BYTES, MAX_ROWS, MAX_COLS = 524288, 2000, 64
ID_COLUMNS = ("order_id", "transaction_id", "invoice_id", "id")
AMOUNT_COLUMNS = ("amount", "amount_paise", "total", "value")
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


def clean_amount_text(value: str) -> str | None:
    raw = value.strip()
    if not raw:
        return None
    if numeric(raw) is not None and raw == value:
        return None
    stripped = re.sub(r"^(?:USD|INR|EUR|GBP|[$₹€£])\s*", "", raw, flags=re.IGNORECASE)
    stripped = re.sub(r"\s*(?:USD|INR|EUR|GBP)$", "", stripped, flags=re.IGNORECASE).strip()
    sign = ""
    if stripped.startswith(("+", "-")):
        sign, stripped = stripped[0], stripped[1:].strip()
    stripped = re.sub(r"^(?:USD|INR|EUR|GBP|[$₹€£])\s*", "", stripped, flags=re.IGNORECASE).strip()
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,8})?", stripped) or re.fullmatch(r"\d{1,16}(?:\.\d{1,8})?", stripped):
        candidate = sign + stripped.replace(",", "")
        if numeric(candidate) is not None and candidate != value:
            return candidate
    return None


def _date_columns(rows: list[dict[str, str]]) -> list[str]:
    if not rows:
        return []
    return [key for key in rows[0] if "date" in key.lower()]


def _infer_dayfirst(values: list[str]) -> bool | None:
    day_votes = 0
    month_votes = 0
    iso_months: set[int] = set()
    slash_pairs: list[tuple[int, int]] = []
    for v in values:
        m_iso = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", v.strip())
        if m_iso:
            iso_months.add(int(m_iso.group(2)))
            continue
        m_slash = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", v.strip())
        if m_slash:
            a, b = int(m_slash.group(1)), int(m_slash.group(2))
            slash_pairs.append((a, b))
            if a > 12 and 1 <= b <= 12:
                day_votes += 1
            elif b > 12 and 1 <= a <= 12:
                month_votes += 1
    if day_votes and not month_votes:
        return True
    if month_votes and not day_votes:
        return False
    if len(iso_months) == 1 and slash_pairs:
        target_month = next(iter(iso_months))
        if all(b == target_month and a != target_month for a, b in slash_pairs):
            return True
        if all(a == target_month and b != target_month for a, b in slash_pairs):
            return False
    return None


def normalize_date_value(value: str, dayfirst: bool | None) -> str | None:
    s = value.strip()
    m_iso = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            iso = datetime.date(y, mo, d).isoformat()
            return iso if iso != value else None
        except ValueError:
            return None
    m_slash = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
    if not m_slash:
        return None
    a, b, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
    if a > 12 and 1 <= b <= 12:
        d, mo = a, b
    elif b > 12 and 1 <= a <= 12:
        mo, d = a, b
    elif a == b:
        d, mo = a, b
    elif dayfirst is True:
        d, mo = a, b
    elif dayfirst is False:
        mo, d = a, b
    else:
        return None
    try:
        iso = datetime.date(y, mo, d).isoformat()
        return iso if iso != value else None
    except ValueError:
        return None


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


def issues(rows: list[dict[str, str]], ref: list[dict[str, str]] | None) -> list[dict[str, str]]:
    if not rows:
        return []
    findings: list[dict[str, str]] = []
    if ref:
        missing = sorted(set(ref[0]) - set(rows[0]))
        extra = sorted(set(rows[0]) - set(ref[0]))
        if missing or extra:
            findings.append({"issue": "Schema difference", "evidence": f"Reference-only columns: {missing}; source-only columns: {extra}"})
    for key in rows[0]:
        values = [r[key].strip() for r in rows if r[key].strip()]
        if "date" in key.lower():
            patterns = {re.sub(r"[0-9]+", "N", x) for x in values}
            if len(patterns) > 1:
                findings.append({"issue": "Mixed date formats", "evidence": f"{key}: {len(patterns)} distinct value shapes"})
        if key.lower() in ("currency", "currency_code"):
            currencies = set(values)
            if len(currencies) > 1:
                findings.append({"issue": "Mixed currencies", "evidence": f"{key}: {len(currencies)} currency labels; review units"})
    return findings


def fields(rows: list[dict[str, str]]) -> tuple[str | None, str | None]:
    if not rows:
        return None, None
    names = {key.lower().strip(): key for key in rows[0]}
    ident = next((names[k] for k in ID_COLUMNS if k in names), None)
    amount = next((names[k] for k in AMOUNT_COLUMNS if k in names), None)
    return ident, amount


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


def apply_plan(rows: list[dict[str, str]], plan: list[str]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    ident, amount = fields(rows)
    date_cols = _date_columns(rows) if "Standardize ISO dates" in plan else []
    dayfirst_map = {col: _infer_dayfirst([r[col] for r in rows]) for col in date_cols}
    out: list[dict[str, str]] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    changes: list[dict[str, Any]] = []
    for index, src in enumerate(rows, 2):
        row = src.copy()
        applied: list[str] = []
        if "Trim identifier" in plan and ident:
            trimmed = row[ident].strip()
            if trimmed != row[ident]:
                row[ident] = trimmed
                applied.append("Trim identifier")
        if "Normalize amounts" in plan and amount:
            cleaned = clean_amount_text(row[amount])
            if cleaned is not None:
                row[amount] = cleaned
                applied.append("Normalize amounts")
        if date_cols:
            for col in date_cols:
                iso = normalize_date_value(row[col], dayfirst_map[col])
                if iso is not None:
                    row[col] = iso
                    applied.append("Standardize ISO dates")
        signature = tuple(row.items())
        if "Remove exact duplicates" in plan and signature in seen:
            changes.append({"row": index, "action": "Remove exact duplicates", "before": src, "after": None})
            continue
        seen.add(signature)
        if row != src:
            changes.append({"row": index, "action": ", ".join(dict.fromkeys(applied)), "before": src, "after": row})
        out.append(row)
    return out, changes


def needs_formatting(rows: list[dict[str, str]]) -> tuple[bool, bool]:
    _, amount = fields(rows)
    amt_needed = bool(amount and any(clean_amount_text(r[amount]) is not None for r in rows))
    date_cols = _date_columns(rows)
    date_needed = False
    for col in date_cols:
        dayfirst = _infer_dayfirst([r[col] for r in rows])
        if any(normalize_date_value(r[col], dayfirst) is not None for r in rows):
            date_needed = True
            break
    return amt_needed, date_needed


def build_regression_test(
    source: list[dict[str, str]],
    ref: list[dict[str, str]] | None,
    plan: list[str],
    verified_status: str | None,
) -> str:
    if ref is not None and verified_status in ("VERIFIED", "PARTIALLY VERIFIED"):
        assertion = (
            "        expected = ledger(REFERENCE)\n"
            "        repaired, _ = apply_plan(SOURCE, PLAN)\n"
            "        self.assertTrue(all(checks(repaired, expected).values()))\n"
        )
    elif ref is not None and ledger(ref) is None:
        assertion = (
            "        self.assertIsNone(ledger(REFERENCE))\n"
            "        repaired, _ = apply_plan(SOURCE, PLAN)\n"
            "        self.assertLessEqual(len(repaired), len(SOURCE))\n"
        )
    elif ref is not None:
        assertion = (
            "        expected = ledger(REFERENCE)\n"
            "        repaired, _ = apply_plan(SOURCE, PLAN)\n"
            "        self.assertFalse(all(checks(repaired, expected).values()))\n"
        )
    else:
        assertion = (
            "        repaired, _ = apply_plan(SOURCE, PLAN)\n"
            "        self.assertIsNone(ledger(REFERENCE) if REFERENCE else None)\n"
            "        self.assertLessEqual(len(repaired), len(SOURCE))\n"
        )
    return (
        "import unittest\n"
        "from operations import apply_plan, checks, ledger\n\n"
        f"SOURCE = {source!r}\n"
        f"REFERENCE = {ref!r}\n"
        f"PLAN = {plan!r}\n\n\n"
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
) -> dict[str, Any]:
    start = time.perf_counter()
    expected = ledger(ref) if ref else None
    initial = checks(rows, expected)
    warnings = issues(rows, ref)
    trace: list[dict[str, Any]] = []

    def record(tool: str, message: str, ok: bool = True) -> None:
        trace.append({"tool": tool, "message": message, "ok": ok, "ms": round(1000 * (time.perf_counter() - start), 2)})

    profile = columns(rows)
    record("Inspect schema", f"{len(rows)} records across {len(profile)} columns")
    dup = len(rows) - len({tuple(r.items()) for r in rows})
    record("Profile dataset", f"{dup} repeated rows; {sum(c['missing'] for c in profile)} empty cells")
    ident, _ = fields(rows)
    trim = bool(ident and any(r[ident] != r[ident].strip() for r in rows))
    amt_fmt, date_fmt = needs_formatting(rows)
    actions: list[str] = []
    if trim:
        actions.append("Trim identifier")
    if amt_fmt:
        actions.append("Normalize amounts")
    if date_fmt:
        actions.append("Standardize ISO dates")
    if dup or trim or amt_fmt or date_fmt:
        actions.append("Remove exact duplicates")
    outcome = "NEEDS EVIDENCE"
    chosen: list[str] = []
    changes: list[dict[str, Any]] = []
    output: list[dict[str, str]] = rows
    verified_hold: bool | None = None
    candidates: list[list[str]] = [actions[:n] for n in range(len(actions) + 1)]
    tokens = 0
    source_mode = "demo"
    if advisor and expected is not None:
        try:
            choice, usage = advisor({"duplicates": dup, "noncanonical_identifiers": trim, "checks": initial})
            suggested = {
                "trim": ["Trim identifier"],
                "dedupe": ["Remove exact duplicates"],
                "combined": ["Trim identifier", "Remove exact duplicates"],
                "inspect": [],
            }[choice]
            if all(op in actions for op in suggested):
                candidates = [suggested] + [p for p in candidates if p != suggested]
            tokens = usage.get("totalTokenCount", 0)
            source_mode = "gemini"
            record("Gemini planner", "Selected " + choice)
        except Exception:
            source_mode = "fallback"
            record("Planner recovery", "Provider unavailable or proposal invalid. Using bounded local plans.", ok=False)
    if ref and expected is None:
        record("Inspect reference", "Reference has ambiguous IDs, amounts or schema", ok=False)
    elif expected is not None:
        for plan in candidates:
            trial, edits = apply_plan(rows, plan)
            result = checks(trial, expected)
            record("Replay candidate", f"{', '.join(plan) or 'Original import'} · {sum(result.values())}/6 checks passed")
            if all(result.values()):
                chosen, output, changes = plan, trial, edits
                outcome = "PARTIALLY VERIFIED"
                remaining_issues = issues(output, ref)
                if hold and holdref:
                    expected_hold = ledger(holdref)
                    validated = (
                        fields(hold) == fields(rows)
                        and set(hold[0]) == set(rows[0])
                        and expected_hold is not None
                        and set(expected_hold).isdisjoint(expected)
                    )
                    verified_hold = bool(validated and all(checks(apply_plan(hold, plan)[0], expected_hold).values()))
                    outcome = "VERIFIED" if verified_hold else "REJECTED"
                    record("Holdout replay", "Passed independent batch" if verified_hold else "Holdout check failed", ok=verified_hold)
                if remaining_issues and outcome == "VERIFIED":
                    outcome = "PARTIALLY VERIFIED"
                    record("Critic review", "Schema, unit or date differences require review", ok=False)
                break
            outcome = "REJECTED"
    else:
        chosen = actions
        output, changes = apply_plan(rows, chosen)
    final = checks(output, expected)
    record("Verification", outcome, ok=outcome != "REJECTED")
    return {
        "source": source_mode,
        "series": compute_series(rows, output, ref),
        "issues": warnings,
        "tokens": tokens,
        "status": outcome,
        "plan": chosen,
        "trace": trace,
        "before": initial,
        "after": final,
        "records": len(rows),
        "output_count": len(output),
        "duplicates": dup,
        "changes": changes[:30],
        "changed": len(changes),
        "output": output,
        "has_reference": expected is not None,
        "holdout": verified_hold,
        "preview": rows[:8],
        "regression_test": build_regression_test(rows, ref, chosen, outcome),
        "elapsed": round((time.perf_counter() - start) * 1000, 2),
    }


def demo(case: str) -> dict[str, Any]:
    import random

    def make(seed: int) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        rng = random.Random(seed)
        clean = [dict(order_id=f"TX-{seed+i}", amount=str(rng.randrange(1200, 9600)), channel=rng.choice(["Web", "Retail"])) for i in range(36)]
        source = [r.copy() for r in clean]
        if case in ("duplicate", "mixed"):
            source += [r.copy() for r in source[5:9]]
        if case == "mixed":
            source[0]["order_id"] += " "
        if case == "mismatch":
            source[3]["amount"] = "100"
        return source, clean

    return investigate(*make(4100), *make(8100))

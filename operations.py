import base64
import csv
import io
import re
import time
import zipfile
from decimal import Decimal, InvalidOperation

MAX_BYTES, MAX_ROWS, MAX_COLS = 524288, 2000, 64
ID_COLUMNS = ("order_id", "transaction_id", "invoice_id", "id")
AMOUNT_COLUMNS = ("amount", "amount_paise", "total", "value")


def ingest(file):
    if not isinstance(file, dict) or not isinstance(file.get("name"), str):
        raise ValueError("Select a CSV or XLSX file.")
    raw = base64.b64decode(file["data"], validate=True)
    if len(raw) > MAX_BYTES:
        raise ValueError("Each file must be under 512 KiB.")
    name_lower = file["name"].lower()
    book = None
    if name_lower.endswith(".csv"):
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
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
        sheet.reset_dimensions()
        reader = sheet.values
    else:
        raise ValueError("Select a CSV or XLSX file.")

    values = []
    try:
        for row in reader:
            if len(values) > MAX_ROWS or len(row) > MAX_COLS:
                raise ValueError("Maximum 2,000 rows and 64 columns.")
            values.append(["" if x is None else str(x) for x in row])
    except csv.Error as error:
        raise ValueError("Malformed CSV quoting.") from error
    finally:
        if book is not None:
            book.close()

    if len(values) < 2:
        raise ValueError("The file needs a header and at least one data row.")
    headers = [k.strip() for k in values[0]]
    if not all(headers) or len(set(headers)) != len(headers) or any(len(k) > 128 for k in headers):
        raise ValueError("Use distinct, nonempty headers under 129 characters.")
    if any(len(row) != len(headers) for row in values[1:]):
        raise ValueError("A row has a different number of cells than the header.")
    return [dict(zip(headers, row)) for row in values[1:]]


def numeric(value):
    stripped = value.strip()
    if not re.fullmatch(r"[+-]?\d{1,16}(?:\.\d{1,8})?", stripped):
        return None
    try:
        return Decimal(stripped)
    except InvalidOperation:
        return None


def columns(rows):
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


def issues(rows, ref):
    findings = []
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


def fields(rows):
    names = {key.lower().strip(): key for key in rows[0]}
    return tuple(next((names[k] for k in choices if k in names), None) for choices in (ID_COLUMNS, AMOUNT_COLUMNS))


def ledger(rows):
    if not rows:
        return None
    ident, amount = fields(rows)
    if not ident or not amount:
        return None
    out = {}
    for row in rows:
        key = row[ident]
        val = numeric(row[amount])
        if not key or key != key.strip() or key in out or val is None:
            return None
        out[key] = val
    return out


def checks(rows, expected):
    actual = ledger(rows)
    ident, amount = fields(rows)
    keys = [r[ident] for r in rows] if ident else []
    vals = [numeric(r[amount]) for r in rows] if amount else []
    return {
        "Identifier completeness": bool(keys) and all(k and k == k.strip() for k in keys),
        "Unique identifiers": bool(keys) and len(keys) == len(set(keys)),
        "Numeric amounts": bool(vals) and None not in vals,
        "Reference coverage": expected is not None and set(keys) == set(expected) and len(keys) == len(expected),
        "Per-order reconciliation": actual is not None and actual == expected,
        "Total reconciliation": expected is not None and bool(vals) and None not in vals and sum(vals) == sum(expected.values()),
    }


def apply_plan(rows, plan):
    ident, _ = fields(rows)
    out, seen, changes = [], set(), []
    for index, src in enumerate(rows, 2):
        row = src.copy()
        if "Trim identifier" in plan and ident:
            row[ident] = row[ident].strip()
        signature = tuple(row.items())
        if "Remove exact duplicates" in plan and signature in seen:
            changes.append({"row": index, "before": src, "after": None})
            continue
        seen.add(signature)
        if row != src:
            changes.append({"row": index, "before": src, "after": row})
        out.append(row)
    return out, changes


def investigate(rows, ref=None, hold=None, holdref=None, advisor=None):
    start = time.perf_counter()
    expected = ledger(ref) if ref else None
    initial = checks(rows, expected)
    warnings = issues(rows, ref)
    trace = []

    def record(tool, message):
        trace.append({"tool": tool, "message": message, "ms": round(1000 * (time.perf_counter() - start), 2)})

    profile = columns(rows)
    record("Inspect schema", f"{len(rows)} records across {len(profile)} columns")
    dup = len(rows) - len({tuple(r.items()) for r in rows})
    record("Profile dataset", f"{dup} repeated rows; {sum(c['missing'] for c in profile)} empty cells")
    ident, _ = fields(rows)
    trim = bool(ident and any(r[ident] != r[ident].strip() for r in rows))
    actions = []
    if trim:
        actions.append("Trim identifier")
    if dup or trim:
        actions.append("Remove exact duplicates")
    outcome, chosen, changes, output = "NEEDS EVIDENCE", [], [], rows
    verified_hold = None
    candidates = [actions[:n] for n in range(len(actions) + 1)]
    tokens = 0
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
            record("Gemini planner", "Selected " + choice)
        except Exception:
            record("Planner recovery", "Provider unavailable or proposal invalid. Using bounded local plans.")
    if ref and expected is None:
        record("Inspect reference", "Reference has ambiguous IDs, amounts or schema")
    elif expected is not None:
        for plan in candidates:
            trial, edits = apply_plan(rows, plan)
            result = checks(trial, expected)
            record("Replay candidate", f"{', '.join(plan) or 'Original import'} · {sum(result.values())}/6 checks passed")
            if all(result.values()):
                chosen, output, changes = plan, trial, edits
                outcome = "PARTIALLY VERIFIED"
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
                    record("Holdout replay", "Passed independent batch" if verified_hold else "Holdout check failed")
                if warnings and outcome == "VERIFIED":
                    outcome = "PARTIALLY VERIFIED"
                    record("Critic review", "Schema, unit or date differences require review")
                break
            outcome = "REJECTED"
    else:
        chosen = actions
        output, changes = apply_plan(rows, chosen)
    final = checks(output, expected)
    record("Verification", outcome)
    series = []
    for batch in (rows, output, ref or []):
        amount = fields(batch)[1] if batch else None
        if not amount or any(numeric(r[amount]) is None for r in batch):
            series.append([])
            continue
        total = Decimal(0)
        points = [0.0]
        stride = max(1, len(batch) // 50)
        for i, r in enumerate(batch, 1):
            total += numeric(r[amount])
            if i % stride == 0 or i == len(batch):
                points.append(float(total))
        series.append(points)
    return dict(
        series=series,
        issues=warnings,
        tokens=tokens,
        status=outcome,
        profile=profile,
        plan=chosen,
        trace=trace,
        before=initial,
        after=final,
        records=len(rows),
        output_count=len(output),
        duplicates=dup,
        changes=changes[:30],
        changed=len(changes),
        output=output,
        has_reference=expected is not None,
        holdout=verified_hold,
        preview=rows[:8],
        elapsed=round((time.perf_counter() - start) * 1000, 2),
    )


def demo(case):
    import random

    def make(seed):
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

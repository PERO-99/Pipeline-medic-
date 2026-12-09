"""Synthetic import incidents and deterministic replay against an independent ledger."""
import csv
import io
import random
from decimal import Decimal

CASES = {
    "channel": ("Missing orders", "Orders without a sales channel disappear during import."),
    "rename": ("Schema drift", "A supplier changed the order identifier in its export."),
    "units": ("Currency mismatch", "The imported report disagrees with the settlement ledger."),
    "ambiguous": ("Undeclared currency unit", "The feed has no authoritative unit declaration."),
}
PATCHES = {
    "default_channel": ("channel.required = true", 'channel.default = "Unknown"'),
    "map_id": ("id.column = order_id", "id.column = invoice_id"),
    "use_paise": ("amount.unit = INR", "amount.unit = paise"),
    "none": ("No rule change", "Request the supplier's currency specification"),
}


def fixture(case, seed):
    rng = random.Random(seed)
    keys = ["invoice_id" if case == "rename" else "order_id", "amount", "channel"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(keys)
    ledger = {}
    rows = []
    for i in range(1, 21 + seed % 9):
        key = f"ORD-{seed}-{i:03}"
        paise = rng.randrange(100, 950000)
        ledger[key] = paise
        amount = paise if case in ("units", "ambiguous") else f"{Decimal(paise)/100:.2f}"
        channel = "" if case == "channel" and i % 4 == 0 else rng.choice(["Store", "Web"])
        rows.append([key, amount, channel])
    rng.shuffle(rows)
    writer.writerows(rows)
    contract = {"identifier": keys[0], "channel_optional": case == "channel",
                "currency_unit": {"units": "paise", "ambiguous": None}.get(case, "INR")}
    return buf.getvalue(), ledger, contract


def replay(raw, patch):
    output = []
    for row in csv.DictReader(io.StringIO(raw)):
        key = row.get("invoice_id" if patch == "map_id" else "order_id")
        channel = row["channel"] or ("Unknown" if patch == "default_channel" else "")
        if key and channel:
            cents = int(Decimal(row["amount"]) * (1 if patch == "use_paise" else 100))
            output.append((key, cents))
    return output


def reconcile(output, ledger):
    seen = dict(output)
    missing = sorted(ledger.keys() - seen.keys())
    unexpected = sorted(seen.keys() - ledger.keys())
    wrong = sum(v != ledger.get(k) for k, v in output)
    checks = {"All expected IDs present": not missing and not unexpected,
              "IDs appear once": len(seen) == len(output),
              "Amounts agree per order": not wrong and len(seen) == len(ledger),
              "Total matches ledger": sum(v for _, v in output) == sum(ledger.values())}
    return {"checks": checks, "passed": all(checks.values()), "rows": len(output),
            "expected": len(ledger), "missing": missing[:4], "mismatches": wrong,
            "total_paise": sum(v for _, v in output)}


def diagnose(case, seed, advisor):
    raw, ledger, contract = fixture(case, seed)
    before = reconcile(replay(raw, "none"), ledger)
    evidence = {"headers": raw.splitlines()[0], "contract": contract,
                "sample": raw.splitlines()[1:6], "before": before}
    patch, usage = advisor(evidence)
    if patch not in PATCHES:
        raise ValueError("Invalid repair operation")
    after = reconcile(replay(raw, patch), ledger)
    held_raw, held_ledger, _ = fixture(case, seed + 104729)
    held = reconcile(replay(held_raw, patch), held_ledger)
    supported = contract["currency_unit"] is not None
    status = "Needs evidence" if not supported or patch == "none" else (
        "Verified repair" if after["passed"] and held["passed"] else "Rejected repair")
    return dict(status=status, patch=patch, diff=PATCHES[patch], before=before, after=after,
                holdout=held, evidence=evidence, usage=usage)


def local_advisor(e):
    rules = e["contract"]
    if not rules["currency_unit"]:
        return "none", {}
    if rules["identifier"] == "invoice_id":
        return "map_id", {}
    if rules["currency_unit"] == "paise":
        return "use_paise", {}
    return "default_channel", {}

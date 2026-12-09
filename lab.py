"""Differential checks for a small, declarative sales transformation language."""
import csv
import io
import random
from copy import deepcopy

FIELDS = ("order_id", "customer", "amount", "channel")
CONTRACTS = {
    "ids": "Every distinct input order ID must survive.",
    "amounts": "Each order must retain its original total amount.",
    "repeat": "Importing the same batch twice must produce the same output.",
}


def validate_rule(rule):
    if not isinstance(rule, list) or len(rule) > 5:
        raise ValueError("Use an array of up to five transformation steps.")
    for step in rule:
        if not isinstance(step, dict) or len(step) != 1:
            raise ValueError("Each step must contain one operation.")
        op, arg = next(iter(step.items()))
        if op == "dedupe" and isinstance(arg, list) and 1 <= len(arg) <= 4 and all(k in FIELDS for k in arg):
            continue
        if op == "require" and arg in FIELDS:
            continue
        if op == "round_amount" and type(arg) is int and 1 <= arg <= 10000:
            continue
        raise ValueError("Use dedupe with known fields, require with one field, or round_amount with an integer from 1 to 10000.")


def transform(rows, rule):
    output = [dict(row) for row in rows]
    for step in rule:
        op, arg = next(iter(step.items()))
        if op == "dedupe":
            seen = set()
            kept = []
            for row in output:
                key = tuple(row[k] for k in arg)
                if key not in seen:
                    seen.add(key)
                    kept.append(row)
            output = kept
        elif op == "require":
            output = [row for row in output if row[arg] != ""]
        elif op == "round_amount":
            for row in output:
                row["amount"] = ((row["amount"] + arg // 2) // arg) * arg
    return output


def totals(rows):
    result = {}
    for row in rows:
        key = row["order_id"]
        result[key] = result.get(key, 0) + row["amount"]
    return result


def obeys(rule, rows, contract):
    out = transform(rows, rule)
    if contract == "repeat":
        return transform(rows + rows, rule) == out
    if contract == "ids":
        return set(totals(out)) == set(totals(rows))
    return totals(out) == totals(rows)


def make_batch(rng):
    rows = []
    for i in range(rng.randint(3, 10)):
        row = {"order_id": f"O{i+1}", "customer": rng.choice(["Ada", "Ravi", "Jo"]),
               "amount": rng.choice([0, 1, 99, 100, 101, 500]), "channel": rng.choice(["", "web", "store"])}
        if rows and rng.random() < .4:
            row.update(rng.choice(rows))
            row["order_id"] = f"O{i+1}"
        rows.append(row)
    return rows


def smaller(rows, fails):
    rows = deepcopy(rows)
    while True:
        old = deepcopy(rows)
        for index in reversed(range(len(rows))):
            trial = rows[:index] + rows[index+1:]
            if trial and fails(trial):
                rows = trial
        for index, row in enumerate(rows):
            for field, simpler in (("amount", 0), ("customer", ""), ("channel", "")):
                if rows[index][field] == simpler:
                    continue
                trial = deepcopy(rows)
                trial[index][field] = simpler
                if fails(trial):
                    rows = trial
        if rows == old:
            return rows


def regression(rows, contract):
    # The test always runs the rule currently saved by the developer.
    return ("import json, unittest\nfrom pathlib import Path\nfrom lab import obeys, validate_rule\n\n"
            "class DiscoveredRegression(unittest.TestCase):\n    def test_discovered_input(self):\n"
            "        rule = json.loads(Path(__file__).with_name('candidate.json').read_text())\n"
            "        validate_rule(rule)\n"
            f"        self.assertTrue(obeys(rule, {rows!r}, {contract!r}), {CONTRACTS[contract]!r})\n\n"
            "if __name__ == '__main__':\n    unittest.main()\n")


def validate_batch(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 12:
        raise ValueError("Invalid proposed batch size.")
    for row in rows:
        if (not isinstance(row, dict) or set(row) != set(FIELDS)
            or type(row["amount"]) is not int or not 0 <= row["amount"] <= 1000000
            or any(not isinstance(row[k], str) or len(row[k]) > 40 for k in ("order_id","customer","channel"))
            or not row["order_id"]):
            raise ValueError("Invalid proposed row.")


def parse_csv(text):
    if not isinstance(text, str) or len(text) > 4096:
        raise ValueError("Provide a CSV sample of up to 4096 characters.")
    reader = csv.DictReader(io.StringIO(text))
    if sorted(reader.fieldnames or []) != sorted(FIELDS):
        raise ValueError("CSV headers must be order_id, customer, amount, channel.")
    rows = list(reader)
    for row in rows:
        try:
            row["amount"] = int(row["amount"])
        except (TypeError, ValueError):
            raise ValueError("CSV amounts must be integer minor units.") from None
    validate_batch(rows)
    return rows


def search(base, candidate, contract, seed, suggested=None, supplied=None):
    validate_rule(base)
    validate_rule(candidate)
    if contract not in CONTRACTS or type(seed) is not int or not 1 <= seed <= 9999:
        raise ValueError("Choose a listed requirement and seed from 1 to 9999.")
    rng = random.Random(seed)
    def fails(rows):
        return obeys(base, rows, contract) and not obeys(candidate, rows, contract)
    first = [(label, batch) for label, batch in (("Your CSV", supplied), ("Gemini", suggested)) if batch is not None]
    skipped = 0
    for attempt in range(1, 129):
        source, rows = first[attempt-1] if attempt <= len(first) else ("Seeded generator", make_batch(rng))
        if not obeys(base, rows, contract):
            skipped += 1
            continue
        if fails(rows):
            small = smaller(rows, fails)
            repeated = contract == "repeat"
            inputs = small + small if repeated else small
            return dict(found=True, source=source, attempts=attempt, skipped=skipped, original=len(rows), rows=small,
                        baseline=transform(inputs, base), candidate=transform(inputs, candidate),
                        single=transform(small,candidate) if repeated else None,
                        test=regression(small,contract))
    return dict(found=False, attempts=128, skipped=skipped)

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from lab import search, obeys, validate_rule, validate_batch

BASE = [{"dedupe":["order_id"]}]
CHANGE = [{"dedupe":["customer","amount"]}]


class CounterexampleTests(unittest.TestCase):
    def test_export_fails_then_passes_after_fix(self):
        result = search(BASE, CHANGE, "ids", 42)
        self.assertTrue(result["found"])
        self.assertEqual(len(result["rows"]), 2)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy(Path(__file__).resolve().parents[1] / "lab.py",root)
            (root/"regression.py").write_text(result["test"])
            for rule, expected in [(CHANGE, 1), (BASE, 0)]:
                (root/"candidate.json").write_text(json.dumps(rule))
                proc = subprocess.run([sys.executable,"regression.py"],cwd=root,capture_output=True,text=True)
                self.assertEqual(proc.returncode,expected,proc.stderr)
                if expected:
                    self.assertIn("AssertionError",proc.stderr)

    def test_composed_unseen_rules(self):
        change = [{"require":"channel"},{"dedupe":["amount"]},{"round_amount":5}]
        for seed in range(1,61):
            for contract in ("ids","amounts","repeat"):
                result = search(BASE, [] if contract == "repeat" else change, contract, seed)
                self.assertTrue(result["found"])
                self.assertTrue(obeys(BASE,result["rows"],contract))
                self.assertFalse(obeys([] if contract == "repeat" else change,result["rows"],contract))

    def test_identical_rules_and_baseline_exclusion(self):
        r = search(BASE, BASE, "ids", 1)
        self.assertFalse(r["found"])
        self.assertEqual(r["attempts"],128)
        r = search([], [], "repeat", 321)
        self.assertEqual(r["skipped"],128)

    def test_invalid_data(self):
        for rule in [[{"exec":"run"}], [{"round_amount":True}], [{"require":{}}]]:
            with self.assertRaises(ValueError):
                validate_rule(rule)
        with self.assertRaises(ValueError):
            validate_batch([{"order_id": "O1"}])

    def test_csv_reproduction(self):
        from lab import parse_csv
        rows = parse_csv("order_id,customer,amount,channel\nA,Ann,375,shop\nB,Ann,375,web")
        result = search(BASE,CHANGE,"ids",1,supplied=rows)
        self.assertEqual(result["source"],"Your CSV")
        self.assertEqual(len(result["rows"]),2)
        with self.assertRaises(ValueError):
            parse_csv("order_id,amount\nA,1")

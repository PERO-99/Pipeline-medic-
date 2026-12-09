import base64
import io
import unittest
from copy import deepcopy

import openpyxl

from operations import (
    apply_plan,
    build_regression_test,
    clean_amount_text,
    demo,
    ingest,
    ingest_text,
    investigate,
    normalize_date_value,
)


def data(text, name="data.csv"):
    raw = text.encode() if isinstance(text, str) else text
    return {"name": name, "data": base64.b64encode(raw).decode()}


class Operations(unittest.TestCase):
    def test_csv_xlsx_same_profile(self):
        workbook = openpyxl.Workbook()
        workbook.active.append(["id", "amount"])
        workbook.active.append(["T1", -22])
        buf = io.BytesIO()
        workbook.save(buf)
        self.assertEqual(ingest(data(buf.getvalue(), "a.xlsx")), ingest(data("id,amount\nT1,-22")))

    def test_malformed_inputs(self):
        for s in ("a,a\n1,2", "a,b\n1,2,3", 'a,b\n"unterminated', "id,amount\n" + "a,0\n" * 2001):
            with self.assertRaises(ValueError):
                ingest(data(s))

    def test_demo_outcomes(self):
        self.assertEqual(demo("mixed")["status"], "VERIFIED")
        self.assertGreater(len(demo("mixed")["trace"]), 5)
        self.assertEqual(demo("mismatch")["status"], "REJECTED")

    def test_partial_recovery_and_isolation(self):
        ref = ingest(data("id,amount\na,1"))
        source = [dict(id="a ", amount="1"), dict(id="a", amount="1")]
        original = deepcopy(source)

        def unavailable(_):
            raise TimeoutError()

        result = investigate(source, ref, advisor=unavailable)
        self.assertEqual(result["status"], "PARTIALLY VERIFIED")
        self.assertEqual(result["source"], "fallback")
        self.assertIn("Planner recovery", [t["tool"] for t in result["trace"]])
        self.assertEqual(source, original)
        self.assertEqual(result["output"], ref)
        self.assertIn("TriageRegressionTest", result["regression_test"])

    def test_conflicting_or_reused_reference(self):
        rows = ingest(data("id,amount\na,1"))
        self.assertEqual(investigate(rows, rows, rows, rows)["status"], "REJECTED")
        self.assertEqual(investigate(rows, rows + rows)["status"], "NEEDS EVIDENCE")

    def test_unsupported_column_and_formats(self):
        rows = ingest(data("code,date,currency\nx,20/12/2000,USD\ny,2020-02-12,INR"))
        result = investigate(rows)
        self.assertEqual(result["status"], "NEEDS EVIDENCE")
        self.assertEqual(len(result["issues"]), 2)

    def test_currency_and_date_normalization_repairs(self):
        self.assertEqual(clean_amount_text("$1,250.50"), "1250.50")
        self.assertEqual(clean_amount_text("INR 2,400"), "2400")
        self.assertIsNone(clean_amount_text("not-a-number"))
        self.assertEqual(normalize_date_value("20/12/2026", None), "2026-12-20")
        self.assertEqual(normalize_date_value("02/12/2026", True), "2026-12-02")

        src = ingest_text('order_id,amount,order_date\nO1 ,"$1,200.00",20/12/2026\nO1,"$1,200.00",20/12/2026\nO2,"2,400",2026-12-21')
        ref = ingest_text("order_id,amount,order_date\nO1,1200.00,2026-12-20\nO2,2400,2026-12-21")
        hold = ingest_text('order_id,amount,order_date\nH1 ,"$500",22/12/2026')
        holdref = ingest_text("order_id,amount,order_date\nH1,500,2026-12-22")
        res = investigate(src, ref, hold, holdref)
        self.assertEqual(res["status"], "VERIFIED")
        self.assertEqual(res["output"], ref)
        self.assertIn("Normalize amounts", res["plan"])
        self.assertIn("Standardize ISO dates", res["plan"])

    def test_partial_regression_asserts_true_when_primary_passes(self):
        src = ingest_text("id,amount\na ,1\na,1")
        ref = ingest_text("id,amount\na,1")
        code = build_regression_test(src, ref, ["Trim identifier", "Remove exact duplicates"], "PARTIALLY VERIFIED")
        self.assertIn("assertTrue", code)
        repaired, _ = apply_plan(src, ["Trim identifier", "Remove exact duplicates"])
        self.assertEqual(repaired, ref)

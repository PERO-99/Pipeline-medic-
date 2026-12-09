import base64
import io
import unittest
from copy import deepcopy

import openpyxl

from operations import (
    apply_plan,
    build_contract,
    build_regression_test,
    clean_amount_text,
    demo,
    determine_verdict,
    evaluate_checks,
    ingest,
    ingest_text,
    investigate,
    normalize_date_value,
    parse_date_or_timestamp,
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
        ref = ingest(data("id,amount,currency\na,1,USD"))
        source = [dict(id="a ", amount="1", currency="USD"), dict(id="a", amount="1", currency="USD")]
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
        self.assertEqual(clean_amount_text("$1,250.50", declared_currency="USD"), "1250.50")
        self.assertEqual(clean_amount_text("INR 2,400", declared_currency="INR"), "2400")
        self.assertIsNone(clean_amount_text("$1,250.50"))
        self.assertIsNone(clean_amount_text("INR 2,400"))
        self.assertIsNone(clean_amount_text("not-a-number"))
        self.assertEqual(normalize_date_value("20/12/2026", None), "2026-12-20")
        self.assertEqual(normalize_date_value("02/12/2026", True), "2026-12-02")

        src = ingest_text('order_id,amount,currency,order_date\nO1 ,"$1,200.00",USD,20/12/2026\nO1,"$1,200.00",USD,20/12/2026\nO2,"2,400",USD,2026-12-21')
        ref = ingest_text("order_id,amount,currency,order_date\nO1,1200.00,USD,2026-12-20\nO2,2400,USD,2026-12-21")
        hold = ingest_text('order_id,amount,currency,order_date\nH1 ,"$500",USD,22/12/2026')
        holdref = ingest_text("order_id,amount,currency,order_date\nH1,500,USD,2026-12-22")
        res = investigate(src, ref, hold, holdref)
        self.assertEqual(res["status"], "VERIFIED")
        self.assertEqual(res["output"], ref)
        self.assertIn("Normalize amounts", res["plan"])
        self.assertIn("Standardize ISO dates", res["plan"])

        ambig_dollar_src = ingest_text('order_id,amount\nO1,"$1,200.00"')
        ambig_dollar_ref = ingest_text("order_id,amount\nO1,1200.00")
        ambig_res = investigate(ambig_dollar_src, ambig_dollar_ref, ingest_text("order_id,amount\nH1,500"), ingest_text("order_id,amount\nH1,500"))
        self.assertEqual(ambig_res["status"], "NEEDS EVIDENCE")

    def test_partial_regression_asserts_expected_status(self):
        src = ingest_text("id,amount\na ,1\na,1")
        ref = ingest_text("id,amount\na,1")
        code = build_regression_test(src, ref, ["Trim identifier", "Remove exact duplicates"], "PARTIALLY VERIFIED")
        self.assertIn("'PARTIALLY VERIFIED'", code)
        repaired, _ = apply_plan(src, ["Trim identifier", "Remove exact duplicates"])
        self.assertEqual(repaired, ref)

    def test_audit_cases_a_b_c_d_never_verify(self):
        hold_ok = [{"transaction_id": "H1", "amount": "50", "currency": "INR"}]
        res_a = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "INR"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD"}],
            hold_ok,
        )
        self.assertEqual(res_a["status"], "REJECTED")

        res_b = investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-03"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-04"}],
            [{"transaction_id": "H1", "amount": "50", "transaction_date": "2026-02-03"}],
            [{"transaction_id": "H1", "amount": "50", "transaction_date": "2026-02-04"}],
        )
        self.assertEqual(res_b["status"], "REJECTED")

        res_c = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": ""}],
            [{"transaction_id": "A1", "amount": "100", "currency": "INR"}],
            [{"transaction_id": "H1", "amount": "50", "currency": ""}],
            hold_ok,
        )
        self.assertEqual(res_c["status"], "NEEDS EVIDENCE")

        res_d = investigate(
            [{"transaction_id": "A1", "amount_paise": "10000"}],
            [{"transaction_id": "A1", "amount": "10000"}],
            [{"transaction_id": "H1", "amount_paise": "5000"}],
            [{"transaction_id": "H1", "amount": "5000"}],
        )
        self.assertEqual(res_d["status"], "NEEDS EVIDENCE")

    def test_dates_timestamps_ambiguity_and_semantic_columns(self):
        self.assertIsNone(normalize_date_value("02/03/2026", None))
        self.assertEqual(normalize_date_value("02/03/2026", True), "2026-03-02")
        self.assertEqual(normalize_date_value("02/03/2026", False), "2026-02-03")
        ts, err = parse_date_or_timestamp("2026-02-03T10:00:00+05:30")
        self.assertIsNone(err)
        self.assertEqual(ts, "2026-02-03T04:30:00Z")

        invalid_cal = investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-30"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-28"}],
        )
        self.assertEqual(invalid_cal["status"], "REJECTED")

        ambig = investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "02/03/2026"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-03-02"}],
            [{"transaction_id": "H1", "amount": "50", "transaction_date": "2026-03-04"}],
            [{"transaction_id": "H1", "amount": "50", "transaction_date": "2026-03-04"}],
        )
        self.assertEqual(ambig["status"], "NEEDS EVIDENCE")

        resolved = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "INR", "transaction_date": "02/03/2026"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "INR", "transaction_date": "2026-03-02"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR", "transaction_date": "04/03/2026"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR", "transaction_date": "2026-03-04"}],
            locale="dayfirst",
        )
        self.assertEqual(resolved["status"], "VERIFIED")

        sem = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "order_date": "2026-02-01"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "settlement_date": "2026-02-05"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD", "order_date": "2026-02-01"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD", "settlement_date": "2026-02-05"}],
        )
        self.assertEqual(sem["status"], "NEEDS EVIDENCE")
        self.assertEqual(sem["contract"]["matched_date_fields"], [])

    def test_contract_suggestions_conflicting_duplicates_and_holdout_traps(self):
        unfamiliar = [{"Order Number": "1", "Amount (Paise)": "100"}]
        c = build_contract(unfamiliar)
        self.assertTrue(c["needs_confirmation"])
        self.assertEqual(c["suggested_mappings"], {"Order Number": "primary_key"})
        self.assertEqual(investigate(unfamiliar)["status"], "NEEDS EVIDENCE")

        conflict = investigate(
            [{"transaction_id": "A1", "amount": "100"}, {"transaction_id": "A1", "amount": "200"}],
            [{"transaction_id": "A1", "amount": "100"}],
        )
        self.assertEqual(conflict["status"], "REJECTED")

        hold_ccy = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "USD"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR"}],
        )
        self.assertEqual(hold_ccy["status"], "REJECTED")
        self.assertEqual(hold_ccy["holdout_provenance"], "separately_supplied_holdout")

        hold_date = investigate(
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-01"}],
            [{"transaction_id": "A1", "amount": "100", "transaction_date": "2026-02-01"}],
            [{"transaction_id": "H1", "amount": "50", "transaction_date": "2026-02-01"}],
            [{"transaction_id": "H1", "amount": "50", "transaction_date": "2026-02-09"}],
        )
        self.assertEqual(hold_date["status"], "REJECTED")

        eval_struct = evaluate_checks([{"transaction_id": "A1", "amount": "100", "currency": "USD"}], [{"transaction_id": "A1", "amount": "100", "currency": "USD"}])
        self.assertEqual(len(eval_struct["checks_detail"]), 14)
        self.assertEqual(determine_verdict(eval_struct, has_reference=True), "PARTIALLY VERIFIED")

    def test_currency_temporal_and_unit_alias_hardening(self):
        for col in ("transaction_currency", "ccy_code", "currency_iso", "payment_currency"):
            res = investigate(
                [{"transaction_id": "A1", "amount": "100", col: "USD"}],
                [{"transaction_id": "A1", "amount": "100", col: "INR"}],
                [{"transaction_id": "H1", "amount": "50", col: "USD"}],
                [{"transaction_id": "H1", "amount": "50", col: "USD"}],
            )
            self.assertEqual(res["status"], "REJECTED")

        non_iso = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency_type": "FIAT"}],
            [{"transaction_id": "A1", "amount": "100", "currency_type": "FIAT"}],
        )
        self.assertEqual(non_iso["status"], "NEEDS EVIDENCE")

        conflict_cols = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "payment_currency": "INR"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "payment_currency": "USD"}],
        )
        self.assertNotEqual(conflict_cols["status"], "VERIFIED")

        absent_ccy = investigate(
            [{"transaction_id": "A1", "amount": "100"}],
            [{"transaction_id": "A1", "amount": "100"}],
            [{"transaction_id": "H1", "amount": "50"}],
            [{"transaction_id": "H1", "amount": "50"}],
        )
        self.assertEqual(absent_ccy["status"], "NEEDS EVIDENCE")

        declared_ok = evaluate_checks(
            [{"transaction_id": "A1", "amount": "100"}],
            [{"transaction_id": "A1", "amount": "100"}],
            [{"transaction_id": "H1", "amount": "50"}],
            [{"transaction_id": "H1", "amount": "50"}],
            declared_currency="USD",
        )
        self.assertEqual(determine_verdict(declared_ok, has_reference=True), "VERIFIED")

        for tcol in ("created_at", "settled_at", "paid_at", "processed_at", "event_time"):
            t_bad = investigate(
                [{"transaction_id": "A1", "amount": "100", "currency": "USD", tcol: "2026-02-03T10:00:00Z"}],
                [{"transaction_id": "A1", "amount": "100", "currency": "USD", tcol: "2026-02-04T10:00:00Z"}],
            )
            self.assertEqual(t_bad["status"], "REJECTED")

        tz_mixed = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "created_at": "2026-02-03T10:00:00"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "created_at": "2026-02-03T10:00:00Z"}],
        )
        self.assertEqual(tz_mixed["status"], "NEEDS EVIDENCE")

        unmapped_at = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "USD", "approved_at": "2026-02-03T10:00:00Z"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "USD"}],
        )
        self.assertEqual(unmapped_at["status"], "NEEDS EVIDENCE")

        paise_unit = investigate(
            [{"transaction_id": "A1", "amount": "10000", "currency": "INR", "amount_unit": "paise"}],
            [{"transaction_id": "A1", "amount": "10000", "currency": "INR"}],
        )
        self.assertEqual(paise_unit["status"], "NEEDS EVIDENCE")

        rupees_ok = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "INR", "amount_unit": "rupees"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "INR", "amount_unit": "rupees"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR", "amount_unit": "rupees"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR", "amount_unit": "rupees"}],
        )
        self.assertEqual(rupees_ok["status"], "VERIFIED")

        kg_unit = investigate(
            [{"transaction_id": "A1", "amount": "100", "currency": "INR", "unit": "kg"}],
            [{"transaction_id": "A1", "amount": "100", "currency": "INR", "unit": "kg"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR", "unit": "kg"}],
            [{"transaction_id": "H1", "amount": "50", "currency": "INR", "unit": "kg"}],
        )
        self.assertEqual(kg_unit["status"], "VERIFIED")

    def test_money_date_unit_and_holdout_edge_branches(self):
        from decimal import Decimal

        from operations import ingest_text as _ingest_text
        from operations import parse_money_cell

        self.assertEqual(parse_money_cell("1,200 USD")[:2], (Decimal("1200"), "USD"))
        self.assertIsNotNone(parse_money_cell("USD 100 INR")[3])
        self.assertIsNotNone(parse_money_cell("₹ 100 USD")[3])
        self.assertIsNotNone(parse_money_cell("USD")[3])
        self.assertIsNotNone(parse_money_cell("1.234,56")[3])
        self.assertIsNotNone(parse_money_cell("9" * 30)[3])
        self.assertIsNotNone(parse_money_cell("USD 100", declared_currency="INR")[3])
        self.assertIsNone(clean_amount_text("100"))
        self.assertIsNone(clean_amount_text("₹100"))
        self.assertEqual(normalize_date_value("12/25/2026", None), "2026-12-25")
        self.assertIsNotNone(parse_date_or_timestamp("31/02/2026")[1])
        self.assertIsNotNone(parse_date_or_timestamp("2026-99-99T10:00:00Z")[1])
        self.assertIsNotNone(parse_date_or_timestamp("Feb 3, 2026")[1])
        self.assertIsNotNone(parse_date_or_timestamp("")[1])

        bad_units = [
            evaluate_checks([{"order_id": "1", "amount": "10", "currency": "INR"}], declared_unit="gold"),
            evaluate_checks([{"order_id": "1", "amount": "10", "currency": "INR", "amount_unit": ""}]),
            evaluate_checks([{"order_id": "1", "amount": "10", "currency": "INR", "amount_unit": "tokens"}]),
            evaluate_checks([
                {"order_id": "1", "amount": "10", "currency": "INR", "amount_unit": "paise"},
                {"order_id": "2", "amount": "10", "currency": "INR", "amount_unit": "rupees"},
            ]),
            evaluate_checks([{"order_id": "1", "amount": "10", "currency": "INR", "unit": "custom_crate"}]),
        ]
        for ev in bad_units:
            self.assertEqual(determine_verdict(ev, has_reference=False), "NEEDS EVIDENCE")

        inv_ref = investigate(
            [{"order_id": "1", "amount": "10", "currency": "INR"}],
            [{"order_id": "", "amount": "10", "currency": "INR"}],
        )
        self.assertEqual(inv_ref["status"], "NEEDS EVIDENCE")
        empty_hold = investigate(
            [{"order_id": "1", "amount": "10", "currency": "INR"}],
            [{"order_id": "1", "amount": "10", "currency": "INR"}],
            [],
            [],
        )
        self.assertEqual(empty_hold["status"], "NEEDS EVIDENCE")
        adv = investigate(
            _ingest_text("order_id,amount,currency\nA1 ,100,USD\nA1 ,100,USD"),
            _ingest_text("order_id,amount,currency\nA1,100,USD"),
            _ingest_text("order_id,amount,currency\nH1,50,USD"),
            _ingest_text("order_id,amount,currency\nH1,50,USD"),
            advisor=lambda _: ("combined", {"totalTokenCount": 12}),
        )
        self.assertEqual(adv["status"], "VERIFIED")
        self.assertEqual(adv["source"], "gemini")

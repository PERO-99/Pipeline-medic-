import json
import unittest
from unittest.mock import patch, MagicMock
from engine import CASES, diagnose, fixture, local_advisor, reconcile, replay
from provider import gemini


class Verification(unittest.TestCase):
    def test_every_incident_on_100_seeds(self):
        for seed in range(1, 101):
            for case in CASES:
                with self.subTest(seed=seed, case=case):
                    result = diagnose(case, seed, local_advisor)
                    self.assertFalse(result["before"]["passed"])
                    if case == "ambiguous":
                        self.assertEqual(result["status"], "Needs evidence")
                    else:
                        self.assertTrue(result["holdout"]["passed"])
                        self.assertEqual(result["status"], "Verified repair")

    def test_wrong_fix_equal_total_missing_ids(self):
        self.assertFalse(reconcile([("a", 100)], {"a": 40, "b": 60})["passed"])

    def test_swapped_values_and_duplicate_id(self):
        for rows in [[("a", 60), ("b", 40)], [("a", 40), ("a", 60)]]:
            self.assertFalse(reconcile(rows, {"a": 40, "b": 60})["passed"])

    def test_unjustified_unit_conversion(self):
        result = diagnose("ambiguous", 3, lambda _: ("use_paise", {}))
        self.assertEqual(result["status"], "Needs evidence")

    def test_wrong_operation_rejected(self):
        self.assertEqual(diagnose("channel", 2, lambda _: ("map_id", {}))["status"], "Rejected repair")
        with self.assertRaises(ValueError):
            diagnose("units", 1, lambda _: ("shell", {}))

    def test_clean_batch_preserved_by_default(self):
        raw, ledger, _ = fixture("channel", 87)
        clean = raw.replace(',\r\n', ',Web\r\n')
        self.assertEqual(replay(clean, "none"), replay(clean, "default_channel"))

    @patch.dict("os.environ", {"GEMINI_API_KEY": "test-only"})
    @patch("urllib.request.urlopen")
    def test_provider_contract(self, open_url):
        reply = MagicMock()
        reply.read.return_value = json.dumps({"candidates":[{"content":{"parts":[{"text":"map_id"}]}}],
                                              "usageMetadata":{"totalTokenCount":17}}).encode()
        open_url.return_value.__enter__.return_value = reply
        self.assertEqual(gemini({"headers":"invoice_id"}), ("map_id", {"totalTokenCount":17}))
        self.assertEqual(open_url.call_args.kwargs["timeout"], 12)

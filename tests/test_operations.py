import base64
import io
import unittest
from copy import deepcopy
import openpyxl
from operations import ingest, investigate, demo


def data(text, name="data.csv"):
    raw=text.encode() if isinstance(text,str) else text
    return {"name":name,"data":base64.b64encode(raw).decode()}


class Operations(unittest.TestCase):
    def test_csv_xlsx_same_profile(self):
        workbook=openpyxl.Workbook()
        workbook.active.append(["id","amount"])
        workbook.active.append(["T1",-22])
        buf=io.BytesIO()
        workbook.save(buf)
        self.assertEqual(ingest(data(buf.getvalue(),"a.xlsx")),ingest(data("id,amount\nT1,-22")))

    def test_malformed_inputs(self):
        for s in ("a,a\n1,2","a,b\n1,2,3",'a,b\n"unterminated', "id,amount\n"+"a,0\n"*2001):
            with self.assertRaises(ValueError):
                ingest(data(s))

    def test_demo_outcomes(self):
        self.assertEqual(demo("mixed")["status"],"VERIFIED")
        self.assertGreater(len(demo("mixed")["trace"]),5)
        self.assertEqual(demo("mismatch")["status"],"REJECTED")

    def test_partial_recovery_and_isolation(self):
        ref=ingest(data("id,amount\na,1"))
        source=[dict(id="a ",amount="1"),dict(id="a",amount="1")]
        original=deepcopy(source)
        def unavailable(_):
            raise TimeoutError()
        result=investigate(source,ref,advisor=unavailable)
        self.assertEqual(result["status"],"PARTIALLY VERIFIED")
        self.assertIn("Planner recovery",[t["tool"] for t in result["trace"]])
        self.assertEqual(source,original)
        self.assertEqual(result["output"],ref)

    def test_conflicting_or_reused_reference(self):
        rows=ingest(data("id,amount\na,1"))
        self.assertEqual(investigate(rows,rows,rows,rows)["status"],"REJECTED")
        self.assertEqual(investigate(rows,rows+rows)["status"],"NEEDS EVIDENCE")

    def test_unsupported_column_and_formats(self):
        rows=ingest(data("code,date,currency\nx,20/12/2000,USD\ny,2020-02-12,INR"))
        result=investigate(rows)
        self.assertEqual(result["status"],"NEEDS EVIDENCE")
        self.assertEqual(len(result["issues"]),2)

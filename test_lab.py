import json
import unittest

from lab.__main__ import ROOT, page
from lab.runner import CASES, execute


class SecurityLabTests(unittest.TestCase):
    expected = {
        "valid": ["admitted", "pending", "settled"],
        "app": ["absent", "rejected", "rejected"],
        "forged": ["rejected", "rejected", "rejected"],
        "tamper": ["admitted", "pending", "rejected"],
        "duplicate": ["admitted", "pending", "settled", "duplicate"],
        "expired": ["admitted", "pending", "rejected"],
        "conflict": ["admitted", "pending", "conflict", "conflict"],
    }

    def check_trace(self, case, trace):
        self.assertEqual(trace["case"], case)
        steps = trace["steps"]
        self.assertEqual([s["result"] for s in steps], self.expected[case])
        debit = case in ("valid", "duplicate")
        self.assertEqual(trace["count"], int(debit))
        self.assertEqual(trace["posted"], 1250000 if debit else 0)
        self.assertIs(trace["reconciled"], True if debit else None)
        self.assertEqual(trace["held"], case == "conflict")
        for step in steps:
            if step["result"] != "absent":
                self.assertEqual(len(bytes.fromhex(step["signature"])), 64)
                failed = ((case == "forged" and step["role"] == "Admission") or
                          (case == "tamper" and step["role"] == "Checker"))
                self.assertEqual(step["verification"], "failed" if failed else "verified")
        if case == "duplicate":
            self.assertEqual(steps[-2]["event"], steps[-1]["event"])
        if case == "expired":
            self.assertLess(steps[-1]["expires"], steps[1]["issued"])

    def test_live(self):
        self.assertEqual(set(CASES), set(self.expected))
        for case in CASES:
            with self.subTest(case=case):
                self.check_trace(case, execute(case))
        with self.assertRaises(ValueError):
            execute("custom")

    def test_offline_bundle(self):
        html = (ROOT.parent / "security-lab.html").read_text()
        self.assertIn("connect-src 'none'", html)
        bundle = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
        self.assertEqual(bundle["cases"], CASES)
        for case in CASES:
            self.check_trace(case, bundle["traces"][case])
        self.assertEqual(bundle["reports"], [json.loads(p.read_text()) for p in
                                             sorted((ROOT.parent / "measurements").glob("*.json"))])
        self.assertIn('"traces": null', page())

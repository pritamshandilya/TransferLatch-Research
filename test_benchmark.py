import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from benchmark import EXPECTED, percentiles, reconcile, run, workload
from transferlatch.admission import Policy, authorise
from transferlatch.approvals import Approver, Verifier
from transferlatch.events import issue
from transferlatch.ledger import Ledger
from transferlatch.live import LiveProcessor
from transferlatch.payment import Payment, Rejected


class BenchmarkTests(unittest.TestCase):
    def test_workload(self):
        cases = list(workload(100, 42))
        self.assertEqual(list(workload(100, 42)), cases)
        self.assertNotEqual(list(workload(100, 43)), cases)
        self.assertEqual({case for case, _ in cases}, set(EXPECTED))
        self.assertEqual(len({p.transaction_id for _, p in cases}), 100)
        self.assertEqual(percentiles(range(100, 0, -1)), {"p50": 50, "p95": 95, "p99": 99})

    def test_memory_report(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(StringIO()):
            result = run(100, 7, "memory", Path(folder))
            self.assertEqual(result["mismatches"], 0)
            self.assertEqual(result["unauthorised_settlements"], 0)
            self.assertEqual(result["duplicate_settlements"], 0)
            self.assertEqual(result["recovered"], 1)
            path = Path(folder) / "memory-100-7"
            self.assertEqual(json.loads(path.with_suffix(".json").read_text()), result)
            rows = [json.loads(line) for line in path.with_suffix(".jsonl").read_text().splitlines()]
            self.assertEqual(len(rows), 100)
            self.assertTrue(all(r["passed"] for r in rows))
            self.assertIn(result["workload_sha256"], path.with_suffix(".md").read_text())


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        a, b, k = (Ed25519PrivateKey.generate() for _ in range(3))
        self.v = Verifier(maker=Approver("A", a.public_key()), checker=Approver("B", b.public_key()))
        self.policy = Policy(k.public_key(), frozenset({("buyer", "shop")}))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        live = LiveProcessor(self.db, self.v, self.policy, allow_no_validators=True)
        self.p = Payment("buyer", "shop", 10, "USD")
        self.tx = self.p.transaction_id
        with patch("time.time", return_value=1000):
            live.admit(authorise(self.p, live.challenge(self.p), k))
            live.accept(issue(self.p, "maker", "A", a).encode())
            self.assertEqual(live.accept(issue(self.p, "checker", "B", b).encode()), "settled")
        self.ledger = live.ledger

    def test_expired_today_valid_at_settlement(self):
        self.assertEqual(self.ledger.verify_evidence(self.tx), self.p)
        with self.assertRaises(Rejected):
            Ledger(self.db, self.v).verify_evidence(self.tx)
        wrong = Policy(Ed25519PrivateKey.generate().public_key(), self.policy.routes)
        with self.assertRaises(Rejected):
            Ledger(self.db, self.v, wrong).verify_evidence(self.tx)

    def test_tamper(self):
        for sql in (
            "DELETE FROM challenges", "DELETE FROM instructions",
            "UPDATE challenges SET signature=zeroblob(64)",
            "UPDATE challenges SET details='{}'", "UPDATE challenges SET created=1100",
            "UPDATE instructions SET expires=1400", "UPDATE instructions SET payer='other'",
            "UPDATE instructions SET conflict=x'00'", "UPDATE instructions SET opened=1001",
            "DELETE FROM approval_evidence WHERE role='maker'",
        ):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                with self.assertRaises(Rejected):
                    self.ledger.verify_evidence(self.tx)
                self.db.rollback()

    def test_unexpected_debit_detected_even_if_responses_match(self):
        row = dict(payment=asdict(self.p), expected=["pending"], actual=["pending"])
        audit = reconcile(self.db, [row], self.v, self.policy)
        self.assertTrue(row["verified"])
        self.assertFalse(row["passed"])
        self.assertEqual(audit["unauthorised_settlements"], 1)
        self.assertEqual(reconcile(self.db, [], self.v, self.policy)["unexpected_ids"],
                         {self.tx: 1})

    def test_duplicate_counter_on_synthetic_ledger_without_unique_constraint(self):
        self.db.execute("ALTER TABLE settlements RENAME TO original")
        self.db.execute("CREATE TABLE settlements AS SELECT * FROM original")
        self.db.execute("INSERT INTO settlements SELECT * FROM original")
        row = dict(payment=asdict(self.p), expected=["settled"], actual=["settled"])
        audit = reconcile(self.db, [row], self.v, self.policy)
        self.assertEqual(audit["duplicate_settlements"], 1)
        self.assertFalse(row["passed"])

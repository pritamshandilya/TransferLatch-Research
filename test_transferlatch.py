from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from transferlatch.approvals import Approver, Verifier, sign
from transferlatch.ledger import DuplicatePayment, Ledger
from transferlatch.payment import Payment, Rejected


class SettlementTests(unittest.TestCase):
    def setUp(self):
        clock = patch("transferlatch.approvals.time.time", return_value=1000)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.a = Ed25519PrivateKey.generate()
        self.b = Ed25519PrivateKey.generate()
        self.maker = Approver("A", self.a.public_key())
        self.checker = Approver("B", self.b.public_key())
        self.verifier = Verifier(maker=self.maker, checker=self.checker)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.ledger = Ledger(self.db, self.verifier)
        self.payment = Payment("buyer", "shop", 1250, "USD")
        self.first = sign(self.payment, "maker", "A", self.a)
        self.second = sign(self.payment, "checker", "B", self.b)
        self.both = [self.first, self.second]

    def rejected(self, payment, approvals):
        with self.assertRaises(Rejected):
            self.ledger.settle(payment, approvals)
        self.assertEqual(self.db.execute("SELECT * FROM settlements").fetchall(), [])

    def test_valid_payment(self):
        self.clock.return_value = 1299
        self.ledger.settle(self.payment, self.both)
        self.assertEqual(self.db.execute("SELECT * FROM settlements").fetchall(),
                         [(self.payment.transaction_id, "buyer", "shop", 1250, "USD", 1299)])

    def test_missing_or_repeated(self):
        for approvals in ([], [self.first], [self.second], [self.first] * 2,
                          self.both + [self.second]):
            self.rejected(self.payment, approvals)

    def test_changed_details(self):
        for field, value in dict(amount_minor=1251, beneficiary="other", payer="someone",
                                 currency="EUR", transaction_id=str(uuid4())).items():
            with self.subTest(field=field):
                self.rejected(replace(self.payment, **{field: value}), self.both)

    def test_invalid_details(self):
        for changes in (dict(amount_minor=0), dict(amount_minor=-1), dict(amount_minor=True),
                        dict(amount_minor=1.5), dict(beneficiary=""), dict(payer="shop"),
                        dict(transaction_id="bad"), dict(currency="XYZ")):
            with self.assertRaises(Rejected):
                replace(self.payment, **changes).validate()

    def test_untrusted_checker(self):
        for name, key in (("B", self.a), ("C", self.b), ("B", Ed25519PrivateKey.generate())):
            self.rejected(self.payment, [self.first, sign(self.payment, "checker", name, key)])

    def test_distinct_people_and_keys(self):
        for checker in (Approver("A", self.checker.key), Approver("B", self.maker.key)):
            with self.assertRaises(ValueError):
                Verifier(maker=self.maker, checker=checker)

    def test_expired_maker_with_fresh_checker(self):
        self.clock.return_value = 1300
        fresh = sign(self.payment, "checker", "B", self.b)
        self.rejected(self.payment, [self.first, fresh])

    def test_future_approvals(self):
        self.clock.return_value = 999
        self.rejected(self.payment, self.both)

    def test_timestamp_is_signed(self):
        self.rejected(self.payment, [replace(self.first, issued_at=999), self.second])

    def test_duplicate_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                Ledger(db, self.verifier).settle(self.payment, self.both)
            with closing(sqlite3.connect(path)) as db:
                with self.assertRaises(DuplicatePayment):
                    Ledger(db, self.verifier).settle(self.payment, self.both)
                self.assertEqual(db.execute("SELECT count(*) FROM settlements").fetchone()[0], 1)

    def test_historical_verification_after_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                Ledger(db, self.verifier).settle(self.payment, self.both)
            self.clock.return_value = 5000
            with closing(sqlite3.connect(path)) as db:
                ledger = Ledger(db, self.verifier)
                self.assertEqual(ledger.verify_evidence(self.payment.transaction_id),
                                 self.payment)
                other = Approver("A", Ed25519PrivateKey.generate().public_key())
                wrong = Verifier(maker=other, checker=self.checker)
                with self.assertRaises(Rejected):
                    Ledger(db, wrong).verify_evidence(self.payment.transaction_id)

    def test_evidence_tampering(self):
        self.ledger.settle(self.payment, self.both)
        for sql in (
            "UPDATE settlements SET amount_minor = 999",
            "UPDATE settlements SET settled_at = 1300",
            "UPDATE approval_evidence SET issued_at = 999",
            "UPDATE approval_evidence SET signature = zeroblob(64)",
            "UPDATE approval_evidence SET name = 'C'",
            "DELETE FROM approval_evidence WHERE role = 'maker'",
            "DELETE FROM approval_evidence",
        ):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                with self.assertRaises(Rejected):
                    self.ledger.verify_evidence(self.payment.transaction_id)
                self.db.rollback()

    def assert_empty(self, db):
        for table in ("settlements", "approval_evidence"):
            self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_failed_evidence_write_rolls_back_payment(self):
        self.db.execute("""
            CREATE TRIGGER fail_checker BEFORE INSERT ON approval_evidence
            WHEN NEW.role = 'checker' BEGIN SELECT RAISE(ABORT, 'write failed'); END
        """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "write failed"):
            self.ledger.settle(self.payment, self.both)
        self.assert_empty(self.db)

    def test_expiry_during_writes(self):
        self.clock.side_effect = [1299, 1300]
        with self.assertRaisesRegex(Rejected, "Expired"):
            self.ledger.settle(self.payment, self.both)
        self.assert_empty(self.db)

    def test_expiry_while_waiting_for_writer(self):
        attempted = Event()

        def submit():
            with closing(sqlite3.connect(path)) as db:
                ledger = Ledger(db, self.verifier)
                db.set_trace_callback(lambda sql: attempted.set() if sql.startswith("BEGIN") else None)
                ledger.settle(self.payment, self.both)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite3"
            with closing(sqlite3.connect(path)) as blocker, ThreadPoolExecutor(1) as pool:
                Ledger(blocker, self.verifier)
                blocker.execute("BEGIN IMMEDIATE")
                self.clock.return_value = 1299
                try:
                    request = pool.submit(submit)
                    self.assertTrue(attempted.wait(3))
                    self.clock.return_value = 1300
                finally:
                    blocker.rollback()
                with self.assertRaisesRegex(Rejected, "Expired"):
                    request.result(timeout=6)
                self.assert_empty(blocker)

    def test_simultaneous_duplicates(self):
        def submit():
            with closing(sqlite3.connect(path)) as db:
                ledger = Ledger(db, self.verifier)
                start.wait(timeout=5)
                try:
                    ledger.settle(self.payment, self.both)
                except DuplicatePayment:
                    return "duplicate"
                return "settled"

        for mode in ("delete", "wal"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "ledger.sqlite3"
                start = Barrier(4)
                with closing(sqlite3.connect(path)) as db:
                    actual = db.execute(f"PRAGMA journal_mode={mode}").fetchone()[0]
                    self.assertEqual(actual, mode)
                    ledger = Ledger(db, self.verifier)
                    with ThreadPoolExecutor(4) as pool:
                        requests = [pool.submit(submit) for _ in range(4)]
                        results = [request.result(timeout=10) for request in requests]
                    self.assertCountEqual(results, ["settled"] + ["duplicate"] * 3)
                    self.assertEqual(db.execute("SELECT count(*) FROM settlements").fetchone()[0], 1)
                    self.assertEqual(ledger.verify_evidence(self.payment.transaction_id),
                                     self.payment)

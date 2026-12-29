import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from transferlatch.admission import Policy, authorise
from transferlatch.approvals import Approver, Verifier
from transferlatch.events import issue, replay, replay_archive
from transferlatch.live import LiveProcessor
from transferlatch.payment import Payment, Rejected
from transferlatch.transport import KafkaTransport, MemoryTransport


class EventTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        self.verifier = Verifier(maker=Approver("A", self.a.public_key()),
                                 checker=Approver("B", self.b.public_key()))
        self.payment = Payment("demo", "shop", 100, "USD")
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.sqlite3"
        self.authority = Ed25519PrivateKey.generate()
        self.policy = Policy(self.authority.public_key(), frozenset({("demo", "shop")}))
        self.restart()
        self.register(self.payment, ttl=600)
        self.m = issue(self.payment, "maker", "A", self.a)
        self.c = issue(self.payment, "checker", "B", self.b)

    def register(self, payment, ttl=300):
        self.live.admit(authorise(payment, self.live.challenge(payment), self.authority, ttl))

    def restart(self):
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.live = LiveProcessor(self.db, self.verifier, self.policy, allow_no_validators=True)

    def counts(self):
        return tuple(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("live_events", "settlements"))

    def test_memory_order_duplicates_and_missing(self):
        bus = MemoryTransport()
        for event in (self.c, self.c, self.m, self.m):
            bus.publish(event)
        self.assertEqual(bus.consume_one(self.live), "pending")
        self.assertEqual(bus.consume_one(self.live), "pending")
        self.assertEqual(self.counts(), (1, 0))
        self.db.close()
        self.restart()
        self.assertEqual(bus.consume_one(self.live), "settled")
        self.assertEqual(bus.consume_one(self.live), "duplicate")
        self.assertEqual(self.counts(), (2, 1))
        self.assertEqual(self.live.ledger.verify_evidence(self.payment.transaction_id), self.payment)

    def test_crash_between_inbox_and_settlement(self):
        self.live.accept(self.m.encode())
        with patch.object(self.live.ledger, "settle", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.live.accept(self.c.encode())
        self.db.close()
        self.restart()
        self.assertEqual(list(replay_archive(self.path, self.verifier)), [self.m, self.c])
        self.assertEqual(self.counts(), (2, 0))
        self.assertEqual(self.live.recover(), {self.payment.transaction_id: "settled"})
        self.assertEqual(self.live.recover(), {})
        self.assertEqual(self.counts(), (2, 1))

    def test_archive_never_enqueues_or_settles(self):
        for event in (self.m, self.c, self.m):
            self.assertEqual(replay(event.encode(), self.verifier), event)
        self.assertEqual(self.live.recover(), {})
        self.assertEqual(self.counts(), (0, 0))

    def test_delay(self):
        self.live.accept(self.m.encode())
        with patch("time.time", return_value=self.m.approval.issued_at + 300):
            self.assertEqual(self.live.accept(self.m.encode()), "rejected")
            fresh = issue(self.payment, "checker", "B", self.b)
            self.assertEqual(self.live.accept(fresh.encode()), "rejected")
            self.assertEqual(replay(self.m.encode(), self.verifier), self.m)
            self.assertEqual(self.live.recover()[self.payment.transaction_id], "rejected")
        self.assertEqual(self.counts(), (2, 0))

    def test_invalid_wire(self):
        raw = self.m.encode()
        for bad in (None, b"!", raw.replace(b"/v1", b"/v2"), raw.replace(b"shop", b"other"),
                    replace(self.m, event_id=str(uuid4())).encode(),
                    replace(self.m, signature=bytes(64)).encode(),
                    issue(self.payment, "maker", "A", self.b).encode()):
            with self.assertRaises(Rejected):
                replay(bad, self.verifier)
            self.assertEqual(self.live.accept(bad), "rejected")
        self.assertEqual(self.counts(), (0, 0))

    def test_conflicting_signed_details(self):
        self.live.accept(self.m.encode())
        other = replace(self.payment, amount_minor=200)
        for role, name, key in (("maker", "A", self.a), ("checker", "B", self.b)):
            self.assertEqual(self.live.accept(issue(other, role, name, key).encode()), "conflict")
        self.assertEqual(self.counts()[1], 0)

    @unittest.skipUnless(os.getenv("RUN_KAFKA") == "1", "requires local Kafka")
    def test_real_kafka(self):
        topic = "tl-" + uuid4().hex
        with closing(KafkaTransport(topic, topic)) as bus:
            for event in (self.c, self.m, self.c):
                bus.publish(event)
            self.assertEqual(bus.consume_one(self.live, 15000), "pending")
            with patch.object(self.live, "accept", side_effect=sqlite3.OperationalError):
                with self.assertRaises(sqlite3.OperationalError):
                    bus.consume_one(self.live, 15000)
        self.db.close()
        self.restart()
        with closing(KafkaTransport(topic, topic)) as bus:
            self.assertEqual(bus.consume_one(self.live, 15000), "settled")
            self.assertEqual(bus.consume_one(self.live, 15000), "duplicate")
        self.assertEqual(self.counts(), (2, 1))

    def test_hold_survives_restart_and_requires_new_id(self):
        self.assertEqual(self.live.accept(self.m.encode()), "pending")
        changed = replace(self.payment, amount_minor=500)
        conflict = issue(changed, "maker", "A", self.a)
        self.assertEqual(self.live.accept(conflict.encode()), "conflict")
        self.db.close()
        self.restart()
        for event in (self.m, self.c):
            self.assertEqual(self.live.accept(event.encode()), "conflict")
        with self.assertRaises(Rejected):
            self.register(self.payment)
        with self.assertRaises(Rejected):
            self.live.ledger.settle(self.payment, [self.m.approval, self.c.approval])
        self.assertEqual(self.counts(), (1, 0))
        new = replace(self.payment, transaction_id=str(uuid4()))
        self.register(new)
        self.live.accept(issue(new, "maker", "A", self.a).encode())
        self.assertEqual(self.live.accept(issue(new, "checker", "B", self.b).encode()), "settled")

    def test_conflict_after_inbox_commit_blocks_recovery(self):
        self.live.accept(self.m.encode())
        with patch.object(self.live.ledger, "settle", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.live.accept(self.c.encode())
        second = issue(self.payment, "checker", "B", self.b)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(LiveProcessor(db, self.verifier, self.policy, allow_no_validators=True).accept(second.encode()), "conflict")
        self.db.close()
        self.restart()
        self.assertEqual(self.live.recover(), {})
        self.assertEqual(self.live.accept(self.c.encode()), "conflict")
        self.assertEqual(self.counts(), (2, 0))

    def test_forged_conflict_does_not_hold(self):
        self.live.accept(self.m.encode())
        changed = replace(self.payment, beneficiary="elsewhere")
        bad = issue(changed, "maker", "A", self.b)
        for raw in (bad.encode(), replace(self.m, payment=changed).encode(), b"{"):
            self.assertEqual(self.live.accept(raw), "rejected")
        self.assertEqual(self.live.accept(self.c.encode()), "settled")
        late = issue(changed, "maker", "A", self.a)
        self.assertEqual(self.live.accept(late.encode()), "duplicate")
        self.assertEqual(self.counts(), (2, 1))

    def test_unadmitted_archive_and_pre_admission_approvals(self):
        payment = replace(self.payment, transaction_id=str(uuid4()))
        archived = [issue(payment, "maker", "A", self.a), issue(payment, "checker", "B", self.b)]
        for event in archived:
            self.assertEqual(self.live.accept(event.encode()), "rejected")
        with patch("time.time", return_value=archived[1].approval.issued_at + 1):
            self.register(payment)
            for event in archived:
                self.assertEqual(self.live.accept(event.encode()), "rejected")
        self.assertEqual(self.counts(), (0, 0))

    def test_expired_instruction_blocks_recovery_with_fresh_signatures(self):
        payment = replace(self.payment, transaction_id=str(uuid4()))
        with patch("time.time", return_value=1000):
            self.register(payment, ttl=5)
            self.live.accept(issue(payment, "maker", "A", self.a).encode())
            checker = issue(payment, "checker", "B", self.b)
            with patch.object(self.live.ledger, "settle", side_effect=sqlite3.OperationalError):
                with self.assertRaises(sqlite3.OperationalError):
                    self.live.accept(checker.encode())
        self.db.close()
        self.restart()
        with patch("time.time", return_value=1005):
            self.assertEqual(self.live.recover(), {payment.transaction_id: "rejected"})
            self.assertEqual(self.live.accept(checker.encode()), "rejected")
        self.assertEqual(self.counts(), (2, 0))

    @unittest.skipUnless(os.getenv("RUN_KAFKA") == "1", "requires local Kafka")
    def test_real_kafka_archive_and_conflict(self):
        topic = "tl-" + uuid4().hex
        other = replace(self.payment, transaction_id=str(uuid4()))
        changed = replace(self.payment, amount_minor=200)
        with closing(KafkaTransport(topic, topic)) as bus:
            for event, expected in (
                (issue(other, "maker", "A", self.a), "rejected"),
                (issue(other, "checker", "B", self.b), "rejected"),
                (self.m, "pending"),
                (issue(changed, "checker", "B", self.b), "conflict"),
                (self.c, "conflict"),
            ):
                bus.publish(event)
                self.assertEqual(bus.consume_one(self.live, 15000), expected)
        self.assertEqual(self.counts(), (1, 0))

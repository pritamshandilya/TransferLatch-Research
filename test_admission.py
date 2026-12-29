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
from transferlatch.events import issue
from transferlatch.ledger import Ledger
from transferlatch.live import LiveProcessor
from transferlatch.payment import Payment, Rejected
from transferlatch.service import settlement_service
from transferlatch.transport import KafkaTransport


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.key = (Ed25519PrivateKey.generate() for _ in range(3))
        self.maker = Approver("A", self.a.public_key())
        self.checker = Approver("B", self.b.public_key())
        self.verifier = Verifier(maker=self.maker, checker=self.checker)
        self.policy = Policy(self.key.public_key(), frozenset({("buyer", "shop")}))
        self.p = Payment("buyer", "shop", 100, "USD")
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.sqlite3"
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.live = LiveProcessor(self.db, self.verifier, self.policy, allow_no_validators=True)
        self.nonce = self.live.challenge(self.p)
        self.grant = authorise(self.p, self.nonce, self.key)

    def service(self):
        return settlement_service(self.path, self.maker, self.checker, self.policy, allow_no_validators=True)

    def events(self):
        return issue(self.p, "maker", "A", self.a), issue(self.p, "checker", "B", self.b)

    def test_forged_and_unsigned(self):
        for bad in (self.p, authorise(self.p, self.nonce, self.a),
                    replace(self.grant, signature=bytes(64))):
            with self.assertRaises(Rejected):
                self.live.admit(bad)
        self.assertEqual(self.live.accept(self.events()[0].encode()), "rejected")
        self.live.admit(self.grant)

    def test_separate_authority_key(self):
        for key in (self.a, self.b):
            with self.assertRaises(ValueError):
                LiveProcessor(self.db, self.verifier, replace(self.policy, authority=key.public_key()), allow_no_validators=True)

    def test_modified_grant_and_challenge_substitution(self):
        changed = replace(self.p, amount_minor=101)
        for bad in (
            replace(self.grant, payment=changed),
            replace(self.grant, expires=self.grant.expires + 1),
            replace(self.grant, debit="other"),
            replace(self.grant, challenge=self.live.challenge(self.p)),
            authorise(changed, self.nonce, self.key),
            authorise(self.p, "f" * 64, self.key),
        ):
            with self.assertRaises(Rejected):
                self.live.admit(bad)
        self.live.admit(self.grant)

    def test_expired_grant_and_stale_challenge(self):
        with patch("time.time", return_value=self.grant.expires):
            with self.assertRaises(Rejected):
                self.live.admit(self.grant)
            with self.assertRaises(Rejected):
                self.live.admit(authorise(self.p, self.nonce, self.key))

    def test_unauthorised_accounts_with_valid_authority_signature(self):
        for p in (replace(self.p, payer="other"), replace(self.p, beneficiary="other")):
            with self.assertRaises(Rejected):
                self.live.admit(authorise(p, self.live.challenge(p), self.key))

    def test_managed_database_rejects_direct_ledger(self):
        approvals = [e.approval for e in self.events()]
        with self.assertRaises(Rejected):
            Ledger(self.db, self.verifier).settle(self.p, approvals)

    def test_corrupt_persisted_admission_blocks_recovery(self):
        self.live.admit(self.grant)
        first, second = self.events()
        self.live.accept(first.encode())
        with self.db:
            self.db.execute("UPDATE challenges SET signature=zeroblob(64)")
        self.assertEqual(self.live.accept(second.encode()), "rejected")
        self.assertEqual(self.live.recover(), {self.p.transaction_id: "rejected"})
        self.assertEqual(self.db.execute("SELECT count(*) FROM settlements").fetchone()[0], 0)

    def test_service_isolation_replay_and_restart(self):
        with self.service() as client:
            with self.assertRaises(Rejected):
                client._call("settle", {})
            with closing(sqlite3.connect(self.path, timeout=0)) as other:
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    other.execute("SELECT * FROM settlements")
            nonce = client.challenge(self.p)
            with self.assertRaises(Rejected):
                client.admit(authorise(self.p, nonce, self.b))
            grant = authorise(self.p, nonce, self.key)
            client.admit(grant)
            first, second = self.events()
            self.assertEqual(client.accept(first.encode()), "pending")
        with self.service() as client:
            with self.assertRaises(Rejected):
                client.admit(grant)
            self.assertEqual(client.accept(second.encode()), "settled")
            self.assertEqual(client.accept(first.encode()), "duplicate")

    @unittest.skipUnless(os.getenv("RUN_KAFKA") == "1", "requires local Kafka")
    def test_kafka_through_service(self):
        topic = "tl-" + uuid4().hex
        with self.service() as client, closing(KafkaTransport(topic, topic)) as bus:
            client.admit(authorise(self.p, client.challenge(self.p), self.key))
            first, second = self.events()
            for event, status in ((second, "pending"), (first, "settled"), (first, "duplicate")):
                bus.publish(event)
                self.assertEqual(bus.consume_one(client, 15000), status)

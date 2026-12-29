import json
import os
import secrets
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lab.runner import SIGNALS, execute
from transferlatch.admission import Policy, authorise
from transferlatch.api import server
from transferlatch.approvals import Approver, Verifier
from transferlatch.events import issue
from transferlatch.ledger import Ledger
from transferlatch.live import LiveProcessor
from transferlatch.payment import Payment, Rejected
from transferlatch.service import settlement_service
from transferlatch.synthetic import Beneficiary
from transferlatch.transport import KafkaTransport
from transferlatch.validators import Registry, attest


class Validators(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.k, self.v = (
            Ed25519PrivateKey.generate() for _ in range(4)
        )
        self.m = Approver("A", self.a.public_key())
        self.c = Approver("B", self.b.public_key())
        self.verifier = Verifier(maker=self.m, checker=self.c)
        self.policy = Policy(self.k.public_key(), frozenset({("buyer", "shop")}))
        self.provider = Beneficiary(frozenset({"shop"}))
        self.rules = Registry(1).register(self.provider, self.v.public_key()).freeze()
        self.path = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "ledger.sqlite3"
        )
        self.p = Payment("buyer", "shop", 123, "EUR")
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.live = LiveProcessor(self.db, self.verifier, self.policy, self.rules)
        self.grant = self.register(self.live)
        self.first, self.second = self.approvals()
        self.e = self.evidence()

    def register(self, client):
        grant = authorise(self.p, client.challenge(self.p), self.k)
        client.admit(grant)
        return grant

    def approvals(self):
        return issue(self.p, "maker", "A", self.a), issue(
            self.p, "checker", "B", self.b
        )

    def evidence(self):
        return attest(self.provider, self.v, self.p, self.grant.challenge, 1)

    def service(self):
        return settlement_service(self.path, self.m, self.c, self.policy, self.rules)

    def test_issuer_version_tamper_and_reuse(self):
        nonce = self.grant.challenge
        other = replace(self.p, transaction_id=str(uuid4()))
        self.live.admit(authorise(other, self.live.challenge(other), self.k))
        for bad in (
            attest(self.provider, self.a, self.p, nonce, 1),
            attest(replace(self.provider), self.v, self.p, nonce, 2),
            attest(self.provider, self.v, self.p, "a" * 64, 1),
            replace(self.e, issuer="other"),
            replace(self.e, outcome="deny"),
            replace(self.e, transaction_id=other.transaction_id),
            replace(self.e, version="TransferLatch/validation/v2"),
            replace(self.e, expires=self.e.expires + 1),
        ):
            self.assertEqual(self.live.accept(bad.encode()), "rejected")
        self.assertEqual(self.live.accept(self.first.encode()), "pending")
        self.assertEqual(self.live.accept(self.second.encode()), "rejected")
        self.assertEqual(
            self.live.status(self.p.transaction_id, True)["validators"], []
        )
        self.assertEqual(self.live.accept(self.e.encode()), "settled")
        self.assertEqual(self.live.accept(self.e.encode()), "duplicate")

    def test_legacy_bypass_and_restart(self):
        for ledger in (
            Ledger(self.db, self.verifier),
            Ledger(self.db, self.verifier, self.policy),
            self.live.ledger,
        ):
            for live in (True, False):
                with self.assertRaises(Rejected):
                    ledger.settle(
                        self.p, [self.first.approval, self.second.approval], live=live
                    )
        for rules in (
            None,
            Registry(1)
            .register(self.provider, self.v.public_key(), mandatory=False)
            .freeze(),
        ):
            with self.assertRaises(Rejected):
                LiveProcessor(self.db, self.verifier, self.policy, rules)
        self.live.accept(self.first.encode())
        self.live.accept(self.second.encode())
        self.db.close()
        with self.service() as client:
            self.assertEqual(client.status(self.p.transaction_id)["state"], "unsettled")
            self.assertEqual(client.accept(self.e.encode()), "settled")
        with self.service() as client:
            self.assertTrue(client.status(self.p.transaction_id, True)["reconciled"])
            self.assertEqual(client.accept(self.e.encode()), "duplicate")

    def test_validator_redelivery_and_startup_recover_persisted_evidence(self):
        for restart in (False, True):
            self.p = replace(self.p, transaction_id=str(uuid4()))
            self.grant = self.register(self.live)
            for event in self.approvals():
                self.live.accept(event.encode())
            evidence = self.evidence()
            with patch.object(
                self.live.ledger, "settle", side_effect=sqlite3.OperationalError
            ):
                with self.assertRaises(sqlite3.OperationalError):
                    self.live.accept(evidence.encode())
            if restart:
                self.db.close()
                with self.service() as client:
                    self.assertEqual(
                        client.status(self.p.transaction_id)["state"], "settled"
                    )
            else:
                self.assertEqual(self.live.accept(evidence.encode()), "settled")

    def test_conflict_on_complete_pair_before_recovery(self):
        self.live.accept(self.e.encode())
        self.live.accept(self.first.encode())
        with patch.object(
            self.live.ledger, "settle", side_effect=sqlite3.OperationalError
        ):
            with self.assertRaises(sqlite3.OperationalError):
                self.live.accept(self.second.encode())
        deny = attest(Beneficiary(frozenset()), self.v, self.p, self.grant.challenge, 1)
        self.assertEqual(self.live.accept(deny.encode()), "conflict")
        self.db.close()
        with self.service() as client:
            self.assertEqual(client.status(self.p.transaction_id)["state"], "conflict")
            self.assertEqual(client.accept(self.e.encode()), "conflict")

    def test_expiry_at_final_check_and_on_recovery(self):
        self.live.accept(self.e.encode())
        self.live.accept(self.first.encode())
        expiry = self.e.expires
        with patch(
            "transferlatch.approvals.time.time",
            side_effect=[expiry - 1, expiry - 1, expiry],
        ):
            self.assertEqual(self.live.accept(self.second.encode()), "rejected")
        with patch("time.time", return_value=expiry):
            self.assertEqual(self.live.recover()[self.p.transaction_id], "rejected")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM settlements").fetchone()[0], 0
        )

    def test_read_only_replay_and_audit_tamper(self):
        for event in (self.first, self.second):
            self.live.accept(event.encode())
        self.assertEqual(self.rules.authenticate(self.e.encode()), self.e)
        self.assertEqual(self.live.recover()[self.p.transaction_id], "rejected")
        self.live.accept(self.e.encode())
        with self.db:
            self.db.execute("DELETE FROM validator_evidence")
        with self.assertRaises(Rejected):
            self.live.ledger.verify_evidence(self.p.transaction_id)

    def test_concurrent_service_ingress(self):
        self.db.close()
        with self.service() as client, ThreadPoolExecutor(4) as pool:
            client.accept(self.first.encode())
            client.accept(self.e.encode())
            results = list(pool.map(client.accept, [self.second.encode()] * 4))
            self.assertCountEqual(results, ["settled"] + ["duplicate"] * 3)

    def test_api(self):
        self.db.close()
        write, read = secrets.token_hex(32), secrets.token_hex(32)
        tokens = {
            write: {"challenges", "admissions", "evidence"},
            read: {"validators", "status", "audit"},
        }
        with self.service() as client, server(client, tokens, 0) as http:
            threading.Thread(target=http.serve_forever, daemon=True).start()
            self.addCleanup(http.shutdown)

            def call(token, path, body=None, code=200):
                with closing(HTTPConnection(*http.server_address, timeout=5)) as conn:
                    conn.request(
                        "GET" if body is None else "POST",
                        "/v1/" + path,
                        None if body is None else json.dumps(body),
                        {
                            "Authorization": "Bearer " + token,
                            "Content-Type": "application/json",
                        },
                    )
                    response = conn.getresponse()
                    self.assertEqual(response.status, code)
                    return json.load(response)

            call("invalid", "validators", code=401)
            call(read, "challenges", {}, 403)
            call(write, "transactions/" + self.p.transaction_id + "/audit", code=403)
            self.assertTrue(call(read, "validators")["validators"][0]["mandatory"])
            self.p = replace(self.p, transaction_id=str(uuid4()))
            call(write, "challenges", dict(asdict(self.p), policy=0), 400)
            nonce = call(write, "challenges", asdict(self.p), 201)["challenge"]
            self.grant = authorise(self.p, nonce, self.k)
            grant = dict(asdict(self.grant), signature=self.grant.signature.hex())
            call(write, "admissions", grant, 201)
            call(write, "admissions", grant, 400)
            path = "transactions/" + self.p.transaction_id
            for e in self.approvals():
                call(write, "evidence", json.loads(e.encode()))
            self.assertEqual(call(read, path)["state"], "unsettled")
            self.assertEqual(
                call(write, "evidence", asdict(self.evidence()))["result"], "settled"
            )
            self.assertTrue(call(read, path + "/audit")["reconciled"])

    @unittest.skipUnless(os.getenv("RUN_KAFKA") == "1", "requires local Kafka")
    def test_kafka_validator(self):
        self.db.close()
        topic = "tl-" + uuid4().hex
        with self.service() as client, closing(KafkaTransport(topic, topic)) as bus:
            for e, status in [
                (self.first, "pending"),
                (self.second, "rejected"),
                (self.e, "settled"),
                (self.e, "duplicate"),
            ]:
                bus.publish(e)
                self.assertEqual(bus.consume_one(client, 15000), status)

    def test_synthetic_profiles(self):
        html = Path("security-lab.html").read_text()
        data = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
        for strict in (True, False):
            for scenario in SIGNALS:
                expected = scenario in ("travel", "familiar") or (
                    not strict and scenario in ("suspicious", "unavailable")
                )
                recorded = data["profiles"]["strict" if strict else "advisory"][
                    scenario
                ]
                for trace in (recorded, execute(scenario, strict)):
                    self.assertEqual(trace["count"], int(expected))
                    self.assertIs(trace["reconciled"], True if expected else None)

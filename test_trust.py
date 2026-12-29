"""Synthetic trust boundary probes. KNOWN_BREACH passes only on actual settlement."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from transferlatch.admission import Policy, authorise
from transferlatch.approvals import Approver, Verifier
from transferlatch.events import issue
from transferlatch.live import LiveProcessor
from transferlatch.payment import Payment, Rejected
from transferlatch.service import settlement_service
from transferlatch.synthetic import Beneficiary, Location
from transferlatch.validators import Registry, attest, canonical


class Trust(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.db"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.a, self.b, self.k, self.v, self.loc, self.rogue = (
            Ed25519PrivateKey.generate() for _ in range(6)
        )
        self.m = Approver("M", self.a.public_key())
        self.c = Approver("C", self.b.public_key())
        self.routes = [("buyer", "shop"), ("buyer", "other")]
        self.policy = Policy(self.k.public_key(), frozenset(self.routes))
        self.provider = Beneficiary(frozenset({"shop"}))
        self.location = Location("familiar")
        self.rules = (
            Registry(1)
            .register(self.provider, self.v.public_key())
            .register(self.location, self.loc.public_key(), mandatory=False)
            .freeze()
        )
        self.p = Payment("buyer", "shop", 100, "EUR")

    def start(self, **options):
        args = {
            "maker": self.m,
            "checker": self.c,
            "policy": self.policy,
            "rules": self.rules,
        }
        args.update(options)
        return settlement_service(self.path, **args)

    def live(self, **options):
        return LiveProcessor(
            self.db,
            Verifier(maker=self.m, checker=self.c),
            self.policy,
            self.rules,
            **options,
        )

    def prepare(self, live):
        nonce = live.challenge(self.p)
        live.admit(authorise(self.p, nonce, self.k))
        events = [
            issue(self.p, "maker", "M", self.a),
            issue(self.p, "checker", "C", self.b),
        ]
        if self.rules:
            events.insert(0, attest(self.provider, self.v, self.p, nonce, 1))
        return nonce, events

    def settle(self, live, events=None):
        if events is None:
            _, events = self.prepare(live)
        for event in events:
            result = live.accept(event.encode())
        self.assertEqual(result, "settled")
        self.assertEqual(
            self.db.execute(
                "SELECT transaction_id, amount_minor FROM settlements"
            ).fetchall(),
            [(self.p.transaction_id, self.p.amount_minor)],
        )
        self.assertTrue(live.status(self.p.transaction_id, True)["reconciled"])

    def test_PREVENTED_drift(self):
        self.live()
        key = self.rogue.public_key()
        for name, change in {
            "maker_key": {"maker": replace(self.m, key=key)},
            "checker_key": {"checker": replace(self.c, key=key)},
            "maker_name": {"maker": replace(self.m, name="X")},
            "checker_name": {"checker": replace(self.c, name="Y")},
            "admission": {"policy": replace(self.policy, authority=key)},
            "added": {
                "policy": replace(
                    self.policy, routes=self.policy.routes | {("new", "shop")}
                )
            },
            "removed": {
                "policy": replace(self.policy, routes=frozenset(self.routes[:1]))
            },
            "validators": {"rules": replace(self.rules, version=2)},
        }.items():
            with self.subTest(name), self.assertRaises(Rejected), self.start(**change):
                pass

    def test_PREVENTED_in_transaction_change(self):
        live = self.live()
        _, events = self.prepare(live)
        other = self.enterContext(closing(sqlite3.connect(":memory:")))
        LiveProcessor(
            other,
            live.verifier,
            replace(self.policy, routes=self.policy.routes | {("new", "shop")}),
            self.rules,
        )
        (changed,) = other.execute("SELECT config FROM validator_policy").fetchone()
        self.db.execute("CREATE TABLE replacement AS SELECT ? AS config", (changed,))
        self.db.execute("""CREATE TRIGGER simulate_drift AFTER INSERT ON settlements BEGIN
            UPDATE validator_policy SET config=(SELECT config FROM replacement);
        END""")
        self.db.commit()
        for event in events:
            result = live.accept(event.encode())
        self.assertEqual(result, "rejected")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM settlements").fetchone(), (0,)
        )

    def test_PREVENTED_false_mismatch(self):
        self.settle(self.live())
        for routes in (self.policy.routes, tuple(sorted(self.routes, reverse=True))):
            with self.start(policy=replace(self.policy, routes=routes)) as client:
                self.assertTrue(
                    client.status(self.p.transaction_id, True)["reconciled"]
                )

    def test_PREVENTED_policy_loss(self):
        for legacy in (False, True):
            for sql in ("DROP TABLE validator_policy", "DELETE FROM validator_policy"):
                with self.subTest(legacy=legacy, sql=sql):
                    self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
                    options = {}
                    if legacy:
                        self.rules = None
                        options = {"allow_no_validators": True}
                    self.settle(self.live(**options))
                    self.db.execute(sql)
                    self.db.commit()
                    before = list(self.db.iterdump())
                    with self.assertRaisesRegex(Rejected, "snapshot"):
                        self.live(**options)
                    self.assertEqual(before, list(self.db.iterdump()))

    def test_PREVENTED_unpinned_history(self):
        tables = (
            "settlements",
            "approval_evidence",
            "instructions",
            "challenges",
            "live_events",
            "validator_evidence",
        )
        for remaining in tables:
            with self.subTest(remaining):
                self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
                self.settle(self.live())
                for table in tables:
                    if table != remaining:
                        self.db.execute(f"DROP TABLE {table}")
                self.db.execute("DROP TABLE validator_policy")
                self.db.commit()
                before = list(self.db.iterdump())
                with self.assertRaisesRegex(Rejected, "snapshot"):
                    self.live()
                self.assertEqual(before, list(self.db.iterdump()))

    def test_PREVENTED_old_format(self):
        self.live()
        self.db.execute(
            "UPDATE validator_policy SET config=?", (canonical(asdict(self.rules)),)
        )
        self.db.commit()
        with self.assertRaisesRegex(Rejected, "snapshot"), self.start():
            pass

    def test_PREVENTED_implicit(self):
        optional = (
            Registry(1)
            .register(self.provider, self.v.public_key(), mandatory=False)
            .freeze()
        )
        for kwargs in ({}, {"rules": optional}):
            self.path = self.path.with_name("optional.db" if kwargs else "implicit.db")
            with (
                self.subTest(kwargs),
                self.assertRaises(Rejected),
                settlement_service(self.path, self.m, self.c, self.policy, **kwargs),
            ):
                pass

    def test_PREVENTED_mode_switch(self):
        with self.start(rules=None, allow_no_validators=True) as client:
            self.assertIsNone(client.validators())
        with self.assertRaises(Rejected), self.start():
            pass
        self.path = self.path.with_name("strict.db")
        with self.start():
            pass
        with (
            self.assertRaises(Rejected),
            self.start(rules=None, allow_no_validators=True),
        ):
            pass

    def test_PREVENTED_orphan(self):
        live = self.live()
        self.db.execute(
            "INSERT INTO settlements VALUES (?, 'buyer','shop',100,'EUR',1)",
            (self.p.transaction_id,),
        )
        self.db.commit()
        self.assertEqual(live.status(self.p.transaction_id)["state"], "unreconciled")
        self.check_failure()

    def check_failure(self):
        with self.assertRaisesRegex(Rejected, "unreconciled"), self.start():
            pass
        self.check_scan([self.p.transaction_id])

    def check_scan(self, expected):
        from transferlatch.service import inspect_settlements

        before = self.path.read_bytes()
        self.assertEqual(
            inspect_settlements(self.path, self.m, self.c, self.policy, self.rules),
            expected,
        )
        self.assertEqual(before, self.path.read_bytes())

    def test_PREVENTED_missing_evidence(self):
        live = self.live()
        self.settle(live)
        self.db.execute("DELETE FROM approval_evidence")
        self.db.commit()
        self.check_failure()

    def test_PREVENTED_false_alarm(self):
        self.settle(self.live())
        self.check_scan([])

    def test_KNOWN_BREACH_joint_edit(self):
        self.live()
        self.a = self.rogue
        self.m = replace(self.m, key=self.a.public_key())
        original = self.db
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.live()
        snapshot = self.db.execute("SELECT config FROM validator_policy").fetchone()
        self.db = original
        self.db.execute("UPDATE validator_policy SET config=?", snapshot)
        self.db.commit()
        self.settle(self.live())

    def test_KNOWN_BREACH_restore(self):
        live = self.live()
        _, events = self.prepare(live)
        with closing(sqlite3.connect(":memory:")) as backup:
            self.db.backup(backup)
            self.settle(live, events)
            backup.backup(self.db)
        self.settle(self.live(), events)

    def test_KNOWN_BREACH_excess(self):
        intended_minor = self.p.amount_minor
        self.p = replace(self.p, amount_minor=1000000)
        self.assertGreater(self.p.amount_minor, intended_minor)
        self.settle(self.live())

    def test_KNOWN_BREACH_dishonest(self):
        self.p = replace(self.p, beneficiary="other")
        self.assertEqual(self.provider.validate(self.p, ""), "deny")
        self.provider = Beneficiary(frozenset({"other"}))
        self.settle(self.live())

    def test_AVAILABILITY_RISK_optional_conflict(self):
        live = self.live()
        nonce, events = self.prepare(live)
        for provider in (self.location, Location("suspicious")):
            result = live.accept(attest(provider, self.loc, self.p, nonce, 1).encode())
        self.assertEqual(result, "conflict")
        for event in events:
            live.accept(event.encode())
        self.assertEqual(self.live().status(self.p.transaction_id)["state"], "conflict")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM settlements").fetchone(), (0,)
        )

"""Durable live inbox. Only this path submits events to the ledger."""
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict

from .admission import Admission, Policy
from .approvals import Verifier
from .enforcement import initialise, require_config
from .events import replay
from .ledger import DuplicatePayment, Ledger
from .payment import Payment, Rejected
from .validators import VERSION, digest


class LiveProcessor:
    def __init__(self, db: sqlite3.Connection, verifier: Verifier, policy: Policy, rules=None, *, allow_no_validators=False):
        self.rules = rules
        self.db = db
        self.verifier = verifier
        verifier.check_authority(policy.authority)
        self.policy = policy
        if rules is None:
            if allow_no_validators is not True:
                raise Rejected("Mandatory validator required unless allow_no_validators=True")
        elif allow_no_validators or not any(entry[3] for entry in rules.entries):
            raise Rejected("Provide mandatory validators or explicitly disable validation without rules")
        db.execute("BEGIN IMMEDIATE")
        try:
            self._initialise(db, verifier, policy, rules)
            if self.ledger.failures():
                raise Rejected("Ledger contains unreconciled settlements. Run inspect_settlements")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _initialise(self, db, verifier, policy, rules):
        self.ledger = Ledger(db, verifier, policy, rules)
        initialise(db, self.ledger.snapshot())
        db.execute("""
            CREATE TABLE IF NOT EXISTS challenges (
                nonce TEXT PRIMARY KEY, transaction_id TEXT NOT NULL,
                details TEXT NOT NULL, created INTEGER NOT NULL, issued INTEGER, signature BLOB
            )
        """)
        db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS one_grant ON challenges(transaction_id)
            WHERE signature IS NOT NULL
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS live_events (
                event_id TEXT PRIMARY KEY,
                transaction_id TEXT NOT NULL,
                role TEXT NOT NULL,
                raw BLOB NOT NULL,
                UNIQUE(transaction_id, role)
            )
        """)

    @contextmanager
    def _write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            require_config(self.db, self.ledger.snapshot())
            yield
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def challenge(self, payment: Payment) -> str:
        payment.validate()
        nonce = secrets.token_hex(32)
        with self._write():
            self.db.execute("INSERT INTO challenges VALUES (?, ?, ?, ?, NULL, NULL)",
                            (nonce, payment.transaction_id, json.dumps(asdict(payment)), int(time.time())))
        return nonce

    def admit(self, grant: Admission):
        with self._write():
            now = int(time.time())
            self.policy.verify(grant, now)
            payment = grant.payment
            tx = payment.transaction_id
            used = self.db.execute("""
                SELECT transaction_id FROM settlements WHERE transaction_id = ?
                UNION ALL SELECT transaction_id FROM live_events WHERE transaction_id = ?
                UNION ALL SELECT transaction_id FROM instructions WHERE transaction_id = ?
            """, (tx, tx, tx)).fetchone()
            if used:
                raise Rejected("Use a new transaction ID")
            consumed = self.db.execute("""
                UPDATE challenges SET issued=?, signature=?
                WHERE nonce=? AND transaction_id=? AND signature IS NULL AND details=?
                  AND created <= ? AND created > ?
            """, (grant.issued, grant.signature, grant.challenge, tx, json.dumps(asdict(payment)),
                  grant.issued, now - 300))
            if consumed.rowcount != 1:
                raise Rejected("Unknown, expired or consumed challenge")
            self.db.execute("""
                INSERT INTO instructions VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
            """, (tx, payment.payer, payment.beneficiary, payment.amount_minor,
                  payment.currency, now, grant.expires))

    def _validation(self, raw):
        evidence = self.rules.authenticate(raw)
        tx = evidence.transaction_id
        with self._write():
            row = self.db.execute("""
                SELECT payer, beneficiary, amount_minor, currency, opened, expires, conflict, nonce
                FROM instructions JOIN challenges USING(transaction_id)
                WHERE transaction_id=? AND signature IS NOT NULL
            """, (tx,)).fetchone()
            if not row or evidence.challenge != row[7]:
                return "rejected"
            if self.db.execute("SELECT 1 FROM settlements WHERE transaction_id=?", (tx,)).fetchone():
                return "duplicate"
            if row[6] is not None:
                return "conflict"
            previous = self.db.execute(
                "SELECT raw FROM validator_evidence WHERE tx=? AND kind=?", (tx, evidence.kind)
            ).fetchone()
            if ((previous and previous != (raw,))
                    or digest(Payment(*row[:4], tx)) != evidence.transaction_digest):
                self.db.execute("UPDATE instructions SET conflict=? WHERE transaction_id=?", (raw, tx))
                return "conflict"
            now = int(time.time())
            if not row[4] <= evidence.issued <= now < min(row[5], evidence.expires):
                return "rejected"
            if not previous:
                self.db.execute("INSERT INTO validator_evidence VALUES (?,?,?)", (tx, evidence.kind, raw))
        # Redelivery can finish work if the worker stopped after storing evidence.
        return self._attempt(tx)

    def status(self, tx, audit=False):
        row = self.db.execute(
            "SELECT conflict, expires FROM instructions WHERE transaction_id=?", (tx,)
        ).fetchone()
        settled = self.db.execute("SELECT settled_at FROM settlements WHERE transaction_id=?",
                                  (tx,)).fetchone()
        if settled:
            try:
                self.ledger.verify_evidence(tx)
            except (ValueError, TypeError, AttributeError, RecursionError, sqlite3.DatabaseError):
                result = {"transaction_id": tx, "state": "unreconciled",
                              "policy": self.rules.version if self.rules else 0}
                if audit:
                    result.update(reconciled=False, admission=None, validators=[],
                                  approvals=[], conflict=None)
                return result
        elif not row:
            return None
        state = ("settled" if settled else "conflict" if row[0] is not None else
                 "expired" if int(time.time()) >= row[1] else "unsettled")
        result = {"transaction_id": tx, "state": state, "policy": self.rules.version if self.rules else 0}
        if audit:
            grant = self.db.execute("""
                SELECT i.payer,i.beneficiary,i.amount_minor,i.currency,i.expires,
                       c.nonce,c.issued,c.signature
                FROM instructions i JOIN challenges c USING(transaction_id)
                WHERE transaction_id=? AND c.signature IS NOT NULL
            """, (tx,)).fetchone()
            result["admission"] = None
            if grant:
                result["admission"] = {"payment": asdict(Payment(*grant[:4], tx)),
                                           "debit": grant[0], "credit": grant[1], "expires": grant[4],
                                           "challenge": grant[5], "issued": grant[6], "signature": grant[7].hex()}
            result["validators"] = [json.loads(raw) for raw, in self.db.execute(
                "SELECT raw FROM validator_evidence WHERE tx=?", (tx,))]
            result["approvals"] = [json.loads(raw) for raw, in self.db.execute(
                "SELECT raw FROM live_events WHERE transaction_id=?", (tx,))]
            result["conflict"] = json.loads(row[0]) if row[0] else None
            result["reconciled"] = True if settled else None
        return result

    def accept(self, raw: bytes) -> str:
        if not isinstance(raw, bytes):
            return "rejected"
        if self.rules and VERSION.encode() in raw:
            try:
                if json.loads(raw).get("version") == VERSION:
                    return self._validation(raw)
            except (ValueError, TypeError, AttributeError, RecursionError):
                return "rejected"
        try:
            event = replay(raw, self.verifier)
        except Rejected:
            return "rejected"
        tx = event.payment.transaction_id
        with self._write():
            if self.db.execute("SELECT 1 FROM settlements WHERE transaction_id=?", (tx,)).fetchone():
                return "duplicate"
            row = self.db.execute("""
                SELECT payer, beneficiary, amount_minor, currency, opened, expires, conflict
                FROM instructions JOIN challenges USING(transaction_id)
                WHERE transaction_id = ? AND signature IS NOT NULL
            """, (tx,)).fetchone()
            if not row:
                return "rejected"
            if row[6] is not None:
                return "conflict"
            stored = self.db.execute("""
                SELECT raw FROM live_events WHERE event_id = ?
                   OR (transaction_id = ? AND role = ?)
            """, (event.event_id, tx, event.approval.role)).fetchall()
            if event.payment != Payment(*row[:4], tx) or any(r[0] != raw for r in stored):
                self.db.execute("UPDATE instructions SET conflict=? WHERE transaction_id=?",
                                (raw, tx))
                return "conflict"
            now = int(time.time())
            if not row[4] <= event.approval.issued_at <= now < row[5]:
                return "rejected"
            try:
                self.verifier.verify_one(event.payment, event.approval, now)
            except Rejected:
                return "rejected"
            if not stored:
                self.db.execute("INSERT INTO live_events VALUES (?, ?, ?, ?)",
                                (event.event_id, tx, event.approval.role, raw))
        # Redelivery must retry a complete pair after a crash before settlement.
        return self._attempt(tx)

    def _attempt(self, tx: str) -> str:
        rows = self.db.execute("SELECT raw FROM live_events WHERE transaction_id = ?", (tx,))
        try:
            events = [replay(raw, self.verifier) for raw, in rows]
            if len(events) != 2:
                return "pending"
            payment = events[0].payment
            if payment.transaction_id != tx or events[1].payment != payment:
                return "conflict"
            self.ledger.settle(payment, [e.approval for e in events], live=True)
        except DuplicatePayment:
            return "duplicate"
        except Rejected:
            return "rejected"
        return "settled"

    def recover(self) -> dict[str, str]:
        """Resume complete live pairs after restart. Never use for archival replay."""
        pairs = self.db.execute("""
            SELECT transaction_id FROM live_events JOIN instructions USING(transaction_id)
            WHERE conflict IS NULL AND transaction_id NOT IN (SELECT transaction_id FROM settlements)
            GROUP BY transaction_id HAVING count(*) = 2
        """).fetchall()
        return {tx: self._attempt(tx) for tx, in pairs}

import json
import sqlite3
from dataclasses import asdict

from .admission import Admission, Policy
from .approvals import Approval, Verifier
from .enforcement import config, enforce, require_config
from .payment import Payment, Rejected


class DuplicatePayment(Rejected):
    pass


class Ledger:
    def __init__(self, db: sqlite3.Connection, verifier: Verifier, policy: Policy | None = None, rules=None, *, read_only=False):
        self._rules = rules
        if rules:
            rules.check_keys(verifier, policy.authority)
        self._policy = policy
        if policy:
            verifier.check_authority(policy.authority)
        self._db = db
        self._verifier = verifier
        if read_only:
            return
        db.execute("""
            CREATE TABLE IF NOT EXISTS settlements (
                transaction_id TEXT PRIMARY KEY NOT NULL,
                payer TEXT NOT NULL,
                beneficiary TEXT NOT NULL,
                amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
                currency TEXT NOT NULL,
                settled_at INTEGER NOT NULL
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS approval_evidence (
                transaction_id TEXT NOT NULL REFERENCES settlements(transaction_id),
                role TEXT NOT NULL CHECK (role IN ('maker', 'checker')),
                name TEXT NOT NULL,
                issued_at INTEGER NOT NULL,
                signature BLOB NOT NULL,
                PRIMARY KEY (transaction_id, role)
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS instructions (
                transaction_id TEXT PRIMARY KEY NOT NULL,
                payer TEXT NOT NULL, beneficiary TEXT NOT NULL,
                amount_minor INTEGER NOT NULL, currency TEXT NOT NULL,
                opened INTEGER NOT NULL, expires INTEGER NOT NULL,
                conflict BLOB
            )
        """)

    def snapshot(self):
        return config(self._verifier, self._policy, self._rules)

    def failures(self):
        """Inspect a consistent snapshot without recovery or writes."""
        self._db.execute("SAVEPOINT scan")
        try:
            failures = []
            for tx, in self._db.execute("SELECT transaction_id FROM settlements ORDER BY transaction_id"):
                try:
                    self._verify_snapshot(tx)
                except (ValueError, TypeError, AttributeError, RecursionError, sqlite3.DatabaseError):
                    failures.append(tx)
            return failures
        finally:
            self._db.execute("RELEASE scan")

    def settle(self, payment: Payment, approvals: list[Approval], *, live=False):
        approvals = list(approvals)
        db = self._db
        # Wait for writers and (in rollback journal mode) readers before dating
        # the settlement. Explicit SQL also works with SQLite autocommit enabled.
        db.execute("BEGIN EXCLUSIVE")
        try:
            now = self._verifier.verify(payment, approvals)
            # Serialize admission and holds with settlement, even across connections.
            instruction = db.execute("""
                SELECT payer, beneficiary, amount_minor, currency, opened, expires, conflict
                FROM instructions WHERE transaction_id = ?
            """, (payment.transaction_id,)).fetchone()
            managed = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='challenges'"
            ).fetchone()
            if (managed or self._policy or live) and not (live and self._policy and instruction):
                raise Rejected("Signed live admission required")
            require_config(db, self.snapshot())
            if live:
                proof = db.execute("""
                    SELECT nonce, issued, signature FROM challenges
                    WHERE transaction_id=? AND signature IS NOT NULL
                """, (payment.transaction_id,)).fetchone()
                if not proof:
                    raise Rejected("Missing admission evidence")
                nonce, issued, signature = proof
                grant = Admission(payment, nonce, payment.payer, payment.beneficiary,
                                  issued, instruction[5], signature)
                self._policy.verify(grant, now)
            if instruction:
                expected = Payment(*instruction[:4], payment.transaction_id)
                opened, expires, conflict = instruction[4:]
                if conflict is not None or expected != payment:
                    raise Rejected("Conflicting instruction")
                if not opened <= now < expires or any(a.issued_at < opened for a in approvals):
                    raise Rejected("Outside instruction window")
            if live:
                enforce(db, self._rules, payment, nonce, opened, now, self.snapshot())
            result = db.execute("""
                INSERT INTO settlements
                    (transaction_id, payer, beneficiary, amount_minor, currency, settled_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(transaction_id) DO NOTHING
            """, (payment.transaction_id, payment.payer, payment.beneficiary,
                  payment.amount_minor, payment.currency, now))
            if result.rowcount == 0:
                raise DuplicatePayment("Already settled")
            db.executemany("""
                INSERT INTO approval_evidence
                    (transaction_id, role, name, issued_at, signature)
                VALUES (?, ?, ?, ?, ?)
            """, [(payment.transaction_id, a.role, a.name, a.issued_at, a.signature)
                  for a in approvals])
            # Reject even if the writes themselves took us past expiry.
            final = self._verifier.verify(payment, approvals)
            if instruction and not opened <= final < expires:
                raise Rejected("Instruction expired")
            if live:
                enforce(db, self._rules, payment, nonce, opened, final, self.snapshot())
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def verify_evidence(self, transaction_id: str) -> Payment:
        """Read one consistent snapshot and verify at the recorded settlement time."""
        self._db.execute("SAVEPOINT audit")
        try:
            return self._verify_snapshot(transaction_id)
        finally:
            self._db.execute("RELEASE audit")

    def _verify_snapshot(self, transaction_id):
        rows = self._db.execute("""
            SELECT s.payer, s.beneficiary, s.amount_minor, s.currency, s.settled_at,
                   e.role, e.name, e.issued_at, e.signature
            FROM settlements AS s JOIN approval_evidence AS e USING (transaction_id)
            WHERE s.transaction_id = ?
        """, (transaction_id,)).fetchall()
        if len(rows) != 2:
            raise Rejected("Missing settlement or incomplete evidence")
        payment = Payment(*rows[0][:4], transaction_id)
        approvals = [Approval(*row[5:]) for row in rows]
        settled = rows[0][4]
        self._verifier.verify_at(payment, approvals, settled)
        managed = self._db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='challenges'"
        ).fetchone()
        require_config(self._db, self.snapshot())
        if managed or self._policy:
            if not managed or not self._policy:
                raise Rejected("Admission evidence and policy required")
            proof = self._db.execute("""
                SELECT i.payer, i.beneficiary, i.amount_minor, i.currency, i.opened,
                       i.expires, c.nonce, c.details, c.created, c.issued, c.signature
                FROM instructions i JOIN challenges c USING(transaction_id)
                WHERE transaction_id=? AND i.conflict IS NULL AND c.signature IS NOT NULL
            """, (transaction_id,)).fetchall()
            if len(proof) != 1:
                raise Rejected("Missing or ambiguous admission")
            opened, expires, nonce, details, created, issued, signature = proof[0][4:]
            if (Payment(*proof[0][:4], transaction_id) != payment
                    or details != json.dumps(asdict(payment))
                    or any(type(t) is not int for t in (opened, created, issued))
                    or not 0 <= created <= issued <= opened <= settled
                    or opened - created >= 300
                    or any(a.issued_at < opened for a in approvals)):
                raise Rejected("Inconsistent admission history")
            grant = Admission(payment, nonce, payment.payer, payment.beneficiary,
                              issued, expires, signature)
            self._policy.verify(grant, settled)
            enforce(self._db, self._rules, payment, nonce, opened, settled, self.snapshot())
        return payment

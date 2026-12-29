"""Persistent validator gate shared by live settlement and historical audit."""

from dataclasses import asdict

from .payment import Rejected
from .validators import canonical, digest


def config(verifier, policy, rules):
    if policy is None:
        return None  # Standalone approval-only ledger, never a managed snapshot.
    return canonical(
        {
            "format": 1,
            "approvers": verifier.identities(),
            "authority": policy.authority.public_bytes_raw().hex(),
            "routes": sorted(policy.routes),
            "allow_no_validators": rules is None,
            "validators": asdict(rules) if rules else None,
        }
    )


def initialise(db, snapshot):
    """Called within the same transaction as schema creation and startup audit."""
    tables = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "validator_policy" not in tables:
        for table in (
            "settlements",
            "approval_evidence",
            "instructions",
            "challenges",
            "live_events",
            "validator_evidence",
        ):
            if (
                table in tables
                and db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
            ):
                raise Rejected("Missing trust snapshot on ledger with history")
        if tables.intersection({"challenges", "live_events", "validator_evidence"}):
            raise Rejected("Missing trust snapshot on previously managed ledger")
        db.execute("""CREATE TABLE validator_policy (
            id INTEGER PRIMARY KEY CHECK(id=1), config BLOB NOT NULL)""")
        db.execute("INSERT INTO validator_policy VALUES (1, ?)", (snapshot,))
        db.execute("""CREATE TABLE validator_evidence (
            tx TEXT NOT NULL, kind TEXT NOT NULL, raw BLOB NOT NULL,
            PRIMARY KEY(tx, kind))""")
    require_config(db, snapshot)
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='validator_evidence'"
    ).fetchone():
        raise Rejected("Missing validator evidence table")


def require_config(db, snapshot):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='validator_policy'"
    ).fetchone():
        if snapshot is not None:
            raise Rejected("Missing trust snapshot")
        return
    if snapshot is None or db.execute(
        "SELECT id, config FROM validator_policy"
    ).fetchall() != [(1, snapshot)]:
        raise Rejected("Missing, legacy or mismatched trust snapshot")


def enforce(db, rules, payment, nonce, opened, now, snapshot):
    require_config(db, snapshot)
    if not rules:
        return
    rows = dict(
        db.execute(
            "SELECT kind, raw FROM validator_evidence WHERE tx=?",
            (payment.transaction_id,),
        )
    )
    for kind, _, _, mandatory in rules.entries:
        if not mandatory:
            continue
        if kind not in rows:
            raise Rejected("Missing mandatory evidence")
        e = rules.authenticate(rows[kind])
        if (
            e.kind != kind
            or e.transaction_id != payment.transaction_id
            or e.transaction_digest != digest(payment)
            or e.challenge != nonce
            or not opened <= e.issued <= now < e.expires
            or e.outcome != "pass"
        ):
            raise Rejected("Mandatory validator did not pass")

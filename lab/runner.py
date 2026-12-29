"""Synthetic inputs only. The worker and offline audit supply all decisions."""
import sqlite3
import tempfile
import time
from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from transferlatch.admission import Policy, authorise
from transferlatch.approvals import Approver, Verifier
from transferlatch.events import issue, replay
from transferlatch.ledger import Ledger
from transferlatch.payment import Payment, Rejected
from transferlatch.service import settlement_service
from transferlatch.synthetic import profile
from transferlatch.validators import attest

CASES = {
    "valid": ["Legitimate payment", "A supplier payment has independent authorisation and two matching approvals."],
    "app": ["Compromised app", "An application submits signed approvals without registering an authorised instruction."],
    "forged": ["Forged admission", "An impostor signs the instruction with a key the settlement service does not trust."],
    "tamper": ["Tampered beneficiary", "The application changes the recipient to Delta Trading after the checker signs."],
    "duplicate": ["Duplicate delivery", "The same approval arrives again after the payment has already settled."],
    "expired": ["Expired approval", "The checker's signature is genuine but was issued more than five minutes ago."],
    "conflict": ["Conflicting instructions", "A second signed instruction changes the amount. A matching approval then arrives."],
}


SIGNALS = {
    "familiar": ["Familiar location", "The synthetic region is familiar. Location alone cannot establish identity."],
    "travel": ["Confirmed travel", "Travel prompts review. A separate synthetic signer confirms the trip under both profiles."],
    "suspicious": ["Suspicious location", "Compare a mandatory location check with an advisory risk signal."],
    "unavailable": ["Provider offline", "The synthetic location provider reports that it cannot evaluate this request."],
    "corrupt": ["Tampered evidence", "A third party changes the synthetic beneficiary verdict after signing."],
    "unknown": ["Unknown beneficiary", "The synthetic directory does not recognise this recipient."],
}


def execute(case, strict=True):
    if case not in CASES and case not in SIGNALS:
        raise ValueError("Unknown scenario")
    p = Payment("Aster Industries", "Meridian Supply", 1250000, "INR")
    a, b, k = (Ed25519PrivateKey.generate() for _ in range(3))
    maker = Approver("Maker", a.public_key())
    checker = Approver("Checker", b.public_key())
    verifier = Verifier(maker=maker, checker=checker)
    policy = Policy(k.public_key(), frozenset({(p.payer, p.beneficiary)}))
    rules, signers = profile(case, strict, p.beneficiary) if case in SIGNALS else (None, [])
    steps = []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "lab.sqlite3"
        with settlement_service(path, maker, checker, policy, rules, allow_no_validators=case not in SIGNALS) as client:
            if case == "app":
                steps.append(dict(role="Admission", result="absent"))
            else:
                key = Ed25519PrivateKey.generate() if case == "forged" else k
                grant = authorise(p, client.challenge(p), key)
                try:
                    client.admit(grant)
                    result = "admitted"
                except Rejected:
                    result = "rejected"
                steps.append(dict(role="Admission", result=result,
                                  signature=grant.signature.hex(), issued=grant.issued,
                                  expires=grant.expires, challenge=grant.challenge,
                                  verification="verified" if result == "admitted" else "failed"))

            for provider, key in signers:
                e = attest(provider, key, p, grant.challenge, rules.version)
                if case == "corrupt" and provider.kind == "beneficiary":
                    e = replace(e, outcome="deny")
                raw = e.encode()
                status = client.accept(raw)
                required = next(v["mandatory"] for v in rules.discover() if v["kind"] == e.kind)
                try:
                    rules.authenticate(raw)
                    verification = "verified"
                except Rejected:
                    verification = "failed"
                steps.append(dict(role=e.kind.replace("_", " ").title(), result=status,
                                  signature=e.signature, issued=e.issued, expires=e.expires,
                                  challenge=e.challenge, verification=verification, signal=e.outcome,
                                  required=required, issuer=e.issuer, digest=e.transaction_digest))

            first = issue(p, "maker", maker.name, a)
            if case == "expired":
                with patch("time.time", return_value=int(time.time()) - 301):
                    second = issue(p, "checker", checker.name, b)
            else:
                second = issue(p, "checker", checker.name, b)
            events = [first, second]
            if case == "tamper":
                events[1] = replace(second, payment=replace(p, beneficiary="Delta Trading"))
            if case == "duplicate":
                events.append(second)
            if case == "conflict":
                events.insert(1, issue(replace(p, amount_minor=1750000), "maker", maker.name, a))

            for event in events:
                raw = event.encode()
                status = client.accept(raw)
                try:
                    replay(raw, verifier)
                    check = "verified"
                except Rejected:
                    check = "failed"
                approval = event.approval
                steps.append(dict(role=approval.name, result=status, verification=check,
                                  issued=approval.issued_at, expires=approval.issued_at + 300,
                                  signature=approval.signature.hex(), envelope=event.signature.hex(),
                                  event=event.event_id, beneficiary=event.payment.beneficiary,
                                  amount=event.payment.amount_minor))

        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT transaction_id, amount_minor FROM settlements").fetchall()
            held = bool(db.execute("SELECT 1 FROM instructions WHERE conflict IS NOT NULL").fetchone())
            verified = None
            if rows:
                try:
                    verified = Ledger(db, verifier, policy, rules).verify_evidence(p.transaction_id) == p
                except Rejected:
                    verified = False
            return dict(case=case, policy=rules.version if rules else 0, payment=asdict(p), steps=steps, held=held, count=len(rows),
                        posted=sum(amount for _, amount in rows), reconciled=verified,
                        timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"))

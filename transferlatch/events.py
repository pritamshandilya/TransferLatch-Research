"""Signed, canonical wire format. Historical decoding has no ledger dependency."""
import json
from dataclasses import asdict, dataclass, replace
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .approvals import Approval, Verifier, sign
from .payment import Payment, Rejected

VERSION = "TransferLatch/approval/v1"


@dataclass(frozen=True)
class Event:
    event_id: str
    payment: Payment
    approval: Approval
    signature: bytes

    def encode(self, *, unsigned=False) -> bytes:
        body = dict(version=VERSION, event_id=self.event_id, payment=asdict(self.payment),
                    approval=dict(asdict(self.approval), signature=self.approval.signature.hex()))
        if not unsigned:
            body["signature"] = self.signature.hex()
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def issue(payment: Payment, role: str, name: str, key: Ed25519PrivateKey) -> Event:
    event = Event(str(uuid4()), payment, sign(payment, role, name, key), b"")
    return replace(event, signature=key.sign(event.encode(unsigned=True)))


def replay(raw: bytes, verifier: Verifier) -> Event:
    """Authenticate one archived record at issuance, without granting live authority."""
    try:
        data = json.loads(raw)
        uid = UUID(data["event_id"])
        if uid.version != 4 or str(uid) != data["event_id"]:
            raise Rejected("Invalid event ID")
        fields = data["approval"]
        fields["signature"] = bytes.fromhex(fields["signature"])
        a = Approval(**fields)
        event = Event(str(uid), Payment(**data["payment"]), a, bytes.fromhex(data["signature"]))
        if raw != event.encode() or type(a.issued_at) is not int or a.issued_at < 0:
            raise Rejected("Invalid schema or timestamp")
        key = verifier.verify_one(event.payment, a, a.issued_at)
        key.verify(event.signature, event.encode(unsigned=True))
        return event
    except Rejected:
        raise
    except (InvalidSignature, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Rejected("Malformed or unauthenticated event") from None


def replay_archive(path, verifier: Verifier):
    """Stream the persisted inbox in receipt order using a read-only connection."""
    import sqlite3
    from contextlib import closing
    from pathlib import Path

    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for raw, in db.execute("SELECT raw FROM live_events ORDER BY rowid"):
            yield replay(raw, verifier)

import json
import time
from dataclasses import asdict, dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .payment import Payment, Rejected


@dataclass(frozen=True)
class Approver:
    name: str
    key: Ed25519PublicKey


@dataclass(frozen=True)
class Approval:
    role: str
    name: str
    issued_at: int
    signature: bytes


def _payload(payment, role, name, issued_at):
    fields = ["TransferLatch/v1", asdict(payment), role, name, issued_at]
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()


def sign(payment: Payment, role: str, name: str, key: Ed25519PrivateKey) -> Approval:
    payment.validate()
    issued_at = int(time.time())
    signature = key.sign(_payload(payment, role, name, issued_at))
    return Approval(role, name, issued_at, signature)


class Verifier:
    def __init__(self, *, maker: Approver, checker: Approver):
        if not maker.name.strip() or not checker.name.strip():
            raise ValueError("Empty approver identity")
        if (maker.name.strip().casefold() == checker.name.strip().casefold()
                or maker.key.public_bytes_raw() == checker.key.public_bytes_raw()):
            raise ValueError("Distinct identities and keys required")
        self._trusted = {"maker": maker, "checker": checker}

    def identities(self):
        return {role: (a.name, a.key.public_bytes_raw().hex())
                for role, a in self._trusted.items()}

    def check_authority(self, key: Ed25519PublicKey):
        if any(key.public_bytes_raw() == a.key.public_bytes_raw() for a in self._trusted.values()):
            raise ValueError("Admission authority must have an independent key")

    def verify(self, payment: Payment, approvals: list[Approval]) -> int:
        now = int(time.time())
        self.verify_at(payment, approvals, now)
        return now

    def verify_at(self, payment: Payment, approvals: list[Approval], now: int):
        """Check historical evidence against independently trusted public keys."""
        payment.validate()
        if type(now) is not int or now < 0:
            raise Rejected("Invalid settlement time")
        approvals = tuple(approvals)
        if sorted(a.role for a in approvals) != ["checker", "maker"]:
            raise Rejected("Missing or repeated approval")
        for approval in approvals:
            self.verify_one(payment, approval, now)

    def verify_one(self, payment: Payment, approval: Approval, now: int) -> Ed25519PublicKey:
        payment.validate()
        signer = self._trusted.get(approval.role)
        if signer is None or approval.name != signer.name:
            raise Rejected("Unauthorised or repeated role")
        issued = approval.issued_at
        if type(issued) is not int or not 0 <= now - issued < 300:
            raise Rejected("Expired or future approval")
        if type(approval.signature) is not bytes:
            raise Rejected("Invalid signature encoding")
        message = _payload(payment, approval.role, approval.name, issued)
        try:
            signer.key.verify(approval.signature, message)
        except InvalidSignature:
            raise Rejected("Invalid signature") from None
        return signer.key

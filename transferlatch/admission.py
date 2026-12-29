"""Authority signatures and independent settlement-side account policy."""
import json
import time
from dataclasses import asdict, dataclass, replace

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .payment import Payment, Rejected


@dataclass(frozen=True)
class Admission:
    payment: Payment
    challenge: str
    debit: str
    credit: str
    issued: int
    expires: int
    signature: bytes

    def payload(self):
        fields = asdict(self)
        del fields["signature"]
        return json.dumps(["TransferLatch/admission/v1", fields],
                          sort_keys=True, separators=(",", ":")).encode()


def authorise(payment: Payment, challenge: str, key: Ed25519PrivateKey, ttl=300):
    """Called only by the independent authority after approving the instruction."""
    payment.validate()
    now = int(time.time())
    grant = Admission(payment, challenge, payment.payer, payment.beneficiary,
                      now, now + ttl, b"")
    return replace(grant, signature=key.sign(grant.payload()))


@dataclass(frozen=True)
class Policy:
    authority: Ed25519PublicKey
    routes: frozenset[tuple[str, str]]

    def verify(self, grant: Admission, now: int):
        if not isinstance(grant, Admission):
            raise Rejected("Signed admission required")
        p = grant.payment
        p.validate()
        if ((grant.debit, grant.credit) != (p.payer, p.beneficiary)
                or (p.payer, p.beneficiary) not in self.routes):
            raise Rejected("Unauthorised account route")
        if (type(grant.issued) is not int or type(grant.expires) is not int
                or not 0 <= grant.issued <= now < grant.expires <= grant.issued + 600):
            raise Rejected("Invalid admission window")
        if type(grant.challenge) is not str or len(grant.challenge) != 64:
            raise Rejected("Invalid challenge")
        try:
            self.authority.verify(grant.signature, grant.payload())
        except (InvalidSignature, TypeError):
            raise Rejected("Invalid authority signature") from None

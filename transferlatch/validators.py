"""Provider SDK and public, immutable settlement configuration."""

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, replace
from typing import Literal, Protocol
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .payment import Payment, Rejected

VERSION = "TransferLatch/validation/v1"
Outcome = Literal["pass", "deny", "unavailable", "review"]
MFA, BIOMETRIC, DEVICE, RISK = "mfa", "biometric", "device", "risk"


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(payment):
    return hashlib.sha256(canonical(asdict(payment))).hexdigest()


class Validator(Protocol):
    """Provider-side interface. Keep private credentials and sensor data local."""

    kind: str
    issuer: str

    def validate(self, payment: Payment, challenge: str) -> Outcome: ...


@dataclass(frozen=True)
class Evidence:
    version: str
    policy: int
    issuer: str
    kind: str
    transaction_id: str
    transaction_digest: str
    challenge: str
    issued: int
    expires: int
    outcome: Outcome
    signature: str

    def payload(self):
        fields = asdict(self)
        del fields["signature"]
        return canonical(fields)

    def encode(self):
        return canonical(asdict(self))


@dataclass(frozen=True)
class Rules:
    version: int
    # kind, issuer, hex public key, mandatory
    entries: tuple[tuple[str, str, str, bool], ...]

    def discover(self):
        return [dict(kind=k, issuer=i, mandatory=m) for k, i, _, m in self.entries]

    def check_keys(self, verifier, authority):
        seen = {authority.public_bytes_raw()}
        for _, _, key, _ in self.entries:
            raw = bytes.fromhex(key)
            verifier.check_authority(Ed25519PublicKey.from_public_bytes(raw))
            if raw in seen:
                raise ValueError("Independent validator keys required")
            seen.add(raw)

    def authenticate(self, raw: bytes) -> Evidence:
        """Read-only verification. Never submits or settles evidence."""
        try:
            e = Evidence(**json.loads(raw))
            if (
                e.version != VERSION
                or type(e.policy) is not int
                or e.policy != self.version
                or raw != e.encode()
                or e.outcome not in ("pass", "deny", "unavailable", "review")
                or type(e.issued) is not int
                or type(e.expires) is not int
                or not 0 <= e.issued < e.expires <= e.issued + 300
                or str(UUID(e.transaction_id, version=4)) != e.transaction_id
                or not re.fullmatch("[0-9a-f]{64}", e.challenge)
                or not re.fullmatch("[0-9a-f]{64}", e.transaction_digest)
                or not re.fullmatch("[0-9a-f]{128}", e.signature)
            ):
                raise ValueError
            key = next(
                key for k, i, key, _ in self.entries if (k, i) == (e.kind, e.issuer)
            )
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
                bytes.fromhex(e.signature), e.payload()
            )
            return e
        except (
            InvalidSignature,
            StopIteration,
            ValueError,
            TypeError,
            AttributeError,
            RecursionError,
            OverflowError,
        ):
            raise Rejected("Invalid validator evidence") from None


class Registry:
    """Operator-owned allowlist. Register public descriptors, never provider secrets."""

    def __init__(self, version: int):
        if type(version) is not int or not 0 < version < 2**63:
            raise ValueError("Policy version must be a positive integer")
        self.version = version
        self._entries = {}

    def register(
        self, provider: Validator, public_key: Ed25519PublicKey, *, mandatory=True
    ):
        kind, issuer = provider.kind, provider.issuer
        if (
            not all(re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", s) for s in (kind, issuer))
            or kind in self._entries
            or type(mandatory) is not bool
        ):
            raise ValueError("Invalid or duplicate validator")
        self._entries[kind] = (
            kind,
            issuer,
            public_key.public_bytes_raw().hex(),
            mandatory,
        )
        return self

    def freeze(self):
        if not self._entries:
            raise ValueError("Empty registry")
        return Rules(self.version, tuple(sorted(self._entries.values())))


def attest(
    provider: Validator,
    key: Ed25519PrivateKey,
    payment: Payment,
    challenge: str,
    version: int,
    ttl=120,
) -> Evidence:
    payment.validate()
    try:
        outcome = provider.validate(payment, challenge)
    except (TimeoutError, ConnectionError):
        outcome = "unavailable"
    if outcome not in ("pass", "deny", "review", "unavailable"):
        raise ValueError("Unknown outcome")
    now = int(time.time())
    e = Evidence(
        VERSION,
        version,
        provider.issuer,
        provider.kind,
        payment.transaction_id,
        digest(payment),
        challenge,
        now,
        now + ttl,
        outcome,
        "",
    )
    return replace(e, signature=key.sign(e.payload()).hex())

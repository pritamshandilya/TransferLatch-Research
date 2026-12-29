"""Synthetic categorical signals only. No real identity or location sources."""

from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .validators import Registry


@dataclass(frozen=True)
class Beneficiary:
    known: frozenset[str]
    kind = "beneficiary"
    issuer = "synthetic.directory"

    def validate(self, payment, challenge):
        return "pass" if payment.beneficiary in self.known else "deny"


@dataclass(frozen=True)
class Location:
    category: str
    kind = "location"
    issuer = "synthetic.location"

    def validate(self, payment, challenge):
        return {
            "familiar": "pass",
            "travel": "review",
            "suspicious": "deny",
            "unavailable": "unavailable",
        }[self.category]


@dataclass(frozen=True)
class Confirmation:
    confirmed: bool
    kind = "travel_confirmation"
    issuer = "synthetic.independent"

    def validate(self, payment, challenge):
        return "pass" if self.confirmed else "deny"


def profile(scenario, strict, beneficiary):
    """Trusted harness only. Create independent keys for each disposable policy."""
    category = (
        scenario if scenario in ("travel", "suspicious", "unavailable") else "familiar"
    )
    providers = [
        Beneficiary(frozenset() if scenario == "unknown" else frozenset({beneficiary})),
        Location(category),
    ]
    if scenario == "travel":
        providers.append(Confirmation(True))
    registry = Registry((2 if strict else 1) + (2 if scenario == "travel" else 0))
    signers = []
    for provider in providers:
        key = Ed25519PrivateKey.generate()
        required = provider.kind != "location" or (strict and category != "travel")
        registry.register(provider, key.public_key(), mandatory=required)
        signers.append((provider, key))
    return registry.freeze(), signers

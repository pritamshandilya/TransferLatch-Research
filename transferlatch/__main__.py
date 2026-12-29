from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .admission import Policy, authorise
from .approvals import Approver
from .events import issue
from .payment import Payment
from .service import settlement_service


def main():
    maker, checker, authority = (Ed25519PrivateKey.generate() for _ in range(3))
    policy = Policy(authority.public_key(), frozenset({("Demo buyer", "Demo shop")}))
    payment = Payment("Demo buyer", "Demo shop", 1250, "USD")
    with TemporaryDirectory() as folder, settlement_service(
        Path(folder) / "demo.sqlite3", Approver("Alex", maker.public_key()),
        Approver("Sam", checker.public_key()), policy, allow_no_validators=True,
    ) as client:
        grant = authorise(payment, client.challenge(payment), authority)
        client.admit(grant)
        first = issue(payment, "maker", "Alex", maker)
        second = issue(payment, "checker", "Sam", checker)
        for event in (first, second, second):
            print(payment.transaction_id, client.accept(event.encode()))


if __name__ == "__main__":
    main()

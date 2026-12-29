"""Independent synthetic provider and loopback API client. Run python -m examples.provider. Uses temporary keys and port 8787."""

import json
import secrets
import tempfile
from contextlib import closing
from dataclasses import asdict
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from transferlatch.admission import Policy, authorise
from transferlatch.api import server
from transferlatch.approvals import Approver
from transferlatch.events import issue
from transferlatch.payment import Payment
from transferlatch.service import settlement_service
from transferlatch.validators import Registry, attest


class SyntheticLimit:
    kind = "invoice_limit"
    issuer = "synthetic.treasury"

    def validate(self, payment, challenge):
        return "pass" if payment.amount_minor <= 50000 else "deny"


def main():
    maker, checker, authority, signer = (Ed25519PrivateKey.generate() for _ in range(4))
    provider = SyntheticLimit()
    rules = Registry(7).register(provider, signer.public_key(), mandatory=True).freeze()
    p = Payment("Example buyer", "Example supplier", 12300, "EUR")
    policy = Policy(authority.public_key(), frozenset({(p.payer, p.beneficiary)}))
    submit, inspect = secrets.token_hex(32), secrets.token_hex(32)
    access = {
        submit: {"challenges", "admissions", "evidence"},
        inspect: {"validators", "status", "audit"},
    }
    with (
        tempfile.TemporaryDirectory() as folder,
        settlement_service(
            Path(folder) / "demo.sqlite3",
            Approver("Maker", maker.public_key()),
            Approver("Checker", checker.public_key()),
            policy,
            rules,
        ) as client,
        server(client, access) as api,
    ):

        def call(path, body=None):
            token = submit if body else inspect
            with closing(HTTPConnection(*api.server_address, timeout=5)) as conn:
                conn.request(
                    "POST" if body else "GET",
                    "/v1/" + path,
                    body,
                    {
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/json",
                    },
                )
                response = conn.getresponse()
                if response.status >= 400:
                    raise RuntimeError(response.status)
                return json.load(response)

        Thread(target=api.serve_forever, daemon=True).start()
        try:
            print(call("validators"))
            nonce = call("challenges", json.dumps(asdict(p)))["challenge"]
            grant = authorise(p, nonce, authority)
            call(
                "admissions",
                json.dumps(dict(asdict(grant), signature=grant.signature.hex())),
            )
            for event in [
                attest(provider, signer, p, nonce, rules.version),
                issue(p, "maker", "Maker", maker),
                issue(p, "checker", "Checker", checker),
            ]:
                print(call("evidence", event.encode()))
            path = "transactions/" + p.transaction_id
            print(call(path))
            print("Reconciled", call(path + "/audit")["reconciled"])
        finally:
            api.shutdown()


if __name__ == "__main__":
    main()

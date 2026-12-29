"""Local research adapter. Only the operator can supply service configuration."""

import hmac
import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import UUID

from .admission import Admission
from .payment import Payment
from .validators import canonical


def server(client, credentials, port=8787):
    """Map independent high-entropy bearer tokens to service-wide operation scopes."""
    if not client.validators() or not any(
        v["mandatory"] for v in client.validators()["validators"]
    ):
        raise ValueError("REST requires a mandatory validator")
    grants = [
        (token.encode(), frozenset(scopes)) for token, scopes in credentials.items()
    ]
    if not grants or any(len(token) < 32 for token, _ in grants):
        raise ValueError("Use independent random bearer tokens of at least 32 bytes")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body):
            raw = canonical(body)
            self.send_response(status)
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def handle_api(self):
            auth = self.headers.get_all("Authorization", [])
            if len(auth) != 1 or not auth[0].startswith("Bearer "):
                return self.reply(401, {"error": "authentication required"})
            scopes = next(
                (s for t, s in grants if hmac.compare_digest(auth[0][7:].encode(), t)),
                None,
            )
            if scopes is None:
                return self.reply(401, {"error": "invalid token"})
            route = re.fullmatch(
                r"/v1/(challenges|admissions|evidence|validators|transactions)(?:/([a-f0-9-]+)(/audit)?)?",
                self.path,
            )
            if not route:
                return self.reply(404, {"error": "unknown route"})
            resource, tx, audit = route.groups()
            if (resource == "transactions") != bool(tx):
                return self.reply(404, {"error": "unknown route"})
            scope = ("audit" if audit else "status") if tx else resource
            if scope not in scopes:
                return self.reply(403, {"error": "forbidden"})
            read = scope in {"validators", "status", "audit"}
            if read != (self.command == "GET"):
                return self.reply(405, {"error": "method not allowed"})
            try:
                if scope == "validators":
                    return self.reply(200, client.validators())
                if tx:
                    if str(UUID(tx, version=4)) != tx:
                        raise ValueError
                    result = client.status(tx, bool(audit))
                    return self.reply(
                        200 if result else 404,
                        result or {"error": "unknown transaction"},
                    )
                size = int(self.headers["Content-Length"])
                if (
                    not 0 < size <= 16384
                    or self.headers.get_content_type() != "application/json"
                    or self.headers.get("Transfer-Encoding")
                ):
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError
                if scope == "challenges":
                    payment = Payment(**body)
                    payment.validate()
                    return self.reply(
                        201,
                        dict(
                            transaction_id=payment.transaction_id,
                            challenge=client.challenge(payment),
                        ),
                    )
                if scope == "admissions":
                    body["signature"] = bytes.fromhex(body["signature"])
                    body["payment"] = Payment(**body["payment"])
                    client.admit(Admission(**body))
                    return self.reply(201, {"result": "admitted"})
                result = client.accept(canonical(body))
                return self.reply(200, {"result": result})
            except (
                TypeError,
                ValueError,
                AttributeError,
                KeyError,
                RecursionError,
                OverflowError,
            ):
                return self.reply(400, {"error": "invalid or rejected request"})
            except (EOFError, OSError):
                return self.reply(503, {"error": "worker unavailable"})

        do_GET = do_POST = handle_api

    return HTTPServer(("127.0.0.1", port), Handler)

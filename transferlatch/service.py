"""Single-client simulation. Only the spawned worker opens the managed database."""
import json
import multiprocessing
import sqlite3
import threading
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .admission import Admission, Policy
from .approvals import Approver, Verifier
from .ledger import Ledger
from .live import LiveProcessor
from .payment import Payment, Rejected


def _dispatch(processor, request):
    op, data = request
    if op == "challenge":
        return processor.challenge(Payment(**data))
    if op == "admit":
        data["payment"] = Payment(**data["payment"])
        data["signature"] = bytes.fromhex(data["signature"])
        return processor.admit(Admission(**data))
    if op in ("status", "audit") and isinstance(data, str):
        return processor.status(data, op == "audit")
    if op == "validators":
        return {"version": processor.rules.version, "validators": processor.rules.discover()} if processor.rules else None
    if op == "event":
        return processor.accept(bytes.fromhex(data))
    raise Rejected("Unsupported operation")


def _worker(pipe, path, maker, checker, authority, routes, rules, allow_no_validators):
    def approver(pair):
        return Approver(pair[0], Ed25519PublicKey.from_public_bytes(pair[1]))

    verifier = Verifier(maker=approver(maker), checker=approver(checker))
    policy = Policy(Ed25519PublicKey.from_public_bytes(authority), routes)
    with pipe, closing(sqlite3.connect(path, timeout=1)) as db:
        db.execute("PRAGMA locking_mode=EXCLUSIVE")
        db.execute("BEGIN EXCLUSIVE")
        db.commit()
        try:
            processor = LiveProcessor(db, verifier, policy, rules, allow_no_validators=allow_no_validators)
        except Rejected as exc:
            pipe.send_bytes(b"rejected:" + str(exc).encode())
            return
        processor.recover()
        pipe.send_bytes(b"ready")
        while True:
            try:
                raw = pipe.recv_bytes()
            except EOFError:
                return
            try:
                result = _dispatch(processor, json.loads(raw))
                response = [True, result]
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                response = [False, "Invalid or unauthorised request"]
            pipe.send_bytes(json.dumps(response).encode())


class Client:
    """Only JSON messages cross the application boundary."""
    def __init__(self, pipe):
        self._pipe = pipe
        self._lock = threading.Lock()

    def _call(self, op, data):
        with self._lock:
            self._pipe.send_bytes(json.dumps([op, data]).encode())
            ok, result = json.loads(self._pipe.recv_bytes())
        if not ok:
            raise Rejected(result)
        return result

    def status(self, tx, audit=False):
        return self._call("audit" if audit else "status", tx)

    def validators(self):
        return self._call("validators", None)

    def challenge(self, payment):
        return self._call("challenge", asdict(payment))

    def admit(self, grant):
        if not isinstance(grant, Admission):
            raise Rejected("Signed admission required")
        return self._call("admit", dict(asdict(grant), signature=grant.signature.hex()))

    def accept(self, raw):
        if type(raw) is not bytes:
            return "rejected"
        return self._call("event", raw.hex())


@contextmanager
def settlement_service(path, maker: Approver, checker: Approver, policy: Policy, rules=None, *, allow_no_validators=False):
    """Trusted bootstrap. Give payment applications only the yielded client."""
    Verifier(maker=maker, checker=checker).check_authority(policy.authority)
    if rules:
        rules.check_keys(Verifier(maker=maker, checker=checker), policy.authority)
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    worker = ctx.Process(target=_worker, args=(
        child, path, (maker.name, maker.key.public_bytes_raw()),
        (checker.name, checker.key.public_bytes_raw()),
        policy.authority.public_bytes_raw(), policy.routes, rules, allow_no_validators,
    ))
    worker.start()
    child.close()
    try:
        state = parent.recv_bytes()
        if state.startswith(b"rejected:"):
            raise Rejected(state[9:].decode())
        if state != b"ready":
            raise RuntimeError("Settlement worker unavailable")
        yield Client(parent)
    finally:
        parent.close()
        worker.join()


def inspect_settlements(path, maker, checker, policy, rules=None):
    """Offline operator check. Never initialise schema or run recovery."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        verifier = Verifier(maker=maker, checker=checker)
        return Ledger(db, verifier, policy, rules, read_only=True).failures()

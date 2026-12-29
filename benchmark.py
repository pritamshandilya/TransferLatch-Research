"""Synthetic end-to-end security benchmark. See BENCHMARK.md."""
import argparse
import hashlib
import json
import math
import os
import platform
import random
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import ExitStack, closing
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from transferlatch.admission import Policy, authorise
from transferlatch.approvals import Approver, Verifier
from transferlatch.events import issue, replay
from transferlatch.ledger import Ledger
from transferlatch.payment import Payment, Rejected
from transferlatch.service import settlement_service
from transferlatch.synthetic import profile
from transferlatch.validators import attest
from transferlatch.transport import KafkaTransport, MemoryTransport

EXPECTED = {
    "valid": ["pending", "settled"],
    "missing": ["pending"],
    "forged": ["pending", "rejected"],
    "altered": ["pending", "rejected"],
    "expired": ["pending", "rejected"],
    "conflict": ["pending", "conflict", "conflict"],
    "duplicate": ["pending", "settled", "duplicate"],
    "archive": ["rejected", "rejected"],
    "recovery": ["pending", "pending", "settled"],
}


def workload(size, seed):
    rng = random.Random(seed)
    normal = list(EXPECTED)[:-1]
    for start in range(0, size, 1000):
        n = min(size - start, 1000)
        cases = ["recovery"] + [normal[i % len(normal)] for i in range(n - 1)]
        rng.shuffle(cases)
        for case in cases:
            yield case, Payment("buyer", "shop", rng.randint(1, 100000),
                                rng.choice(["USD", "EUR", "INR", "GBP"]),
                                str(UUID(int=rng.getrandbits(128), version=4)))


class LostAck(Exception):
    pass


class Interrupt:
    def __init__(self, client):
        self.client = client

    def accept(self, raw):
        result = self.client.accept(raw)
        raise LostAck(result)


def exercise(path, mode, cases, validators=False):
    rules, providers = profile("familiar", True, "shop") if validators else (None, [])
    maker, checker, authority, stranger = (Ed25519PrivateKey.generate() for _ in range(4))
    a, b = Approver("A", maker.public_key()), Approver("B", checker.public_key())
    verifier = Verifier(maker=a, checker=b)
    policy = Policy(authority.public_key(), frozenset({("buyer", "shop")}))
    topic = "tl-bench-" + uuid4().hex
    memory = MemoryTransport()
    rows = []
    with ExitStack() as stack:
        def connect():
            client = stack.enter_context(settlement_service(path, a, b, policy, rules, allow_no_validators=not validators))
            bus = memory if mode == "memory" else stack.enter_context(
                closing(KafkaTransport(topic, topic)))
            return client, bus

        client, bus = connect()
        start = time.perf_counter()
        for case, p in cases:
            before = time.perf_counter()
            if case != "archive":
                challenge = client.challenge(p)
                client.admit(authorise(p, challenge, authority))
                for provider, key in providers:
                    bus.publish(attest(provider, key, p, challenge, rules.version))
                    if bus.consume_one(client, 15000) != "pending":
                        raise RuntimeError("Validator delivery failed")
            first = issue(p, "maker", "A", maker)
            second = issue(p, "checker", "B", checker)
            events = [first, second]
            if case == "missing":
                events.pop()
            elif case == "forged":
                events[1] = issue(p, "checker", "B", stranger)
            elif case == "altered":
                events[1] = replace(second, payment=replace(p, amount_minor=p.amount_minor + 1))
            elif case == "expired":
                with patch("time.time", return_value=int(time.time()) - 301):
                    events[1] = issue(p, "checker", "B", checker)
            elif case == "conflict":
                changed = replace(p, amount_minor=p.amount_minor + 1)
                events.insert(1, issue(changed, "maker", "A", maker))
            elif case == "duplicate":
                events.append(second)
            elif case == "archive":
                events = [replay(e.encode(), verifier) for e in events]

            actual = []
            recovery_ms = None
            for index, event in enumerate(events):
                bus.publish(event)
                if case == "recovery" and index == 0:
                    try:
                        bus.consume_one(Interrupt(client), 15000)
                    except LostAck as exc:
                        actual.append(str(exc))
                    else:
                        raise RuntimeError("Interruption did not fire")
                    restart = time.perf_counter()
                    stack.close()
                    client, bus = connect()
                    actual.append(bus.consume_one(client, 15000))
                    recovery_ms = (time.perf_counter() - restart) * 1000
                else:
                    actual.append(bus.consume_one(client, 15000))
                if actual[-1] is None:
                    raise TimeoutError("No delivery")
            rows.append(dict(case=case, payment=asdict(p), expected=EXPECTED[case],
                             actual=actual, latency_ms=(time.perf_counter() - before) * 1000,
                             recovery_ms=recovery_ms))
        elapsed = time.perf_counter() - start
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        audit = reconcile(db, rows, verifier, policy, rules)
    return rows, elapsed, audit


def reconcile(db, rows, verifier, policy, rules=None):
    ledger = Ledger(db, verifier, policy, rules)
    counts = Counter(tx for tx, in db.execute("SELECT transaction_id FROM settlements"))
    total = sum(counts.values())
    duplicates = sum(n - 1 for n in counts.values())
    unauthorised = 0
    for row in rows:
        p = Payment(**row["payment"])
        count = counts.pop(p.transaction_id, 0)
        expected = int("settled" in row["expected"])
        verified = None
        if count:
            try:
                verified = ledger.verify_evidence(p.transaction_id) == p
            except Rejected:
                verified = False
            if not expected or not verified:
                unauthorised += count
        row.update(expected_settlements=expected, actual_settlements=count, verified=verified,
                   passed=(row["expected"] == row["actual"] and expected == count
                           and verified is not False))
    return dict(settlements=total, duplicate_settlements=duplicates,
                unauthorised_settlements=unauthorised + sum(counts.values()),
                unexpected_ids=dict(counts))


def percentiles(values):
    values = sorted(values)
    return {f"p{q}": round(values[math.ceil(len(values) * q / 100) - 1], 3)
            for q in (50, 95, 99)}


def environment(mode):
    def read(path):
        return Path(path).read_text().strip() if Path(path).exists() else "unknown"

    cpu = next((s.split(":")[-1].strip() for s in read("/proc/cpuinfo").splitlines()
                if s.startswith("model name")), platform.machine())
    return dict(platform=platform.platform(), cpu=cpu, logical_cpus=os.cpu_count(),
                cpu_max=read("/sys/fs/cgroup/cpu.max"), memory_max=read("/sys/fs/cgroup/memory.max"),
                python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                cryptography=version("cryptography"),
                kafka_python=version("kafka-python") if mode == "kafka" else None)


def run(size, seed, mode, output, validators=False):
    cases = list(workload(size, seed))
    digest = hashlib.sha256(json.dumps([(c, asdict(p)) for c, p in cases],
                                       sort_keys=True).encode()).hexdigest()
    with tempfile.TemporaryDirectory() as folder:
        rows, elapsed, audit = exercise(Path(folder).resolve() / "ledger.sqlite3", mode, cases, validators)
    recovery = [r for r in rows if r["case"] == "recovery"]
    summary = dict(schema=1, size=size, seed=seed, transport=mode, workload_sha256=digest,
                   environment=environment(mode), seconds=elapsed, transactions_per_second=size/elapsed,
                   latency_ms=percentiles(r["latency_ms"] for r in rows),
                   recoveries=len(recovery), recovered=sum(r["passed"] for r in recovery),
                   restart_ms=percentiles(r["recovery_ms"] for r in recovery),
                   mismatches=sum(not r["passed"] for r in rows), **audit)
    if validators:
        summary.update(mandatory=["beneficiary", "location"], policy=2, synthetic=True)
    output.mkdir(exist_ok=True, parents=True)
    name = output / (("validators-" if validators else "") + f"{mode}-{size}-{seed}")
    name.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n")
    with name.with_suffix(".jsonl").open("w") as stream:
        for row in rows:
            print(json.dumps(row), file=stream)
    lines = [f"# TransferLatch · {mode} · {size:,} instructions",
             f"Seed {seed} · workload `{digest}`",
             f"{size/elapsed:.2f} instructions/s over {elapsed:.3f} s. "
             f"Latency in ms {summary['latency_ms']}.",
             f"{audit['settlements']} settlements, {audit['unauthorised_settlements']} unauthorised, "
             f"{audit['duplicate_settlements']} duplicates. {summary['mismatches']} mismatches.",
             f"Recovered {summary['recovered']}/{len(recovery)}. Restart in ms {summary['restart_ms']}.",
             "| Scenario | Expected responses | Cases | Passed | Settled |\n|---|---|---:|---:|---:|"]
    for case, expected in EXPECTED.items():
        group = [r for r in rows if r["case"] == case]
        lines[-1] += (f"\n| {case} | {', '.join(expected)} | {len(group)} | "
                      f"{sum(r['passed'] for r in group)} | {sum(r['actual_settlements'] for r in group)} |")
    lines.append("## Environment\n\n```json\n" + json.dumps(summary["environment"], indent=2) + "\n```")
    if validators:
        lines.insert(1, "Synthetic policy 2 · mandatory beneficiary and location checks")
    name.with_suffix(".md").write_text("\n\n".join(lines) + "\n")
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, default=100, help="100, 1000, 10000, 100000 or larger")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--transport", choices=["memory", "kafka"], default="memory")
    parser.add_argument("--output", type=Path, default=Path("benchmark-results"))
    parser.add_argument("--validators", action="store_true")
    args = parser.parse_args()
    if args.size < 100:
        parser.error("minimum size is 100")
    result = run(args.size, args.seed, args.transport, args.output, args.validators)
    raise SystemExit(int(bool(result["mismatches"] or result["unexpected_ids"])))

# TransferLatch v0.1.0 Research Preview

An experimental, extensible transaction integrity and authorisation framework.

**Unreleased · Synthetic transactions only · Unsuitable for production deployment.**
No independent audit by professional security researchers has been conducted.

**Four tests reproduce unauthorised settlements.** A replaced trust record,
a restored database, an excessive signed amount and a dishonest required
validator each defeated a security assumption. A conflicting optional check
can freeze a payment. [Read the security coverage matrix](THREAT-MODEL.md).

TransferLatch explores a question for payment teams. If a payment application
is compromised, what evidence should a separate settlement service require
before recording a debit?

This Python prototype checks an independently signed instruction and two
approvals against the same payment. It records the result in a disposable
SQLite ledger. It has no balances, real customer accounts or banking connections.

[Security Lab](LAB.md) · [Benchmark results](BENCHMARK.md) · [Event processing](EVENTS.md) · [Roadmap](ROADMAP.md) · [Release review](RELEASE-REVIEW.md)

## Validator framework experiment

The framework supports independently signed validation evidence, operator-pinned
policies, a scoped loopback REST API and Kafka ingestion. The lab compares
required and advisory synthetic checks using fresh ledgers. See the
[developer guide and fresh benchmarks](VALIDATORS.md).

## Try it

**Without Python**, download [security-lab.html](security-lab.html) as a raw
file and open it in a browser with JavaScript enabled. Explore seven payment and six validator
scenarios, including an altered beneficiary, a forged grant and duplicate
delivery. The read-only replay shows previously observed results.

**For a fresh run**, use Python 3.12 in the repository root. These commands
use a POSIX shell.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m transferlatch
python -m unittest -v
python -m lab
```

The CLI should print `pending`, `settled` and `duplicate` for one transaction
ID. The default suite skips four broker tests. The live lab serves
[127.0.0.1:8765](http://127.0.0.1:8765/) until Ctrl+C. Keep it on loopback.
Each scenario generates new synthetic keys and a temporary ledger.

For [real local Kafka tests](EVENTS.md), use Docker Compose v2 and the
additional client dependency. Kafka is optional for the demo.

```sh
python -m pip install -r requirements-kafka.txt
docker compose up -d --wait --wait-timeout 180
RUN_KAFKA=1 python -m tools.test_with_kafka
docker compose down
```

Stop the Lab with Ctrl+C. Run `python -m examples.provider` in the
activated environment with port 8787 free. This [SDK example](examples/provider.py)
starts a temporary loopback API, registers a synthetic limit check, submits
evidence and prints `Reconciled True` before shutdown. See the
[OpenAPI contract](openapi.json) and [validator guide](VALIDATORS.md).

## How a payment moves

```text
App → challenge → independent authority → signed admission ───┐
Maker + checker → signed approvals ──┐                      │
Providers → signed checks ───────────┴→ local API or Kafka ──┤
                                                           ↓
Pinned keys, routes and rules → settlement worker → SQLite ledger
                                                      ↓
                                         read-only reconciliation
```

The diagram shows logical roles. Admission uses the local service or API.
Kafka carries evidence. Archived events have a separate read-only replay path.

| Stage | Who acts | What the service checks |
| --- | --- | --- |
| Request | Payment app | A UUID identifies the payer, beneficiary, currency and positive integer amount in minor units. The service issues a one-use challenge. |
| Admission | Independent authority | An Ed25519 signature binds the instruction, challenge, permitted debit and credit accounts, issue time and expiry. Local policy also checks the account pair. |
| Approval | Maker and checker | Two distinct configured identities and keys sign the exact payment, role, name and timestamp. A signed event envelope binds a version and event ID. |
| Delivery | Local client, memory queue or Kafka | The worker persists authenticated live evidence and can resume after restart. Either approver may arrive first. |
| Settlement | Separate Python worker | Under the SQLite write lock, the ledger checks the grant, approvals, expiry and conflict state. It commits the settlement and approval evidence together. |
| Reconciliation | Offline reviewer | Given the original trusted keys and account policy, the reviewer verifies the stored evidence at the recorded settlement time. |

The service API exposes challenge requests, signed admission and event
submission. The client has no direct settlement command. See
[the demo](transferlatch/__main__.py) and [service tests](test_admission.py).

### Security properties and their limits

- A challenge lasts 300 seconds. Grants default to 300 seconds and cannot
  exceed 600. Approvals must be less than 300 seconds old. Expiry is checked
  again immediately before commit. Disk flush may finish later.
- A missing approval leaves a payment pending. Authenticated conflicting
  evidence for an admitted, unsettled payment creates a persistent hold.
  Resolution requires a new ID and fresh authorisation. A late conflict
  cannot undo a settlement.
- The unique transaction ID prevents a second settlement in one intact
  ledger. Kafka offsets and SQLite commit separately. A new ID, a second
  ledger or a restored snapshot can defeat business-level deduplication.
- Archive replay is read-only. Republished evidence cannot open an
  instruction. Fresh matching evidence for an active instruction can still
  be processed on the live path.
- Stop the worker before offline review. For a managed ledger, use
  `Ledger(db, verifier, policy, rules).verify_evidence(transaction_id)`. Standalone
  legacy fixtures check only the two approvals. The settlement time is
  unsigned. Reconciliation cannot detect all timestamp changes, deleted
  history or database rollback.

**Startup safety.** A new managed ledger requires a mandatory validator by
default. Only the original demo workflow explicitly sets
`allow_no_validators=True` with no rules. Pinning detects configuration drift
and startup-only changes. Anyone who can also edit the database can replace
the pin. Older ledgers lack a compatible snapshot and cannot start. Preserve
them for review and use a fresh disposable database for this preview.
Startup verifies every settlement before recovery. If any fail, stop and
[inspect the ledger offline](VALIDATORS.md#offline-inspection).

**Trust assumptions.** The launcher controls all private test keys. The
worker trusts its clock, host, keys, policy and database. A signature shows
key use and does not prove human intent or encrypt payment details. Process
separation and SQLite locking do not provide separate OS identities. The
local Kafka broker uses plaintext and has no authentication. There is no
production key management, identity proofing, external audit anchor, funds
check, regulatory validation or bank integration. See [SECURITY.md](SECURITY.md).

**Proposed only.** Mobile MFA, biometric verification, device-bound keys and
location-bound evidence are research ideas. No module collects or verifies
these signals. See [ROADMAP.md](ROADMAP.md).

## Measured benchmark results

One seeded run per transport and size. Throughput counts all instructions,
including blocked attempts. These are the [stored measurements](measurements/)
on the earlier v0.3 development baseline with Kafka 3.9.1 and kafka-python
2.2.15 for broker runs. The full series has not been repeated on the preview dependencies.

| Instructions | Memory per second | Memory p95 | Kafka per second | Kafka p95 |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 123.45 | 10.619 ms | 31.87 | 33.236 ms |
| 1,000 | 158.25 | 11.075 ms | 75.90 | 19.398 ms |
| 10,000 | 179.15 | 9.374 ms | 80.86 | 19.572 ms |

The 22,200 attempts represent 11,100 instructions, each run on two transports.
All 5,574 recorded settlements reconciled, with
zero observed unauthorised or duplicate settlements and 24 successful
recoveries in 24 simulated interruptions. The single-client results do
not establish a fraud rate or production capacity. Larger profiles are
available but unmeasured. [Methodology and reproduction](BENCHMARK.md).

## Project status and licence

The proposed first release number is v0.1.0. Earlier v0.1, v0.2 and v0.3
labels describe internal milestones. See [CHANGELOG.md](CHANGELOG.md).

Git history dates the prototype and preview work to 28–29 December 2026
(author dates). AI tools assisted development and review. Codex inspected
the development changes, prepared documentation and CI changes and ran release checks.
This work does not constitute an independent audit.

Copyright 2026 Pritam Dutta. Licensed under the [Apache License 2.0](LICENSE).
See [NOTICE](NOTICE) for attribution.
Read [CONTRIBUTING.md](CONTRIBUTING.md) before proposing changes.

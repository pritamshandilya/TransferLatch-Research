# Independent validators

Run `python -m examples.provider` from the repository root after installing
the core requirements. The example registers an independent synthetic invoice
limit provider, starts a temporary loopback API, submits an admission and three
signed records, then reads the reconciled audit. [SDK example](examples/provider.py)

## Register a provider

Implement the `Validator` protocol with a stable `kind`, an `issuer`, and
`validate(payment, challenge)`. Return `pass`, `deny`, `review` or
`unavailable`. The signing helper maps timeouts and connection errors to
`unavailable`. Providers keep their private keys. The operator verifies the
provider's identity out of band, registers its public key with
`Registry(version).register(provider, public_key, mandatory=True)` and
passes the frozen rules to `settlement_service`. The worker receives
public descriptors. Provider code runs outside the worker.

MFA, biometric assertions, device attestation and third-party risk engines
can implement this same protocol under the `mfa`, `biometric`, `device` and
`risk` kinds. Only a coarse verdict crosses the interface. Keep raw OTPs,
biometric templates, precise location, sensor inputs and provider
credentials outside evidence and logs. These integrations remain proposed.

## Signed evidence and policy

`attest` signs canonical UTF-8 JSON sorted by key, with compact separators
and ASCII escapes, using Ed25519. The signature field is excluded from the
signed bytes. The envelope carries the protocol version, policy version,
issuer, validator type, UUID, SHA-256 hex digest of the canonical payment,
admission challenge, issue time, expiry and verdict. Times use integer UTC
epoch seconds, signatures use lowercase hex, and evidence lasts at most
300 seconds. Use the exact admitted payment and challenge. Retries should
reuse the original signed bytes. [OpenAPI contract](openapi.json)

The managed ledger pins maker and checker names and public keys, admission
public key, sorted account routes, validator policy version, types, issuers,
keys, mandatory flags and the no-validator choice. Pinning detects drift and
changes made only at startup. An operator able to edit both the database and
startup configuration can replace the snapshot. It has no independent signature.

Both `settlement_service` and `LiveProcessor` require a mandatory validator.
For original workflow simulations only, omit rules and explicitly supply
`allow_no_validators=True`. Optional-only rules are rejected. Clients cannot
toggle this setting. The REST API always needs a mandatory validator.

Use a fresh ledger for a different policy version. Policy changes for existing
ledgers, key rotation and migration of pending instructions are outside
this preview. Standalone legacy ledgers support the original workflow.
A configured ledger rejects attempts to omit its rules, change its rules or
settle through the standalone interface. Only trusted operators control
bootstrap and storage. The API requires at least one mandatory validator.

The worker authenticates evidence before recording it. A trusted issuer that
submits a different assertion for an occupied slot or signs a conflicting
transaction digest for the same challenge creates a durable hold. A hold
requires a new transaction ID. Every mandatory validator needs a fresh
`pass`. Optional signals appear in audit and their verdicts do not gate
settlement. Authentic conflicting assertions can still hold an optional slot.
A challenge and policy mismatch, malformed message or unauthorised signer
cannot create a hold. The ledger rechecks under the write lock and immediately
before commit. Restart recovery uses the same path.

Authenticating archived evidence or retrieving audit is read-only. An exact
redelivery to live ingestion may finish work for a still-active instruction.
The ledger counts the resulting settlement once. Historical reconciliation
checks mandatory assertions against the pinned policy at recorded settlement
time.

## Local API and Kafka

Use scoped bearer credentials created by an operator. POST a payment to
`/v1/challenges`, obtain an independently signed authority grant, then
POST it to `/v1/admissions`. Submit validator assertions and existing maker
and checker envelopes to `/v1/evidence` or via Kafka. Look up
`/v1/transactions/{id}`, its `/audit` subresource, and `/v1/validators`
using separately scoped read credentials. A successful HTTP response on
evidence ingestion can carry a rejected or pending settlement decision.
For example, given a local running operator instance and an authorised
discovery token in the environment:

```sh
curl --header "Authorization: Bearer ${TL_DISCOVERY_TOKEN}" http://127.0.0.1:8787/v1/validators
```

The research server binds to 127.0.0.1 and has service-wide operation scopes.
Use a separate instance per trust domain. Production would need transport
encryption, per-transaction access controls, credential rotation, broker
ACLs, rate limits and stronger tenant and host isolation. The prototype trusts
the host, clock, pinned keys and intact ledger. An authorised provider can
lie or intentionally block transactions. A finite ledger cannot anticipate
future conflicts. Kafka acknowledgements and SQLite commits remain separate.

## Security Lab

Run `python -m lab` and choose one of the six synthetic validator scenarios.
Compare mandatory location clearance with advisory location using disposable
policies. Both require the beneficiary check. The travel example requires a
separate confirmation signer under either policy. Location is a supplementary
risk signal. The offline HTML uses recorded traces, including both profiles,
with network access blocked. [Lab guide](LAB.md)

## Validator measurements

Run `python benchmark.py --validators --size 100` for the memory transport.
Start the local broker and add `--transport kafka` for the broker run. These
runs add mandatory synthetic beneficiary and familiar-location assertions to
the original seed-42 workload. They measure the passing validator path with
the existing payment fault cases. Provider failure and adversarial validator
outcomes are covered in the test suite. Historical numbers remain in
[BENCHMARK.md](BENCHMARK.md). Stored JSON, JSONL and Markdown reports are in
[validator-measurements](validator-measurements/).

| Transport | Instructions | Instructions/s | p95 ms | Settlements |
| --- | ---: | ---: | ---: | ---: |
| Memory | 100 | 63.85 | 21.829 | 26 |
| Memory | 1,000 | 69.65 | 30.050 | 251 |
| Kafka | 100 | 16.68 | 89.205 | 26 |
| Kafka | 1,000 | 16.75 | 115.387 | 251 |

All four runs matched expectations, with zero unauthorised or duplicate
settlements and one successful recovery each. They use one synchronous
client and synthetic data. Each JSON report records its environment.

## Offline inspection

Stop the worker and supply the original trusted public configuration.

```python
from transferlatch.service import inspect_settlements

failed_ids = inspect_settlements(path, maker, checker, policy, rules)
```

Use `rules=None` for an explicitly validator-free ledger. The check opens
SQLite in read-only mode, returns failed transaction IDs in sorted order
and never performs recovery. An empty list means every existing settlement
verified, including the case of no rows. It cannot detect erased transactions.
A wrong trust configuration can also cause verification failures.

The worker checks all existing settlements before recovery and refuses
startup on any failure. A visible settlement without verifiable supporting
evidence has state `unreconciled`. Inspect the original file offline after
a refusal. No automatic repair, re-pinning or migration is provided.
Previously managed ledgers with missing or old snapshots are incompatible.
Preserve original files and keys for investigation. Never reset a live ledger
to clear a hold or recover a missing snapshot.

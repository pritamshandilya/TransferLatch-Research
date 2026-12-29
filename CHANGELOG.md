# Changelog

## v0.1.0 — Unreleased research preview

First proposed release. Earlier milestone numbers in the source history
identify experiments and do not represent published semantic versions.

### Included from development milestones

- Added transaction-bound maker and checker signatures, SQLite
  settlement, duplicate prevention and approval evidence.
- Added signed event envelopes, Kafka and memory delivery, persisted
  conflict holds, recovery and read-only historical replay.
- Added a separate admission key, single-use challenges, account
  permissions and the isolated mock settlement worker.
- Added seeded benchmarks, measured reports and reconciliation
  of admission alongside both approvals.
- Added the localhost Security Lab and a standalone recorded replay.

### Preview preparation

- Added contributor and security guidance, roadmap, licence proposal,
  release review, regression and Kafka CI, and local static-site staging.
- Updated the optional Kafka Python client from 2.2.15 to 2.3.2.
- Pinned the optional Compose broker to Kafka 4.2.2 by digest with a new development volume. Historical broker data stays in the old volume.
- The snapshot includes Apache License 2.0 and attribution to Pritam Dutta.
- Added registered validator evidence, two policy profiles, a local
  scoped API, a provider example and separate validator measurements.
- The trust update pins managed trust, requires explicit validator-free operation,
  reconciles on startup and provides offline inspection. Incompatible
  snapshots block startup. Preserve old databases for review.
- Refreshed recorded scenarios, documented four reproduced breaches and
  configured CI for pushes and pull requests targeting `main`.

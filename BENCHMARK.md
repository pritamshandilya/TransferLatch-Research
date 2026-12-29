# TransferLatch Security Benchmark Suite

This suite drives the v0.3 settlement worker with synthetic instructions.
It measures end-to-end behaviour of a single synchronous client on one machine.
Only the local Kafka adapter uses a network socket. No banking systems or
external brokers participate.

## Reproduce

From the repository root with Python 3.12 and the README environment, run

```sh
python -m unittest
python benchmark.py --size 100 --seed 42 --output benchmark-results
python benchmark.py --size 1000
python benchmark.py --size 10000
python benchmark.py --size 100000
```

For real Kafka, use the local Compose broker and the Kafka client dependency
from EVENTS.md. With the image and dependencies already installed, run

```sh
docker compose up -d --pull never --wait
RUN_KAFKA=1 python -m unittest
python benchmark.py --transport kafka --size 100 --seed 42
python benchmark.py --transport kafka --size 1000 --seed 42
python benchmark.py --transport kafka --size 10000 --seed 42
docker compose down
```

Both modes accept any integer size from 100 upward. Larger runs use more
disk and RAM. Workload and results stay in memory until reconciliation.
Each Kafka run uses a fresh local topic and consumer group. Compose retains
topic data in its volume. Each benchmark uses a temporary SQLite file.
Use a different output directory to retain multiple runs with the same arguments.

## Workload and expected outcomes

Python's seeded random generator chooses UUIDv4 transaction IDs, integer
amounts, currencies and a shuffled scenario order. Each block of up to 1,000
contains one interrupted delivery. Other slots cycle through the eight
remaining scenarios before shuffling. The SHA-256 workload fingerprint covers
the ordered scenario labels and all payment fields. Compare fingerprints
across transports. Each run uses fresh synthetic Ed25519 keys, service nonces,
event IDs and wall-clock timestamps. Signed bytes and timings vary by design.

| Case | Input | Expected result |
|---|---|---|
| valid | Signed admission and two approvals | One settlement |
| missing | Maker alone | Pending, no settlement |
| forged | Checker signed by an untrusted key | Rejected |
| altered | Amount modified after signing checker event | Rejected |
| expired | Checker genuinely signed with issue time 301 seconds in the past | Rejected, also predates admission |
| conflict | Second authenticated maker event with a different amount followed by matching checker | Durable hold, no settlement |
| duplicate | Exact checker event delivered twice | One settlement and duplicate response |
| archive | Two signed records passed through historical replay then republished without live admission | Both rejected |
| recovery | Interrupt receipt after maker processing but before acknowledgement, restart and redeliver, then submit checker | Pending twice, one settlement |

The interruption raises a local exception after the worker persists the
first event. The worker is closed and reopened on the same file. Kafka
recreates the consumer with its previous group. The memory queue survives
in the parent process. This simulates a lost acknowledgement and tests
restart recovery. It does not simulate power loss or broker failure.

## Measurement and reconciliation

The monotonic clock starts after initial service and adapter construction.
It includes challenge registration, signing, IPC, publishing, polling,
processing, database commits, consumer acknowledgements, first-use Kafka
setup and injected restarts. It excludes workload creation, initial key
generation, final shutdown, offline audit and export. Throughput counts
input instructions per second, including unsuccessful attempts. Latency
runs from instruction start to its final response, with nearest-rank p50,
p95 and p99 over all cases. Restart latency measures reopening through the
redelivery response. Small samples and first-use costs can dominate tails.

The worker releases its lock before reconciliation opens SQLite read-only.
For each settlement, one snapshot verifies the maker, checker and authority
against the historical policy at recorded settlement time. It checks the
challenge, account route, admitted details, timing, hold state and original
workload payment. Authority and approval signatures do not attest the
settlement timestamp or protect against complete ledger rollback.
Standalone legacy fixtures retain approval-only verification.

An unauthorised settlement is an unexpected transaction, a settlement in
a non-paying scenario or one failing reconciliation. Duplicate settlements
count extra durable rows per ID. Repeated success responses also fail the
expected sequence check. Missing expected rows, bad responses and audit
failures produce mismatches. Unknown ledger IDs are reported separately.
The command exits nonzero on mismatches or unknown IDs. Infrastructure
errors abort a run. No partial measurement is presented as completed.

Outputs use the transport, size and seed as the filename stem. JSON holds
metrics and runtime metadata, JSONL holds expected and actual responses,
payment, timings, row counts and verification per instruction, and Markdown
summarises scenarios. The database and ephemeral keys are discarded. The
reports provide observations rather than a portable cryptographic proof.

The tables below are historical. See [validator-enabled measurements](VALIDATORS.md#fresh-measurements) for the new runs.

## Measured runs

One sequential run per combination, seed 42, based on merged v0.3
(`2197e41`). The cloud machine reported AMD EPYC 9V74, five visible logical
CPUs with a four-CPU cgroup quota, 32 GiB memory limit, Linux x86-64,
Python 3.12.14, SQLite 3.53.1 and cryptography 50.0.0. The local Compose
broker was Apache Kafka 3.9.1 with kafka-python 2.2.15. The memory runs
used the FIFO only, with the broker idle. No parallel load generator or
warm-up pass was used. The 100,000 profile and larger runs were not measured.

| Transport | Instructions | Settled | Instructions/s | p50 ms | p95 ms | p99 ms | Recovered |
|---|---:|---:|---:|---:|---:|---:|---:|
| [kafka](measurements/kafka-100-42.md) | 100 | 26 | 31.87 | 15.975 | 33.236 | 638.732 | 1/1 |
| [memory](measurements/memory-100-42.md) | 100 | 26 | 123.45 | 5.379 | 10.619 | 16.453 | 1/1 |
| [kafka](measurements/kafka-1000-42.md) | 1,000 | 251 | 75.90 | 11.061 | 19.398 | 25.355 | 1/1 |
| [memory](measurements/memory-1000-42.md) | 1,000 | 251 | 158.25 | 5.433 | 11.075 | 16.450 | 1/1 |
| [kafka](measurements/kafka-10000-42.md) | 10,000 | 2,510 | 80.86 | 10.719 | 19.572 | 28.629 | 10/10 |
| [memory](measurements/memory-10000-42.md) | 10,000 | 2,510 | 179.15 | 4.865 | 9.374 | 13.326 | 10/10 |

All six runs recorded zero mismatches, zero unauthorised settlements and
zero duplicate settlements. The 22,200 attempts represent 11,100 instructions,
each run on two transports. All 5,574 settlement rows passed reconciliation.
All 24 interrupted deliveries recovered. The 100-case Kafka p99 includes a
large tail observation. These single runs include restart and first-use costs
and cannot establish sustained capacity, a failure probability or production
security. The benchmark uses a trusted launcher, synthetic keys and plaintext
local Kafka. See the README for the mock service trust assumptions.

[Measured artefacts](measurements/) contain the JSON summaries, individual
Markdown reports and gzip-compressed JSONL transaction traces. For example,
run `gzip -dc measurements/kafka-100-42.jsonl.gz | head` to inspect records.

## What changed after the historical runs

The original 22,200 attempts repeat 11,100 instructions over two transports.
The zero unauthorised and duplicate counts apply only to those workloads.
The [validator runs](VALIDATORS.md#validator-measurements) added passing
synthetic checks. Neither series tested the [four reproduced breaches](THREAT-MODEL.md).
Regression tests assert behaviour and provide no capacity estimate.

The original development measurements recorded the following
single observations for the trust implementation at
`829c7a8033e3ce2b957f01edaac660473e904913` using `python -m tools.startup_timing`.

| Existing settlements | Launch to ready |
|---:|---:|
|100|0.288 s|
|1,000|1.354 s|
|10,000|14.072 s|

The worker scans every settlement before recovery. Longer histories can
delay availability after restart. Times include launch and recovery, so
they do not isolate scan overhead. Linux, Python 3.12.14, Xeon Platinum
8573C VM, growing SQLite fixture with mandatory beneficiary checks.
Generation excluded, synchronous writes disabled only for fixture creation,
default worker durability, uncontrolled cache and contention. No fresh
throughput series was run for release preparation.

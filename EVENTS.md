# TransferLatch signed events

Use synthetic data only. Python 3.12 and Docker Compose v2 were used locally.

## Run the checks

From the repository root in the README virtual environment, run

```sh
python -m unittest -v
python -m pip install -r requirements-kafka.txt
docker compose up -d --wait
RUN_KAFKA=1 python -m tools.test_with_kafka
docker compose down
```

The first run skips Kafka. The second adds four real broker tests with fresh topics
and groups covering consumer restart, archive injection, conflict holds, validator delivery and the settlement service.
Compose runs one Apache Kafka 4.2.2 KRaft node on localhost port 9092.
A short-lived container sets ownership on its new named kafka42 volume. The volume
is separate from the legacy 3.9.1 volume. No old state is migrated. It
persists across shutdowns, including test topics. Topic auto-creation is
required. The plaintext broker has no authentication or redundancy.

## Live processing

0. Start the [settlement service](README.md#how-a-payment-moves).
   Request `client.challenge(payment)` for a fresh transaction ID. Have the
   independent authority sign that challenge and payment. Present the
   resulting grant through `client.admit(grant)` before publishing approvals.
1. Call `events.issue(payment, role, name, private_key)` separately for the
   maker and checker. Each event carries the full payment and existing
   Ed25519 approval. The approval's Unix timestamp in seconds also serves as
   the event timestamp. A second signature by the same key covers the
   version (TransferLatch/approval/v1), random UUIDv4 event ID, payment,
   role, name, timestamp and inner signature. The wire format is compact
   sorted ASCII JSON with lowercase hex signatures. Unknown versions,
   noncanonical encodings and extra fields fail verification.
2. Use `MemoryTransport()` for a volatile FIFO or
   `KafkaTransport("tl-live-v1", "tl-settler-v1")` for local Kafka.
   Call `publish(event)` for each approval. Kafka keys by transaction ID.
   Synchronous publishing waits for broker acknowledgement. Retry an
   uncertain send with the original event. There is no producer outbox.
3. The worker runs live recovery before accepting requests. Call
   `transport.consume_one(client)` repeatedly. Close Kafka with `close()`
   and exit the settlement service context to release SQLite. See
   [the Kafka service test](test_admission.py) in test_kafka_through_service.
4. Both signatures and the canonical schema are checked before any state
   change. Unadmitted events are discarded. An authenticated payment mismatch,
   different envelope for an occupied role, or reused event ID with different
   bytes permanently holds the incoming instruction. The first conflicting
   envelope is stored in instructions.conflict. This conservative rule includes
   signed conflicts outside the freshness window. Retry the exact original
   bytes to avoid a hold. Malformed or unauthenticated input cannot set one.
   Either role may arrive first. Missing approvals remain pending.
   Once settled, late authenticated events return duplicate without changing
   history. A hold, expired instruction or legacy inbox without admission
   requires a new ID, independent admission and two new approvals.
5. A complete pair goes through the original ledger, including its final
   freshness check and atomic settlement plus approval writes. Exact
   redelivery retries incomplete work. The unique settlement ID prevents
   another debit in the same database. Startup recovery rechecks complete
   unsettled admitted pairs without holds. The ledger checks the exact payment,
   hold and validity window under the settlement write lock and checks expiry
   again before commit. A conflict committed first wins. A later conflict
   cannot undo settlement. The direct v0.1 ledger supports standalone payments
   without instructions and enforces existing holds. Keep that trusted API
   inaccessible to event producers.

A poll returns None on timeout. Kafka commits offsets after pending,
settled, duplicate, conflict or rejected outcomes. Invalid messages are
discarded without a dead-letter queue. Log these outcomes in the caller.
On processing or commit errors, close and recreate the adapter with the
same group and database. Kafka and SQLite have separate commits. Delivery
is at least once, with idempotency scoped to one durable ledger.

## Historical replay and trust boundaries

Use `events.replay(raw, verifier)` on exported bytes or iterate
`events.replay_archive(path, verifier)` for a read-only SQLite snapshot
in receipt order. Neither path has a settlement callback or populates live
state. Replay authenticates records at their claimed issuance time. It
does not establish timeliness, completeness or settlement. Use
`Ledger.verify_evidence` for the recorded settlement. Never route archives
to the live topic or use live recovery for audit. Republication alone cannot open an instruction.
A still-fresh pair for an exact active instruction can be redelivered for
crash recovery. Approval timestamps must fall at or after admission and before
expiry. Unix seconds cannot distinguish ordering within the same second.
Generate new random transaction IDs locally and never recycle archive IDs.
A compromised authorised signer could deliberately trigger a permanent hold.
There is no online hold release or retroactive detection of conflicts that
older versions discarded.

Treat transport bytes, ordering and delivery as untrusted. Trust the local
process, clock, database, routing and external key registry as described
in the README. Signatures do not prevent disclosure, deletion or denial of
service. Keep the same trusted public keys across restarts. There is no
key rotation, inbox pruning, automatic conflict resolution or protection
against restoring an older database. Run one synchronous consumer against
one local ledger. Separate database copies cannot enforce global uniqueness.
The in-memory transport loses queued messages on restart. No real funds move.

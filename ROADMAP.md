# Development roadmap

These are research priorities without committed delivery dates.

## Implemented baseline

The preview combines signed admission, maker and checker approvals, a
simulated ledger, Kafka and memory transports, persistent holds, restart
recovery, historical checks, benchmarks and the browser lab. Account route
matching does not establish the real-world identity of a beneficiary.

## Next research questions

1. **Key lifecycle and custody.** Can independent issuers rotate or revoke
   keys while retaining verifiable historical policy? Test revocation,
   compromised signers and cross-process access controls.
2. **Recovery and audit.** Evaluate rollback detection, external timestamp
   anchoring, independently retained receipts and conflicting evidence
   after recovery. Demonstrate detection with synthetic fault injection.
3. **Messaging and scale.** Investigate authenticated encrypted brokers,
   retention, producer outbox, bounded retries and quarantine. Measure
   concurrent clients and larger workloads before making capacity claims.

## Proposed evidence modules only

| Proposal | Research question before implementation |
| --- | --- |
| Mobile MFA | Can a separate device confirm the actual amount and beneficiary and resist approval fatigue? |
| Biometrics | Can local user verification be attested without collecting biometric templates? |
| Device-bound evidence | How should enrolment, hardware-backed keys, device loss and revocation work? |
| Location-bound evidence | Can coarse, consent-based context help without tracking users or excluding travellers? |

None of these modules is implemented. Any experiment needs a privacy and
accessibility review, synthetic fixtures, explicit fallback behaviour and
tests for missing, spoofed and stale evidence. Context signals must not
silently replace independent transaction authorisation.

The baseline also includes validator registration, scoped loopback REST,
startup configuration checks and a scan of recorded settlements.
[Proposed governance](THREAT-MODEL.md#proposed-governance) covers independent
enrolment, signed policy, lifecycle and protected restore checkpoints.
Independent confirmation of payer intent and safe recovery from optional
conflicts remain research questions.

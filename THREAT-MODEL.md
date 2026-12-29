# TransferLatch threat model and security coverage

The protected decision is whether one synthetic instruction can create a
debit in one intact managed ledger. A client can lie, delay or repeat evidence.
A trusted party can sign a lie. The **host operator is the final root of
trust** because the operator chooses the executable, initial keys, routes,
clock and storage. A compromised operator can replace checks and their
evidence. Successful reconciliation then provides no independent assurance.

## Security coverage matrix

A passing **KNOWN BREACH** test proves that an unauthorised simulated payment
settled and reconciled. These are separate experiments from the benchmarks.
Tests below are in [test_trust.py](test_trust.py) unless otherwise marked.

|Outcome|What happened in the fixture|Evidence|
|---|---|---|
|**KNOWN BREACH**|Changing the stored pin and startup maker key together admitted a replacement signer. One settlement.|test_KNOWN_BREACH_joint_edit|
|**KNOWN BREACH**|After restoring a pre-settlement snapshot, identical evidence settled again. One debit in each timeline.|test_KNOWN_BREACH_restore|
|**KNOWN BREACH**|Genuine signatures covered €10,000 instead of the intended €1. The larger payment settled.|test_KNOWN_BREACH_excess|
|**KNOWN BREACH**|A required provider signed a pass for a beneficiary its original rule denied. One settlement.|test_KNOWN_BREACH_dishonest|
|**AVAILABILITY RISK**|Conflicting signed optional location results persisted as a hold across restart with zero settlements.|test_AVAILABILITY_RISK_optional_conflict|
|**PREVENTED**|Startup refused isolated configuration drift. A change during settlement prevented commit.|test_PREVENTED_drift, test_PREVENTED_in_transaction_change|
|**PREVENTED**|A forged grant failed. A duplicate after restart produced no second debit.|test_admission.py test_forged_and_unsigned, test_transferlatch.py test_duplicate_after_restart|
|**DETECTED**|A planted settlement or missing approval stopped startup. The original tampering had already occurred.|test_PREVENTED_orphan, test_PREVENTED_missing_evidence|
|**NOT IMPLEMENTED**|Independent payer confirmation, protected rollback anchor, governed key lifecycle and external posting.|Design gaps below. No prevention claim.|

An attacker able to plant one unreconciled row can deny service to everyone
on the ledger. Startup refusal protects subsequent processing but cannot
repair history. Preserve the database and [inspect offline](VALIDATORS.md#offline-inspection).
A required provider outage also blocks the affected payment until valid
evidence is available within its time window. See test_synthetic_profiles.
Clean restart controls test_PREVENTED_false_alarm and test_PREVENTED_false_mismatch
are positive checks, not blocked attacks.

## Component review

Paths start in transferlatch/. Test modules are at repository root. The last
column lists only proposals. An adjacent test at an absent boundary exercises
the local behaviour only.

|Component and responsibility|Trust assumption and consequence if false|IMPLEMENTED control and source|Test module and method|Residual risk and PROPOSED mitigation|
|---|---|---|---|---|
|Payment app requests a challenge|Untrusted input can substitute a fraudulent instruction|live.py LiveProcessor.challenge and admit require the grant before use, LiveProcessor.accept checks admission|test_admission.py test_modified_grant_and_challenge_substitution|A fraudulent request can obtain real signatures. Confirm amount and recipient independently with payer.|
|Maker initiates approval|Key and display belong to intended maker. Theft permits a genuine first vote.|approvals.py Verifier.verify_one binds role, name, time and payment|test_transferlatch.py test_changed_details|A mistaken signer can approve fraud. Use protected transaction display and key custody.|
|Checker independently reviews|Distinct people must actually control the keys. Collusion defeats separation.|approvals.py Verifier.__init__ and verify_one check identities and configured signatures|test_transferlatch.py test_untrusted_checker, test_distinct_people_and_keys|Two keys can share an owner. Verify enrolment independently.|
|Admission authority authorises route|Key holder reviews the request. Compromise can admit fraud within allowed routes.|admission.py Policy.verify and live.py LiveProcessor.admit check signed grant, route and challenge|test_admission.py test_unauthorised_accounts_with_valid_authority_signature|An allowed route proves no intent. Add independently approved limits.|
|Providers attest facts|Honesty and availability matter. False passes can settle, silence can block.|validators.py Rules.authenticate and enforcement.py enforce check evidence and mandatory decisions, live.py LiveProcessor._validation handles conflict|test_trust.py test_KNOWN_BREACH_dishonest, test_AVAILABILITY_RISK_optional_conflict|Optional conflicts can freeze work. Corroborate facts and govern hold recovery.|
|Registry selects trusted issuers|Operator vets ownership. Rogue enrolment authorises a hostile key.|validators.py Registry.register, freeze and Rules.check_keys bind issuer configuration and separate keys|test_validators.py test_issuer_version_tamper_and_reuse|No external identity proof or safe rotation. Require dual control and revocation history.|
|Startup establishes policy|First use must be clean. An initial malicious configuration becomes trusted.|enforcement.py config, initialise and require_config pin signers, routes, authority and rules. service.py settlement_service gates mode.|test_trust.py test_PREVENTED_drift, test_PREVENTED_implicit, test_PREVENTED_policy_loss|Coordinated edits bypass pinning. Verify signed manifests against an independent root.|
|Worker decides and resumes|Executable must be intact. Replacement can bypass all checks.|live.py LiveProcessor.recover and ledger.py Ledger.settle recheck under the write lock via enforcement.py enforce|test_events.py test_crash_between_inbox_and_settlement, test_trust.py test_PREVENTED_in_transaction_change|Shared host privileges remain. Isolate service identity and verify builds.|
|Managed SQLite stores decisions|History must be durable and complete. Restore permits evidence reuse.|ledger.py Ledger.settle, failures and verify_evidence enforce unique posting and scan remaining records. service.py inspect_settlements lists failures.|test_trust.py test_PREVENTED_orphan, test_KNOWN_BREACH_restore|Deletion may be invisible. Protect external checkpoints and test restore procedures.|
|Kafka carries evidence|Treat messages as untrusted. Broker control can expose, delay or drop data.|transport.py KafkaTransport.consume_one processes before acknowledgement, live.py LiveProcessor.accept verifies input, events.py replay_archive separates history|test_events.py test_real_kafka_archive_and_conflict|Plaintext and independent commits allow disruption or repeats. Authenticate, encrypt and limit retries.|
|REST accepts scoped calls|Protect local tokens. Theft grants their service-wide operations.|api.py server and its Handler.handle_api restrict listening and bearer scopes|test_validators.py test_api|No tenant isolation or transport encryption. Add protected channels and narrow grants.|
|System clock defines freshness|Host time must be accurate. Rollback can revive evidence.|approvals.py Verifier.verify_at and ledger.py Ledger.settle check expiry through final writes|test_transferlatch.py test_expiry_during_writes, test_future_approvals|Recorded time is unsigned. Independently anchor time and monitor drift.|
|OS and operator launch and isolate worker|Administrator controls code, keys and files. Joint compromise defeats local trust.|service.py settlement_service, _worker and _dispatch separate client operations from the worker process|test_admission.py test_service_isolation_replay_and_restart, test_trust.py test_KNOWN_BREACH_joint_edit|No defence against host replacement. Separate custodians and audit externally.|
|External settlement would move funds|An independent destination would need durable idempotency. Retries could debit twice.|No connector. ledger.py Ledger.settle ends at local simulation.|test_transferlatch.py test_simultaneous_duplicates covers SQLite only|External posting is NOT IMPLEMENTED. Require independent receipts and reconciliation of uncertain commits.|

## Proposed governance

**Proposal only.** Prioritise a governed trust root and restore safety before
using the results as institutional authorisation.

1. **Independent roots.** Provision three governance public keys under
   separate security, risk and operations custodians. Pin their fingerprints
   and the institution, environment and ledger identity outside launcher
   configuration and backup storage. Require two distinct authorised signatures
   over the same canonical, domain-separated manifest. Exclude runtime signers
   from the governance quorum. Protect root replacement through the prior quorum
   and an independently verified recovery ceremony.
2. **Dual-controlled enrolment.** Record a request with verified identity,
   role, key fingerprint, proof of possession, account scope, owner and reason.
   Require a separate reviewer and two independent governance approvals.
   Check role separation and common ownership. Retain the signed decision and
   rejected changes in an external append-only log.
3. **Manifest contract.** Include schema version, institution, environment,
   ledger ID, monotonic sequence, previous manifest hash, effective and expiry
   times, signer IDs and key material, roles, validity intervals, revocations,
   permitted routes, required and optional providers and decision semantics.
   Sign the entire policy including its version. Pin a minimum governance
   policy independently of the application. Preserve prior signed manifests.
4. **Activation and lifecycle.** Verify quorum, scope, sequence, predecessor,
   expiry and independent latest checkpoint before starting or recovering.
   Reject forks, stale snapshots, missing policy and fallback to legacy mode.
   Bind each challenge, grant, approval, validator assertion and receipt to
   the manifest digest. Recheck the current epoch and revocations at commit.
   Freeze pending work across policy changes and require new authorisation.
   Allow an emergency custodian to suspend a key immediately. Require quorum
   to restore, replace or expand privileges. Define compromise cutoffs and
   review affected historical decisions against their original trust epoch.
5. **Restore and posting.** Keep a monotonic signed ledger checkpoint and
   idempotency journal outside the database administrator's control. Require
   an independent posting service to validate signed receipts and enforce
   uniqueness by institution and transaction ID across restores. Reconcile
   uncertain commits and holds before enabling writes. Suspend settlement
   when checkpoint freshness or posting state cannot be established.
6. **Provider truth and audit.** Use independent corroboration for high-impact
   facts, measure provider errors and audit provider custody. Distinguish
   signed assertions, verified facts and final posting receipts in reports.
   Dual approval cannot guarantee truthful external data or prevent a
   compromised governance quorum.

Acceptance tests for a future implementation should reject single-admin
changes, stale or forked manifests, revoked signers, cross-environment reuse,
restored ledgers behind the external checkpoint and unsigned postings.
Retain valid historical verification across rotation and demonstrate safe
recovery when the independent journal is unavailable.

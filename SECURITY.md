# Security policy

TransferLatch is an unreleased experiment for isolated synthetic data.
There are no supported production versions or promised response times.
Review the v0.1.0 candidate on
[TransferLatch-Research’s main branch](https://github.com/pritamshandilya/TransferLatch-Research/tree/main).
Include the exact commit SHA in your report.

## Report privately

While this repository is private, use an established private channel to
contact the maintainer. If you have no such channel, request one without
disclosing the finding. Do not post details in issues, pull requests,
CI logs or benchmarks.

GitHub’s **Report a vulnerability** form is unavailable for private
repositories. Before public release, maintainers must verify an external
reporting channel and list it here.

Include the affected component, commit, environment, expected and observed
behaviour, likely impact and minimal synthetic reproduction. Redact secrets
and personal data. Never send private keys, live bank data or customer records.
Test only your own local instance. If a credential is exposed, revoke or rotate
it immediately and notify its owner privately.

## Boundaries to review

- Treat the application and transport as untrusted. Only the settlement
  worker may operate the managed ledger. Keep the demo on loopback.
- Trust the independently configured keys, local policy, worker host, clock
  and persistent database. The demo launcher holds all signing keys.
  Local process separation cannot contain a compromised host.
- Treat signer compromise, deliberate holds, clock rollback, restored
  databases, resource exhaustion and collusion as residual risks.
  Admission and approval evidence can contain sensitive data even if signed.
- The Kafka container is a single unauthenticated development broker.
  Never attach it to a production network. Historical replay is read-only.
  Do not republish archived events to live topics.
- Maintainers should confirm reports privately, assess affected versions,
  agree on remediation and disclosure, add synthetic regression coverage
  and review fixes before sharing details.

## Managed ledger startup

The final root of trust is the operator controlling the host, executable,
initial configuration and SQLite storage. Pinning detects configuration
drift and changes made only at startup. It cannot stop an operator who
also edits the database. A consistent rollback can reuse fresh evidence.
Correct signatures cannot establish payer intent, enforce a spending limit
or guarantee that a trusted validator tells the truth. Even an optional
validator can cause a durable hold by contradicting its earlier assertion.

The worker refuses incompatible or missing trust snapshots on existing
managed ledgers and scans all settlements before recovery. Preserve the
database on failure and follow [offline inspection](VALIDATORS.md#offline-inspection).
The scan verifies remaining rows against supplied trust and mandatory
evidence. It cannot prove completeness, prevent direct SQL writes or recover
deleted history. The standalone approval-only fixture has no managed gate.

Do not test real banks or third-party systems without explicit authorisation.
Use synthetic reproductions only. Coordinate timing with maintainers before
disclosing details. Review the [four reproduced breaches](THREAT-MODEL.md)
before interpreting passing tests. No independent professional audit has
been performed.

### Maintainer setup

GitHub offers private vulnerability reporting on public repositories only.
Before visibility changes, approve and test a monitored project mailbox or
private form with a backup responder. Publish only the approved route.
After separate public visibility and reporting approval, an administrator can

1. Open the repository and select **Settings** (check the overflow menu).
2. In the **Security** or **Security and quality** sidebar section, choose
   **Advanced Security**.
3. Beside **Private vulnerability reporting**, click **Enable**.
4. From a non-maintainer account open **Security → Advisories → Report a
   vulnerability**. Check access to the form and coordinate a harmless test
   to verify receipt and notification routing.

[GitHub configuration guide](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository)

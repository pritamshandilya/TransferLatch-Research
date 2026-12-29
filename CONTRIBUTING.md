# Contributing to TransferLatch

The project is preparing a research preview. See [LICENSE](LICENSE). Inbound contribution
terms await approval. Please discuss proposals with the maintainer before
submitting external code. Use [private reporting](SECURITY.md) for suspected
security defects.

## Working on a change

1. Start a focused feature branch from current main. Use synthetic accounts,
   amounts and disposable test keys. Keep local credentials, databases, broker
   data, customer details and personal data out of patches and logs.
2. Follow the [quick start](README.md). Add a regression test for a bug or
   expected behaviour. For any settlement change include rejection, duplicate
   and restart cases and describe the trust assumption being changed.
3. Run `python -m unittest -v`. The default run skips Kafka. Follow
   [EVENTS.md](EVENTS.md) for real broker tests. Record test failures and
   skips separately. CI runs both paths with Python 3.12.
4. Update documentation and the [unreleased changelog](CHANGELOG.md). For
   interface changes refresh and verify the [offline replay](LAB.md).
   Keep historical benchmark reports intact. Document new measurements
   separately with commands, seed, versions and environment.
5. Inspect `git diff --check`, staged files and generated content. Open a
   draft PR with rationale, security impact, actual test results, limitations
   and any dependency or licence changes. Identify the source and rights for
   third-party material. Do not include secrets or real transaction traces.

Merging, publication, Pages deployment and tagging are
separate maintainer decisions. A passing test run does not authorise them.

During the v0.1.0 freeze, review the candidate on `fix/trust-configuration`
and limit changes to release preparation. Preserve every breach and
availability regression. Report what actually settled, even when tests pass.

# TransferLatch Security Lab

## Open a recorded replay

Download [security-lab.html](security-lab.html) using GitHub’s **Download raw
file** control. Open that file in a browser with JavaScript enabled. Share the
file itself with authorised visitors. No Python, service, broker, network or
private key is needed. The **Recorded replay** badge identifies this mode.
Selecting a scenario or pressing **Replay trace** displays the same recorded
transaction. The browser does not rerun cryptographic checks.

The self-contained HTML includes no external assets. Its content security
policy blocks network connections. If a managed browser prohibits local HTML,
use an approved static host for the single file. No hosting or public
publication is required by this project.

## Run the live simulation

From the repository root using Python 3.12, run

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m lab
```

Open **http://127.0.0.1:8765/** on the same computer. Use the numeric address
exactly as shown. The server checks the host and origin, accepts only the
seven payment cases and twelve validator combinations and listens only on IPv4 loopback. Stop with Ctrl+C.
Do not forward the port or expose this development server publicly.

**Live simulation** runs the legitimate payment on load. Select another
scenario or press **Run again** to create a fresh transaction, signing keys
and temporary ledger. On small screens use the Scenario dropdown.
Expand each trace row for the service response, evidence and timestamps.
The architecture tab explains which roles can request, approve and record
payments. Benchmarks always show the six stored runs from measurements/,
including both in-memory and Kafka results. They are independent of lab runs.

## What to check

The seven payment cases start from a synthetic ₹12,500 supplier instruction. The amount
at the top is the original request. The ledger row shows the recorded debit.

| Scenario | Observation | Ledger entries |
|---|---|---:|
| Legitimate payment | Authority and both approvers verified | 1 |
| Compromised app | Two valid signatures arrive without admission | 0 |
| Forged admission | An untrusted key signs the grant | 0 |
| Tampered beneficiary | The checker event names Delta Trading after signing | 0 |
| Duplicate delivery | Identical checker event delivered twice | 1 |
| Expired approval | Genuine signature issued 301 seconds earlier, also before admission | 0 |
| Conflicting instructions | A second signed maker request for ₹17,500 causes a hold | 0 |

The application sends encoded events to the real local settlement worker
through its client interface. It needs no Kafka broker. The worker verifies
admission, processes events and owns SQLite. After shutdown the harness reads
the database in read-only mode, counts rows, sums posted amounts and checks
the conflict hold. For settlements it reconciles all three signatures.
Event signature checks shown in the details come from separately verifying
each submitted envelope, even when the service refused it before verification.
A genuine signature alone does not make a request eligible. Admission status
comes from the service response. The expired case backdates only the test
signer, leaving the worker clock unchanged.

The launcher controls all synthetic keys. The temporary database is removed
when each run ends. Only public evidence summaries and observed results go
to the browser. The replay is a presentation of observations, not a signed
audit archive. It can be edited by anyone with file access. No real account,
payment network or bank API is involved.

## Where trust can fail

In the six validator scenarios, a mock beneficiary check is required.
Compare strict and advisory mock location rules. Travel needs confirmation,
and an unavailable location check blocks strict processing. These are
synthetic decisions. No live location or beneficiary identity is collected.

The architecture is illustrative. The test summaries below the tabs record
separate assertions in [test_trust.py](test_trust.py). Recheck them with
`python -m unittest -v test_trust` before refreshing the summary manually.
The record command refreshes interactive traces only. A passing breach
test confirms settlement. [Coverage and proposed safeguards](THREAT-MODEL.md).

## Test and refresh

```sh
python -m unittest -v test_lab
python -m unittest
python -m lab --record security-lab.html
python -m unittest -v test_lab
```

Recording executes all 19 combinations and embeds their new traces and
benchmark snapshots. IDs, timestamps and signatures change each time.
Regenerate after changing interface sources or recorded inputs. Tests check
the live and embedded decisions, signatures' reported status, holds, posted
amounts, duplicates, reconciliation and benchmark data. For the optional
real Kafka regression tests follow [EVENTS.md](EVENTS.md).

## Optional GitHub Pages preparation

Run `python tools/stage_pages.py` from the repository root after verifying
the recorded replay. The ignored `_site/` directory is reserved for the
generated `index.html` and an empty `.nojekyll` marker. The script checks
for the offline connection policy and recorded scenarios before copying.
The CI regression job stages files locally on the runner only.

For a local check, run `python -m http.server 8080 --bind 127.0.0.1 --directory _site`
and visit http://127.0.0.1:8080/. Confirm **Recorded replay**, all 19
combinations and the benchmark view. Stop with Ctrl+C.

No Pages settings, upload or deployment workflow are included. Pages may
expose content beyond the repository audience. After separate owner approval
of licensing, audience and deployment, a future Pages workflow could upload
only `_site/` from an approved revision. Never serve the repository root,
live worker, keys, SQLite files or raw workloads. Check the published
attribution and notices separately before any distribution.

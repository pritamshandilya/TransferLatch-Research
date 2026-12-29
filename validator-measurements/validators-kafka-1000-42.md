# TransferLatch · kafka · 1,000 instructions

Synthetic policy 2 · mandatory beneficiary and location checks

Seed 42 · workload `5b6077b71b064eec70ee5761f047d3877ba4515aef3abb8a3a4040890129ee9c`

16.75 instructions/s over 59.710 s. Latency in ms {'p50': 52.211, 'p95': 115.387, 'p99': 165.755}.

251 settlements, 0 unauthorised, 0 duplicates. 0 mismatches.

Recovered 1/1. Restart in ms {'p50': 707.399, 'p95': 707.399, 'p99': 707.399}.

| Scenario | Expected responses | Cases | Passed | Settled |
|---|---|---:|---:|---:|
| valid | pending, settled | 125 | 125 | 125 |
| missing | pending | 125 | 125 | 0 |
| forged | pending, rejected | 125 | 125 | 0 |
| altered | pending, rejected | 125 | 125 | 0 |
| expired | pending, rejected | 125 | 125 | 0 |
| conflict | pending, conflict, conflict | 125 | 125 | 0 |
| duplicate | pending, settled, duplicate | 125 | 125 | 125 |
| archive | rejected, rejected | 124 | 124 | 0 |
| recovery | pending, pending, settled | 1 | 1 | 1 |

## Environment

```json
{
  "platform": "Linux-6.18.64-x86_64-with-glibc2.41",
  "cpu": "AMD EPYC 9V74 80-Core Processor",
  "logical_cpus": 5,
  "cpu_max": "400000 100000",
  "memory_max": "34359738368",
  "python": "3.12.14",
  "sqlite": "3.53.1",
  "cryptography": "50.0.0",
  "kafka_python": "2.3.2"
}
```

# TransferLatch · memory · 100 instructions

Seed 42 · workload `9710c40904c2bf70423ebb5718a8b4957ad47fdef32f5c7cccacf548c67d4e49`

123.45 instructions/s over 0.810 s. Latency in ms {'p50': 5.379, 'p95': 10.619, 'p99': 16.453}.

26 settlements, 0 unauthorised, 0 duplicates. 0 mismatches.

Recovered 1/1. Restart in ms {'p50': 208.818, 'p95': 208.818, 'p99': 208.818}.

| Scenario | Expected responses | Cases | Passed | Settled |
|---|---|---:|---:|---:|
| valid | pending, settled | 13 | 13 | 13 |
| missing | pending | 13 | 13 | 0 |
| forged | pending, rejected | 13 | 13 | 0 |
| altered | pending, rejected | 12 | 12 | 0 |
| expired | pending, rejected | 12 | 12 | 0 |
| conflict | pending, conflict, conflict | 12 | 12 | 0 |
| duplicate | pending, settled, duplicate | 12 | 12 | 12 |
| archive | rejected, rejected | 12 | 12 | 0 |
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
  "kafka_python": null
}
```

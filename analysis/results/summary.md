# Experiment results

Generated 2026-12-02 10:31 UTC from analysis/raw.

## E1 – Scalability (stepped load)

| VUs | p50 (ms) | p95 (ms) | p99 (ms) | Throughput (req/s) | Errors (%) | Async p50 (ms) | Async p95 1st attempt (ms) | Async p99 (ms) | Retried (%) | API cold starts in ramp | Processor cold starts in ramp |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 22 | 39 | 59 | 9.7 | 0.00 | 137 | 192 | 229 | 0.19 | 13 | 8 |
| 50 | 21 | 37 | 50 | 48.8 | 0.00 | 131 | 184 | 239 | 0.66 | 0 | 0 |
| 100 | 21 | 36 | 49 | 97.6 | 0.00 | 130 | 184 | 60119 | 1.39 | 0 | 0 |
| 200 | 20 | 36 | 51 | 195.3 | 0.00 | 131 | 184 | 60138 | 2.70 | 0 | 0 |

Mean of 3 runs; per-run values in e1_per_run.csv. Cold starts happen while users are added (ramp), so they are counted in the ramp before each step. Bookings still PENDING after the runs: 0.

## E2 – Burst (200 users at once)

| Phase | p50 (ms) | p95 (ms) | p99 (ms) | Errors (%) | Async p50 (ms) | Async p95 1st attempt (ms) | Retried (%) | API cold starts | Processor cold starts |
|---|---|---|---|---|---|---|---|---|---|
| first-30s | 23 | 47 | 513 | 0.00 | 211 | 1500 | 5.78 | 200 | 11 |
| steady | 22 | 39 | 53 | 0.00 | 143 | 214 | 5.66 | 0 | 0 |

Mean of 3 runs. Bookings still PENDING after the runs: 2.

## E3 – Cold start vs memory

| Memory (MB) | Start | POST p50 (ms) | POST p95 (ms) | Completion p50 (ms) | Completion p95 (ms) | T_invoke p50 (ms) | API init (ms) | Processor init (ms) | Cold flag (%) |
|---|---|---|---|---|---|---|---|---|---|
| 128 | cold | 959 | 1142 | 1877 | 2101 | 472 | 377 | 337 | 100 |
| 128 | warm | 72 | 92 | 292 | 320 | 38 | – | – | 0 |
| 512 | cold | 592 | 738 | 1264 | 1479 | 472 | 369 | 338 | 100 |
| 512 | warm | 40 | 50 | 262 | 272 | 37 | – | – | 0 |
| 1024 | cold | 551 | 706 | 1226 | 1517 | 473 | 375 | 343 | 100 |
| 1024 | warm | 35 | 50 | 255 | 270 | 38 | – | – | 0 |

Mean of 3 runs; client times measured from the load generator.

## E4 – Synchronous reply vs asynchronous completion (50 users)

| POST p50 | POST p95 | Completion p50 | Completion p95 | Async p50 | Async p95 1st attempt | Retried (%) | Completion timeouts (>15 s) | Errors (%) | Publish (API + write) (mean) | EventBridge to SQS (mean) | Wait in queue (mean) | Lambda invoke (mean) | Processing (mean) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 33 | 47 | 252 | 269 | 132 | 190 | 1.39 | 143 | 0.00 | 9 | 90 | 3 | 38 | 0 |

All times in ms; mean of 3 runs. Segment means use first-attempt bookings (a retried booking waits the 60 s SQS visibility timeout). Bookings still PENDING after the runs: 1.

## F1 – Flutter app on a physical device

| Endpoint | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | Errors |
|---|---|---|---|---|---|---|
| BOOKING_COMPLETION | 100 | 601 | 774 | 873 | 1352 | 0 |
| GET /bookings/{id} | 101 | 38 | 213 | 252 | 302 | 0 |
| GET /events | 1 | 959 | 959 | 959 | 959 | 0 |
| POST /bookings | 100 | 59 | 151 | 183 | 259 | 0 |

Client-side Stopwatch times (include network and connection set-up).

## Estimated cost

| Experiment | API requests / run | Bookings / run | USD / run | USD per 1,000 requests | USD per 1,000 bookings |
|---|---|---|---|---|---|
| E1 | 117555 | 33999 | 0.3558 | 0.0030 | 0.0105 |
| E2 | 36918 | 10572 | 0.1115 | 0.0030 | 0.0105 |
| E4 | 30655 | 10289 | 0.0993 | 0.0032 | 0.0097 |

List prices entered in analyze.py (PRICES); verify for eu-west-2 and state the date checked. DynamoDB and SQS request counts are estimates (see analyze.py).


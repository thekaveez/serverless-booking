# Experiment Log

Project: *Design and Evaluation of a Serverless Event-Driven Architecture for Mobile Applications*
Author: Piyum Kaveeshwara Wedumpola Sapumohotti (B01845109)

This log records every deployment, configuration change and test run, so that the results can be reproduced and traced back to the exact code and settings (Scheuner and Leitner, 2020). **Add an entry for every run, including failed or discarded ones.**

---

## 1. Environment (fixed for all experiments)

| Item | Value |
|---|---|
| Cloud provider and region | AWS, eu-west-2 (London) |
| Stack name | `booking-dev` |
| API base URL | `https://zx1b39r9w8.execute-api.eu-west-2.amazonaws.com` |
| Lambda runtime and architecture | Python 3.12, arm64 |
| Default Lambda memory | 512 MB (varied only in E3: 128 / 512 / 1024 MB) |
| Lambda timeout | 10 s |
| DynamoDB | on-demand (PAY_PER_REQUEST) |
| SQS | standard queue, visibility timeout 60 s, `maxReceiveCount` 3 → DLQ |
| SQS event source | batch size 10, batching window 0 s, `ReportBatchItemFailures` |
| EventBridge | custom bus `booking-dev-booking-bus`, rule on `source=booking.api`, `detail-type=BookingRequested` |
| Tracing | X-Ray active on both functions (HTTP API not traceable) |
| IaC tool | AWS SAM CLI 1.170.0 |
| Developer machine | MacBook Air (Apple Silicon), macOS (Darwin 25.6.0) |
| Local tools | AWS CLI 2.38.5, Python 3.12.15, k6 v2.3.0, Flutter 3.47.2 / Dart 3.13.2 |
| Lambda account concurrency | Increase to 1,000 requested on 25 Oct 2026, **pending** |

---

## 2. Change log

| Date | Change | Commit | Notes |
|---|---|---|---|
| 25 Oct 2026 | Project skeleton, IAM user, AWS CLI configured, budget alarm | _fill in_ | Root account secured with MFA |
| 25 Oct 2026 | Design frozen (`docs/design.md` v1.0), architecture diagram | _fill in_ | |
| 25 Oct 2026 | Step 2 deployed: HTTP API, ApiFunction, Events and Bookings tables | _fill in_ | First deployment of stack `booking-dev` |
| 28 Oct 2026 | Step 3 deployed: EventBridge bus and rule, SQS queue and DLQ, ProcessorFunction | _fill in_ | ApiFunction now publishes `BookingRequested` |
| 28 Oct 2026 | Design change: `confirmedAt` (t5) recorded when the committing write is issued; commit duration logged as `commitMs` | _fill in_ | Ensures status and timestamp are written atomically. See design.md §4.2 |

> Get the commit hash with `git log --oneline -5`.

---

## 3. Pilot runs (functional verification, not part of the evaluation dataset)

These runs verify correctness before the controlled experiments. Each was a single request from the developer's laptop over home broadband, so the timings are **indicative only**.

### P1: Synchronous path smoke test (25 Oct 2026, ~16:12 UTC)

- **Run ID:** `smoke` | **Script:** `scripts/smoke_test.sh` | **Seed:** capacity 1,000,000
- **Result:** pass. `GET /events` 200, `POST /bookings` 202 (PENDING), `GET /bookings/{id}` 200. Error cases returned 404, 400 and 404 as expected.
- **Observation:** the booking stayed PENDING as expected, because no processor was deployed yet. A warm `GET /bookings/{id}` took 0.088 s (first run) and 0.058 s (second run), measured by curl.

### P2: Asynchronous path, cold start (28 Oct 2026, 19:54 UTC)

- **Run ID:** `smoke` | **Booking:** `b-ae42a8c5-ae90-4729-96a3-5281923da3eb` | **Seed:** capacity 1,000,000
- **Result:** pass. CONFIRMED after ~600 ms of client polling. DLQ empty.
- **Client:** `GET /events` 0.662 s (ApiFunction cold start).

| T_publish | T_route | T_queue | T_invoke | T_process | T_total | coldStart |
|---|---|---|---|---|---|---|
| 15 ms | 132 ms | 5 ms | **513 ms** | 0 ms | 665 ms | true |

### P3: Asynchronous path, warm (28 Oct 2026, 19:56 UTC)

- **Run ID:** `smoke` | **Booking:** `b-123c7e32-6fee-4d34-bc44-7e5ee245bde3` | **Seed:** capacity 1 (reseeded for the rejection test)
- **Result:** pass. CONFIRMED after ~400 ms of polling (this booking used the single available seat for `evt-001`).
- **Client:** `GET /events` 0.066 s (warm).

| T_publish | T_route | T_queue | T_invoke | T_process | T_total | coldStart |
|---|---|---|---|---|---|---|
| 11 ms | 224 ms | 7 ms | 49 ms | 0 ms | 291 ms | false |

### P4: Sold-out rejection (28 Oct 2026, 19:56 UTC)

- **Run ID:** `smoke` | **Booking:** `b-d77ae5ae-656c-4901-9a8f-a414ae108b74` | **Seed:** capacity 1 (already used by P3)
- **Result:** pass. REJECTED with reason `SOLD_OUT`. The capacity condition works.
- **Client:** `GET /events` 0.076 s (warm).

| T_publish | T_route | T_queue | T_invoke | T_process | T_total | coldStart |
|---|---|---|---|---|---|---|
| 9 ms | 135 ms | 2 ms | 47 ms | 20 ms | 213 ms | false |

After P4, the Events table was reseeded to capacity 1,000,000. The DLQ `ApproximateNumberOfMessages` was 0.

### Pilot observations (to revisit with the full experiments)

1. **Cold starts dominate the first request.** Processor `T_invoke` was 513 ms cold against 47–49 ms warm (~10×). ApiFunction `GET /events` took 0.66 s cold against ~0.07 s warm. This is consistent with Manner et al. (2018). It is measured systematically in E3.
2. **Once warm, EventBridge routing (`T_route`, 132–224 ms) is the largest segment.** Here, routing between services costs more than the business logic, consistent with Scheuner et al. (2022). E1 and E4 test whether this holds under load.
3. **The asynchronous path completes in ~210–290 ms (warm, server-side), while the API returns 202 immediately.** This is the main trade-off of the event-driven design, and it is quantified in E4.
4. **Measurement note:** `T_process` is 0 ms for CONFIRMED but 20 ms for REJECTED, because t5 is recorded when the committing write is issued. A rejection needs a failed transaction plus a second write before t5. The transaction round-trip is reported separately from the `commitMs` log field.

---

## 4. Controlled experiments (E1–E4)

> Prerequisites for E1/E2: concurrency quota ≥ 1,000 (pending). Before every run: reseed (`python scripts/seed_events.py`), confirm the DLQ is empty, and wait ≥ 10 minutes after the previous run.

### Run template (copy for each run)

```
### <RunID, e.g. E1-r1> (<date>, <start time UTC> – <end time UTC>)
- Experiment: E1 / E2 / E3 / E4
- Commit: <hash>
- Config: memory <MB>, VUs <n>, duration <min>, load generator <EC2 type / Flutter device>
- Seed: capacity <n>, reseeded at <time>
- Pre-checks: DLQ empty [y/n], quota <n>, previous run ended at <time>
- Raw data files: analysis/raw/<RunID>/...
- Result summary: p50 / p95 / p99 = ... ms, error rate = ... %, throughput = ... req/s
- Problems / deviations: ...
```

### Runs

_(none yet)_

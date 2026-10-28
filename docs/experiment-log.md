# Experiment log

| Date | Experiment | Config | Commit | Notes |
|---|---|---|---|---|
| 2026-10-25 | Architecture and design baseline | AWS serverless booking back end; region `eu-west-2`; Python 3.12; Lambda `arm64`; HTTP API, DynamoDB, EventBridge, SQS/DLQ; design frozen before implementation | `9dd8f8f` | Defined the synchronous and asynchronous paths, API contract, event schema, DynamoDB model, timing formulas, error metrics, cold-start method, and cost measurements. This is the baseline against which later implementation work is assessed. |
| 2026-10-25 | Synchronous path implementation | HTTP API -> `ApiFunction` -> DynamoDB; seeded `Events` table; three routes: `GET /events`, `POST /bookings`, `GET /bookings/{bookingId}` | `16808da` | Implemented the API, seed script, SAM template, and initial smoke-test script. The booking API creates a `PENDING` booking and exposes status polling. At this stage the asynchronous processor was not yet present. |
| 2026-10-25 | Deployment and smoke test | SAM stack `booking-dev`; deployed in `eu-west-2`; smoke test covers event listing, booking creation, polling, and expected `404`, `400`, and `404` error cases | `cfd34c9` | Deployment and smoke testing were recorded as complete. The test script is an end-to-end functional check, not a latency or throughput benchmark; its detailed command output was not retained in the repository, so no numerical performance claim is made here. |
| 2026-10-28 | Asynchronous path implementation and functional check | `ApiFunction` -> EventBridge custom bus -> SQS standard queue -> `ProcessorFunction` -> DynamoDB; batch size 10; zero-second batching window; visibility timeout 60 s; DLQ after 3 receives; Lambda memory default 512 MB | `99edc23` | Added event routing, retries/DLQ, atomic capacity decrement and booking finalisation, sold-out rejection, duplicate-delivery idempotency, correlation/run IDs, and server-side timing fields `t0`-`t5`. Extended the smoke test to poll until completion and print the timing breakdown. Queried the DLQ message count with AWS CLI. No k6/load-test results or captured DLQ value are present yet. |

## Analysis of results so far

### What has been demonstrated

- The project moved from a documented design to a deployable synchronous API and then to the intended event-driven path.
- The smoke-test workflow checks the main functional contract: events can be listed, a booking can be created, the booking can move out of `PENDING`, and validation/not-found responses are exercised.
- The asynchronous design now has the mechanisms needed for a meaningful evaluation: SQS buffering, controlled retries, a DLQ, partial-batch failure handling, atomic DynamoDB updates, and idempotent processing for at-least-once delivery.
- The stored timestamps allow the asynchronous completion time to be decomposed into publish, route, queue, invocation, and processing segments. The `show_booking.py` script also checks the total path for an individual booking.

### What the current evidence does not establish

There is not yet enough evidence to report p50/p95/p99 latency, throughput, error rate, cold-start impact, cost per 1,000 bookings, or queue/DLQ behaviour under load. The functional smoke test uses a single booking and polling, so it cannot answer the research questions about scalability or workload levels E1-E4. The exact smoke-test timings and the observed DLQ count should be copied into this log when they are available.

### Interpretation and next measurement

The implementation is ready for controlled experiments, but the result at this point is best described as **functional readiness**, not performance validation. The next run should seed/reset the events table, execute the defined E1-E4 workloads with a unique `X-Run-Id`, collect client and CloudWatch metrics, inspect representative bookings with `show_booking.py`, and record repetitions rather than one-off observations. The first discriminating check is whether all successful bookings reach `CONFIRMED` without remaining `PENDING` bookings or DLQ messages; after that, the timestamp fields can identify whether latency is dominated by routing, queue wait, cold start, or DynamoDB processing.

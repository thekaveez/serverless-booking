# Design Specification: Serverless Event-Driven Booking Back End

Project: *Design and Evaluation of a Serverless Event-Driven Architecture for Mobile Applications*
Author: Piyum Kaveeshwara Wedumpola Sapumohotti (B01845109)
Version: 1.0 (frozen before implementation, 27 October 2026)

> Once implementation starts, any change to this document must be recorded in `docs/experiment-log.md` with the date and the reason.

---

## 1. Architecture overview

| Component | AWS service | Responsibility |
|---|---|---|
| Mobile client | Flutter app (Android, release build) | Browse events, request a booking, poll booking status, record client-side timings |
| Load generator | k6 on EC2 (eu-west-2) | Generate controlled synthetic workloads (E1–E4) |
| API entry point | Amazon API Gateway (HTTP API) | HTTPS routing to `ApiFunction` |
| `ApiFunction` | AWS Lambda (Python 3.12) | Synchronous path: read events, create PENDING booking, publish `BookingRequested`, read booking status |
| Data store | Amazon DynamoDB (on-demand) | `Events` and `Bookings` tables |
| Event bus | Amazon EventBridge (custom bus `booking-bus` (deployed as `{stack}-booking-bus`, e.g. `booking-dev-booking-bus`)) | Route `BookingRequested` events to the queue |
| Queue | Amazon SQS (standard) `BookingQueue` | Buffer events; decouple the API from processing |
| Dead-letter queue | Amazon SQS `BookingDLQ` | Capture messages that fail 3 times |
| `ProcessorFunction` | AWS Lambda (Python 3.12) | Asynchronous path: check capacity and confirm or reject the booking |
| Observability | CloudWatch Logs/Metrics, X-Ray | Logs, metrics, cold-start data, traces |
| Deployment | AWS SAM (CloudFormation) | Infrastructure as Code |
| Cost control | AWS Budgets | Email alerts |

**Region:** eu-west-2 (London). **Runtime:** Python 3.12, arm64 or x86_64 (choose one and keep it fixed).

**Design decisions:**

1. **Booking returns 202 Accepted.** The user gets an immediate response, and the slower confirmation work runs asynchronously. This is the core event-driven pattern being evaluated.
2. **EventBridge, then SQS, then Lambda (not EventBridge straight to Lambda).** SQS adds buffering, batching, controlled retries and a DLQ. This makes failures measurable (the error-rate metric).
3. **The DynamoDB transaction gives idempotent confirmation.** SQS standard queues deliver at least once, so the processor only changes a booking that is still `PENDING`. A duplicate delivery therefore cannot take two seats.
4. **HTTP API rather than REST API.** It is lower cost and lower latency. *Limitation:* HTTP APIs do not support X-Ray tracing, so the gateway does not appear in traces. Timing therefore relies mainly on application timestamps and the `bookingId` correlation, with X-Ray as supporting evidence.

---

## 2. API contract

Base URL: `https://{apiId}.execute-api.eu-west-2.amazonaws.com`
All bodies are JSON (`Content-Type: application/json`). All timestamps are **Unix epoch milliseconds (UTC)**.

**Optional request header:** `X-Correlation-Id`. If the client omits it, the API uses the `bookingId` (for bookings) or the Lambda request ID. The value is returned in the response header `X-Correlation-Id` and written to logs.

### 2.1 `GET /events`

Lists all bookable events.

**200 OK**
```json
{
  "events": [
    {
      "eventId": "evt-001",
      "name": "Cloud Computing Guest Lecture",
      "venue": "Paisley Campus, Room A101",
      "startsAt": 1764000000000,
      "capacity": 100,
      "seatsAvailable": 87
    }
  ],
  "count": 1
}
```

### 2.2 `POST /bookings`

Requests a place at an event. The booking is **not** confirmed in this call.

**Request body**
```json
{
  "eventId": "evt-001",
  "userRef": "user-0042"
}
```
`userRef` is a synthetic identifier. No personal data is collected (see the ethics statement).

**202 Accepted**
```json
{
  "bookingId": "b-6f1c2e9a-3d4b-4c55-9a1e-2b7f0c8d1e33",
  "status": "PENDING",
  "requestedAt": 1761390000123
}
```

**Errors**

| Code | Body | When |
|---|---|---|
| 400 | `{"error": "VALIDATION_ERROR", "message": "eventId is required"}` | Missing or invalid fields |
| 404 | `{"error": "EVENT_NOT_FOUND", "message": "..."}` | Unknown `eventId` |
| 500 | `{"error": "INTERNAL_ERROR", "message": "..."}` | Unexpected failure (for example, PutEvents failed) |

### 2.3 `GET /bookings/{bookingId}`

Returns the current state of a booking. The client polls this endpoint until `status` is not `PENDING`.

**200 OK**
```json
{
  "bookingId": "b-6f1c2e9a-3d4b-4c55-9a1e-2b7f0c8d1e33",
  "eventId": "evt-001",
  "status": "CONFIRMED",
  "requestedAt": 1761390000123,
  "confirmedAt": 1761390000410,
  "reason": null
}
```
`status` is one of `PENDING`, `CONFIRMED` or `REJECTED`. For `REJECTED`, `reason` is `"SOLD_OUT"`.
`confirmedAt` is the time the processor finalised the booking (set for both CONFIRMED and REJECTED).

**404** `{"error": "BOOKING_NOT_FOUND", "message": "..."}`

---

## 3. Event schema: `BookingRequested`

The API publishes this event with EventBridge `PutEvents` to the custom bus `booking-bus`.

```json
{
  "Source": "booking.api",
  "DetailType": "BookingRequested",
  "EventBusName": "booking-bus",
  "Detail": {
    "schemaVersion": 1,
    "bookingId": "b-6f1c2e9a-3d4b-4c55-9a1e-2b7f0c8d1e33",
    "eventId": "evt-001",
    "userRef": "user-0042",
    "requestedAt": 1761390000123,
    "publishRequestedAt": 1761390000141,
    "correlationId": "b-6f1c2e9a-3d4b-4c55-9a1e-2b7f0c8d1e33"
  }
}
```

**EventBridge rule pattern**
```json
{ "source": ["booking.api"], "detail-type": ["BookingRequested"] }
```
The target is `BookingQueue`. The SQS message body is the full EventBridge envelope, and the processor reads `body.detail`.

> The envelope's own `time` field has only one-second precision, so it is **not** used for measurement. `detail.requestedAt` (milliseconds) is used instead.

---

## 4. Data model

### 4.1 `Events` table

| Attribute | Type | Notes |
|---|---|---|
| `eventId` (PK) | S | e.g. `evt-001` |
| `name` | S | |
| `venue` | S | |
| `startsAt` | N | epoch ms |
| `capacity` | N | |
| `seatsAvailable` | N | decremented by the processor with the condition `seatsAvailable > 0` |

The table is seeded with 10 events before each experiment run. For load tests, capacity is set high (for example 1,000,000) so that rejections don't skew the results. Rejection behaviour is tested separately at low capacity.

### 4.2 `Bookings` table

| Attribute | Type | Set by | Notes |
|---|---|---|---|
| `bookingId` (PK) | S | ApiFunction | `b-` + UUID4 |
| `eventId` | S | ApiFunction | |
| `userRef` | S | ApiFunction | synthetic |
| `status` | S | both | `PENDING` → `CONFIRMED` or `REJECTED` |
| `requestedAt` | N | ApiFunction | **t0**: when the API Lambda handler receives the request |
| `publishRequestedAt` | N | ApiFunction → event `detail` → stored by ProcessorFunction | **t1**: just before the `PutEvents` call (carried in the event, so no extra write is needed on the synchronous path) |
| `sqsSentAt` | N | ProcessorFunction | **t2**: SQS `SentTimestamp` attribute |
| `sqsFirstReceivedAt` | N | ProcessorFunction | **t3**: SQS `ApproximateFirstReceiveTimestamp` attribute |
| `processingStartedAt` | N | ProcessorFunction | **t4**: processor handler start for this record |
| `confirmedAt` | N | ProcessorFunction | **t5**: when the processor issues the committing DynamoDB transaction (written atomically with the final status, so a client never sees CONFIRMED without it). The commit round-trip is logged separately as `commitMs`. |
| `receiveCount` | N | ProcessorFunction | `ApproximateReceiveCount` (retries) |
| `coldStart` | BOOL | ProcessorFunction | `true` on the first invocation of an execution environment |
| `runId` | S | client header `X-Run-Id` | labels the experiment run, e.g. `E1-r2` |

---

## 5. Measurement definitions (frozen)

All server-side timestamps use the AWS-synchronised clocks (Amazon Time Sync) of Lambda and AWS services. Small clock skew between components (expected < 10 ms) is stated as a limitation.

### 5.1 Response time (synchronous, client-perceived)

- **k6:** `http_req_duration` = sending + waiting + receiving. This *excludes* DNS lookup and TCP/TLS connection set-up, which k6 reports separately.
- **Flutter:** a `Stopwatch` started just before the `http` call and stopped when the response body has been read. This *includes* connection set-up, so it reflects what a mobile user experiences.
- **Reported as:** p50, p95, p99, mean and max, per endpoint, per workload level, per repetition.

### 5.2 Event processing time (asynchronous, server-side)

**Total:** `T_total = t5 − t0` (`confirmedAt − requestedAt`)

**Breakdown:**

| Segment | Formula | Meaning |
|---|---|---|
| `T_publish` | t1 − t0 | API validates the request and writes the PENDING booking |
| `T_route` | t2 − t1 | PutEvents call, EventBridge routing and delivery into SQS |
| `T_queue` | t3 − t2 | waiting in the queue until the Lambda poller picks the message up |
| `T_invoke` | t4 − t3 | Lambda invocation overhead (**includes cold start** when `coldStart = true`) |
| `T_process` | t5 − t4 | capacity check and DynamoDB transaction |

These five segments add up exactly to `T_total`, which gives a consistency check.

### 5.3 Booking completion time (end-to-end, client-perceived; E4)

`T_completion` runs from the client sending `POST /bookings` to the client receiving the first `GET /bookings/{id}` response with `status ≠ PENDING`.
Polling interval: **200 ms** in k6 and 500 ms in Flutter. Polling adds up to one interval of measurement error, which is reported as a limitation.

### 5.4 Throughput

- **k6:** `http_reqs` rate (requests per second), per endpoint.
- **Async path:** completed bookings per second, i.e. the count of `confirmedAt` values per one-second bucket.

### 5.5 Error and failure rate

| Source | Metric |
|---|---|
| k6 | `http_req_failed` rate (non-2xx responses, timeouts) |
| API Gateway | `4xx`, `5xx` (CloudWatch) |
| Lambda | `Errors`, `Throttles` per function |
| SQS | DLQ `ApproximateNumberOfMessagesVisible`; `ApproximateAgeOfOldestMessage` on the main queue |
| Data | bookings still `PENDING` 60 s after the test ends, counted as lost or late |

**Error rate** = failed requests ÷ total requests, per workload level.

### 5.6 Cold start

- **Duration:** the `Init Duration` value in the Lambda `REPORT` log line (present only on cold starts). Extracted with CloudWatch Logs Insights:
  ```
  filter @type = "REPORT"
  | stats count(*) as invocations,
          count(@initDuration) as coldStarts,
          avg(@initDuration) as avgInit,
          pct(@initDuration, 95) as p95Init,
          avg(@duration) as avgDuration
    by bin(1m)
  ```
- **Cold-start rate** = coldStarts ÷ invocations.
- **Client impact (E3):** response time of a request that hit a cold start minus the median warm response time.
- **Forcing a cold start:** update an environment variable (`COLD_START_NONCE`) with `aws lambda update-function-configuration`, wait until `LastUpdateStatus = Successful`, then send one request.

### 5.7 Resource usage and cost

| Item | Source | Unit price |
|---|---|---|
| Lambda requests and GB-seconds | `REPORT` lines: Billed Duration × Memory | AWS Lambda pricing, eu-west-2 |
| API Gateway HTTP API | request count | per million requests |
| EventBridge | PutEvents count | per million events |
| SQS | API requests (send, receive, delete) | per million requests |
| DynamoDB on-demand | consumed RCU/WCU (CloudWatch) | per million read/write request units |

Cost is calculated per workload level and normalised as **cost per 1,000 bookings**. Prices are taken from the AWS pricing pages on the date of the experiment, and that date is recorded.

---

## 6. Experiment configuration (frozen)

| ID | Purpose | Workload | Duration | Fixed config | Repetitions |
|---|---|---|---|---|---|
| E1 | Workload and scalability | 10 → 50 → 100 → 200 VUs, stepped | 5 min per step (+30 s ramp) | 512 MB, 1 req/VU/s think time | 3 |
| E2 | Burst | idle (≥ 15 min) → 200 VUs instantly | 3 min | 512 MB | 3 |
| E3 | Cold start vs memory | 30 forced cold + 30 warm invocations per memory size | n/a | 128 / 512 / 1024 MB | 3 |
| E4 | Sync vs async | 50 VUs, POST then poll every 200 ms | 5 min | 512 MB | 3 |

**Request mix (E1, E2):** 60% `GET /events`, 30% `POST /bookings`, 10% `GET /bookings/{id}`.
**Flutter client runs:** 100 sequential bookings, warm and cold, on a physical Android device over Wi-Fi.

**Controls:** the same region, runtime, architecture, code version (Git commit hash) and seeded data for every run. At least 10 minutes between runs, and queues are drained before each run. Every run is labelled with `X-Run-Id`.

**Prerequisite:** the Lambda account concurrency quota must be ≥ 1,000. E1 and E2 do not start until this is approved.

---

## 7. Out of scope (future work)

Authentication (Amazon Cognito), push notifications, multi-region or multi-cloud comparison, a server-based baseline, provisioned concurrency and SnapStart.

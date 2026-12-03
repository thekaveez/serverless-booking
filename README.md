# Serverless Event-Driven Booking Back End for Mobile Apps

**MSc dissertation artefact:** *Design and Evaluation of a Serverless Event-Driven Architecture for Mobile Applications. An empirical study of latency, cold starts and scalability on AWS.*

Author: Piyum Kaveeshwara Wedumpola Sapumohotti (B01845109), MSc IT with Cloud Computing, University of the West of Scotland. Supervisor: Dr Volkan Tunali.

This repository contains everything needed to **deploy, test and re-run the experiments** from the dissertation:

- a serverless event-driven booking back end on AWS, defined entirely as Infrastructure as Code (AWS SAM);
- a Flutter mobile app that is both a demo client and a measurement tool;
- k6 load-test scripts and a cold-start experiment runner;
- scripts that collect the server-side data and turn it into the result tables and charts.

---

## Contents

1. [Architecture](#1-architecture)
2. [Repository structure](#2-repository-structure)
3. [Prerequisites](#3-prerequisites)
4. [Deploy the back end](#4-deploy-the-back-end)
5. [Seed data and smoke test](#5-seed-data-and-smoke-test)
6. [Run the Flutter app](#6-run-the-flutter-app)
7. [Run the experiments](#7-run-the-experiments)
8. [Collect and analyse results](#8-collect-and-analyse-results)
9. [Key results](#9-key-results)
10. [Costs and clean-up](#10-costs-and-clean-up)
11. [Troubleshooting](#11-troubleshooting)
12. [Known limitations](#12-known-limitations)

---

## 1. Architecture

```
                         ┌──────────────── AWS · eu-west-2 (London) ─────────────────────┐
Flutter app ──HTTPS──►  API Gateway (HTTP API) ──► ApiFunction (Lambda) ──► DynamoDB      │
     ▲                                                  │  1. write PENDING   (Events,     │
     │ 202 Accepted + bookingId (immediate reply)       │                      Bookings)   │
     └──────────────────────────────────────────────────┤                         ▲        │
                                                        │ 2. PutEvents           │        │
                                                        ▼                         │        │
                                              EventBridge (custom bus + rule)     │        │
                                                        │ 3. route                │        │
                                                        ▼                         │        │
                                     SQS BookingQueue ──4. poll batch──► ProcessorFunction │
                                           │                            5. transaction:    │
                                           └─(3 failures)─► DLQ            CONFIRMED /     │
                                                                           REJECTED ───────┘
```

**Synchronous path.** API Gateway (HTTP API) → `ApiFunction` → DynamoDB. A booking request is saved as `PENDING`, and the app gets **HTTP 202** with a `bookingId` straight away.

**Asynchronous path.** `ApiFunction` publishes a `BookingRequested` event → EventBridge rule → SQS queue → `ProcessorFunction`. One DynamoDB transaction takes a seat and marks the booking **CONFIRMED**, or **REJECTED (SOLD_OUT)** if the event is full. A message that fails 3 times moves to a **dead-letter queue (DLQ)**.

**The app** polls `GET /bookings/{id}` until the status is no longer `PENDING`.

### API

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `GET /events` | List bookable events | `200` | – |
| `POST /bookings` | Request a place. Body: `{"eventId":"evt-001","userRef":"user-1"}` | `202` with `bookingId`, `status: PENDING` | `400`, `404`, `500` |
| `GET /bookings/{bookingId}` | Booking status | `200` with `status`, `requestedAt`, `confirmedAt`, `reason` | `404` |

Optional headers: `X-Run-Id`, which labels experiment runs, and `X-Correlation-Id`.

### Measurement model

Every booking stores six millisecond timestamps, which split the event processing time into five parts that add up exactly to the total:

| Segment | From → to | Meaning |
|---|---|---|
| `T_publish` | `requestedAt` → `publishRequestedAt` | Validation and the PENDING write |
| `T_route` | `publishRequestedAt` → `sqsSentAt` | EventBridge call and routing into SQS |
| `T_queue` | `sqsSentAt` → `sqsFirstReceivedAt` | Waiting in the queue |
| `T_invoke` | `sqsFirstReceivedAt` → `processingStartedAt` | Lambda invocation, including any cold start |
| `T_process` | `processingStartedAt` → `confirmedAt` | Processing up to the confirming write |

API Gateway HTTP APIs do not support AWS X-Ray, so these stored timestamps (plus the gateway access logs) are the main measurement method.

---

## 2. Repository structure

```
serverless-booking/
├── backend/                      AWS SAM back end
│   ├── template.yaml             All infrastructure (tables, API, functions, bus, queues)
│   ├── src/api/app.py            ApiFunction: the 3 routes, event publishing, structured logs
│   ├── src/processor/app.py      ProcessorFunction: seat check, CONFIRMED / REJECTED, retries
│   └── scripts/
│       ├── seed_events.py        Load or reset the 10 sample events
│       ├── smoke_test.sh         End-to-end check of the deployed API
│       └── show_booking.py       Timing breakdown for one booking
├── mobile/                       Flutter app (lib/): events, booking, measurements, CSV export
├── loadtests/                    k6 scripts and experiment tools
│   ├── common.js                 Shared helpers and the 60/30/10 request mix
│   ├── smoke.js                  Pilot: 5 users for 1 minute
│   ├── e1_scalability.js         E1: 10 → 50 → 100 → 200 users, 5 min each
│   ├── e2_burst.js               E2: 200 users at once for 3 min
│   ├── e4_sync_async.js          E4: 50 users, book then poll every 200 ms
│   ├── e3_cold_start.py          E3: forced cold vs warm at 128 / 512 / 1024 MB
│   ├── run_k6.sh                 Runs a k6 script and saves raw/<RUN_ID>/
│   ├── pre_run.sh                Reseed data and check queues, memory and quota
│   └── ec2-role-policy.json      IAM policy for the EC2 load generator
├── analysis/
│   ├── collect_run.py            Download logs and DynamoDB data for one run
│   ├── analyze.py                Build all result tables and charts
│   ├── raw/                      Collected data, one folder per run
│   └── results/                  summary.md, CSV tables and PNG charts
└── docs/
    ├── design.md                 API contract, data model, measurement definitions
    ├── architecture.drawio       Architecture diagram (open in app.diagrams.net)
    └── experiment-log.md         Every deployment, change and test run
```

---

## 3. Prerequisites

| Tool | Version used | Check |
|---|---|---|
| AWS account | – | IAM user with admin rights (see below) |
| AWS CLI | 2.x | `aws --version` |
| AWS SAM CLI | 1.170+ | `sam --version` |
| Python | **3.12** (matches the Lambda runtime) | `python3.12 --version` |
| Flutter | 3.x (3.47.2 used) | `flutter --version` |
| k6 | 2.x (2.3.0 used) | `k6 version` |

On macOS, the quickest way to install them is:
```bash
brew install awscli aws-sam-cli python@3.12 k6
# Flutter: https://docs.flutter.dev/get-started/install
```

### AWS account set-up (once)

1. **Secure the root account** with multi-factor authentication. Use it only for billing.
2. **Create an IAM user** (IAM → Users → Create user) with **AdministratorAccess**, then create an **access key** for the CLI.
3. Configure the CLI:
   ```bash
   aws configure            # access key, secret, region: eu-west-2, output: json
   aws sts get-caller-identity   # should show .../user/<your-user>, not root
   ```
4. **Create a budget alert**: AWS Budgets → Create budget → Monthly cost budget, for example $10.
5. **Check the Lambda concurrency quota.** This is needed for the 200-user experiments:
   ```bash
   aws lambda get-account-settings --region eu-west-2 --query AccountLimit.ConcurrentExecutions
   ```
   If it is below 1000, request an increase (Service Quotas → AWS Lambda → Concurrent executions → 1000). Approval can take a few days.

> **Never commit access keys.** The CLI stores them in `~/.aws/`, outside this repository.

---

## 4. Deploy the back end

```bash
cd backend
sam build
sam deploy --guided
```

Answer the guided prompts like this:

| Prompt | Answer |
|---|---|
| Stack Name | `booking-dev` |
| AWS Region | `eu-west-2` |
| Parameter FunctionMemorySize | `512` |
| Parameter LogRetentionDays | `30` |
| Confirm changes before deploy | `y` |
| Allow SAM CLI IAM role creation | `Y` |
| Disable rollback | `N` |
| *Function* has no authentication. Is this okay? | `y` (asked for each route) |
| Save arguments to configuration file | `Y` |

When the deploy finishes, the **Outputs** table shows the `ApiUrl`, for example `https://abc123.execute-api.eu-west-2.amazonaws.com`. After the first deploy, `sam build && sam deploy` is enough.

**What gets created:**
- 2 DynamoDB tables (on-demand);
- an HTTP API with 3 routes and access logging;
- 2 Lambda functions (Python 3.12, arm64, 512 MB, X-Ray active);
- an EventBridge bus and rule;
- an SQS queue and a DLQ (visibility timeout 60 s, `maxReceiveCount` 3);
- log groups with 30-day retention.

---

## 5. Seed data and smoke test

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install boto3

python scripts/seed_events.py           # 10 events, capacity 1,000,000
./scripts/smoke_test.sh                  # end-to-end test
```

The smoke test should show:

```
1) GET /events           -> HTTP 200, events: 10
2) POST /bookings        -> {"bookingId": "b-...", "status": "PENDING", ...}
3) Poll until confirmed  -> status after ~400 ms of polling: CONFIRMED
   server-side breakdown:
     T_publish  11 ms | T_route 224 ms | T_queue 7 ms | T_invoke 49 ms | T_total 291 ms
4) Error cases           -> 404, 400, 404
```

The **first run is a cold start**, so `T_invoke` will be around 500 ms. Run it again and it drops to about 40–50 ms.

**Test sold-out rejection:**
```bash
python scripts/seed_events.py --capacity 1
./scripts/smoke_test.sh        # CONFIRMED (takes the last seat)
./scripts/smoke_test.sh        # REJECTED, reason SOLD_OUT
python scripts/seed_events.py  # reset
```

**Look at one booking's timing:**
```bash
python scripts/show_booking.py <bookingId>
```

---

## 6. Run the Flutter app

```bash
cd mobile
flutter pub get
flutter run --release \
  --dart-define=API_BASE_URL=https://<your-api-id>.execute-api.eu-west-2.amazonaws.com \
  --dart-define=RUN_ID=demo
```

- **Android:** `android/app/src/main/AndroidManifest.xml` must contain `<uses-permission android:name="android.permission.INTERNET"/>`. Release builds can't reach the API without it.
- **Use `--release` builds** for any measurement, because debug builds are much slower.
- **Screens:**
  - Events: the list, with a **Book** button on each event.
  - Booking: the status goes from PENDING to CONFIRMED, with the response and completion times shown.
  - **Measurements** (speedometer icon): live p50/p95/p99 times, a benchmark that makes N bookings in a row, and **Export CSV**.
- For the device benchmark used in the dissertation, set `RUN_ID=F1-r1`, run **100 bookings**, export the CSV and save it in `analysis/raw/F1-r1/`.

---

## 7. Run the experiments

| ID | Script | Workload | Duration |
|---|---|---|---|
| E1 | `e1_scalability.js` | 10 → 50 → 100 → 200 users (30 s ramps) | ~22 min |
| E2 | `e2_burst.js` | 200 users at once, after **≥ 15 min idle** | 3 min |
| E3 | `e3_cold_start.py` | 30 cold + 30 warm bookings at 128, 512 and 1024 MB | ~25 min |
| E4 | `e4_sync_async.js` | 50 users: book, then poll every 200 ms | 5 min |

Each experiment is run **3 times** (`-r1`, `-r2`, `-r3`).

### 7.1 Set up the EC2 load generator (once)

Load is generated from EC2 in the same region, so home-network delay does not affect the results.

1. **IAM role:** IAM → Roles → Create role → AWS service → **EC2**. Name it `k6-runner-role`, then add an inline policy from `loadtests/ec2-role-policy.json`. It must include `lambda:GetFunction`, `lambda:GetFunctionConfiguration`, `lambda:UpdateFunctionConfiguration` and `cloudformation:DescribeStacks`.
2. **Launch an instance:** Amazon Linux 2023 (**Arm**), `t4g.small`, a new key pair `k6-key`, SSH allowed from **My IP** only, and IAM instance profile `k6-runner-role`.
3. **Install the tools** on the instance:
   ```bash
   ssh -i ~/.ssh/k6-key.pem ec2-user@<public-dns>
   K6V=v2.3.0
   curl -sSL -o k6.tgz https://github.com/grafana/k6/releases/download/$K6V/k6-$K6V-linux-arm64.tar.gz
   tar xzf k6.tgz && sudo mv k6-$K6V-linux-arm64/k6 /usr/local/bin/ && k6 version
   sudo dnf install -y python3-pip && pip3 install --user boto3
   ```
4. **Copy the scripts** from your laptop:
   ```bash
   scp -i ~/.ssh/k6-key.pem -r loadtests ec2-user@<public-dns>:
   ```

### 7.2 Before every run (laptop)

```bash
cd backend && source .venv/bin/activate && ../loadtests/pre_run.sh
```
Check that both queues show `0 0`, memory is 512 MB and the concurrency limit is 1000. Leave at least 10 minutes between runs, and at least 15 minutes before an E2 run.

### 7.3 Run (on EC2)

```bash
cd ~/loadtests
export BASE_URL=https://<your-api-id>.execute-api.eu-west-2.amazonaws.com

./run_k6.sh smoke.js k6-pilot            # pilot first

# one cycle (repeat with -r2 and -r3); E2 first so it always follows a quiet period
./run_k6.sh e2_burst.js       E2-r1      # then wait 10 min
./run_k6.sh e4_sync_async.js  E4-r1      # then wait 10 min
./run_k6.sh e1_scalability.js E1-r1      # then wait 15 min

# cold-start experiment, after all cycles
python3 e3_cold_start.py --run-id E3-r1 --out raw/E3-r1/e3_client.csv
```

`run_k6.sh` writes `raw/<RUN_ID>/k6.csv.gz`, `k6_summary.txt` and `meta.txt` (with the start and end times), and refuses to overwrite an existing run. `e3_cold_start.py` always sets memory back to 512 MB when it finishes.

---

## 8. Collect and analyse results

### 8.1 Copy the k6 output from EC2 to your laptop

```bash
cd ~/Projects/serverless-booking
scp -i ~/.ssh/k6-key.pem -r "ec2-user@<public-dns>:loadtests/raw/*" analysis/raw/
```
Use `loadtests/raw/...` with **no `~/`**, because recent macOS `scp` cannot expand `~` on Amazon Linux.

### 8.2 Collect the server-side data for each run (laptop)

```bash
source backend/.venv/bin/activate
cat analysis/raw/E1-r1/meta.txt          # start_utc and end_utc
python analysis/collect_run.py --run-id E1-r1 \
  --start <start_utc> --end <end_utc> --out analysis/raw/E1-r1
```
For **E3** runs, use the first and last `startEpochMs` values from `e3_client.csv` as `--start` and `--end`:
```bash
cut -d, -f5 analysis/raw/E3-r1/e3_client.csv | sed -n '2p;$p'
```

Each run folder then contains `api_report.csv`, `processor_report.csv`, `api_requests.csv`, `processor_events.csv`, `gateway_access.csv` and `bookings.csv`. Large windows are split automatically to stay under the CloudWatch Logs Insights limit of 10,000 rows per query.

### 8.3 Build the tables and charts

```bash
pip install pandas matplotlib
python analysis/analyze.py
```
Outputs in `analysis/results/`:
- `summary.md`, with all result tables;
- per-run and summary CSV files;
- `cost.csv`;
- the charts: `fig_e1_latency.png`, `fig_e1_throughput.png`, `fig_e2_burst.png`, `fig_e3_completion.png`, `fig_e3_init.png`, `fig_e4_sync_async.png` and `fig_e4_breakdown.png`.

Percentiles use the nearest-rank method. Summaries are the mean of the runs, with the minimum and maximum across runs. **Retried bookings** (SQS receive count above 1) are reported separately, so that their 60-second delays don't distort the typical case. Before reporting costs, check the unit prices in the `PRICES` list at the top of `analyze.py` against the AWS pricing pages.

---

## 9. Key results

Mean of 3 runs. Load was generated from EC2 in eu-west-2, using Python 3.12 on arm64.

| Finding | Result |
|---|---|
| **Scalability (E1)** | p50 about 21 ms and p95 36–39 ms from 10 to 200 users; throughput grew linearly to **195 req/s**; **0% errors** |
| **Burst (E2)** | About 200 API cold starts in the first second; p99 513 ms in the first 30 s; recovered within about 2 s; 0% errors |
| **Cold starts (E3)** | Booking completion: cold 1,264 ms vs warm 262 ms at 512 MB (**about 5× slower**); 128 MB was worst (1,877 ms); 1024 MB added almost nothing |
| **Sync vs async (E4)** | API reply 33.5 ms; server confirmation 132 ms; client sees it after 252 ms; **EventBridge → SQS routing = 64%** of processing time |
| **Reliability** | 4,366 DynamoDB `TransactionConflict` errors on "hot" seat counters, rising with booking rate (0.2% → 2.7%, and about 5.7% in bursts). Each was retried after the **60 s SQS visibility timeout**. 3 of about 165,000 bookings were never confirmed (caught by the DLQ) |
| **Mobile device (F1)** | 100 bookings, 0 errors; median completion 601 ms (dominated by the 500 ms polling interval) |
| **Cost** | About **US$0.01 per 1,000 bookings** (estimate) |

**Main lesson:** the typical case is excellent. The worst cases come from how services interact: transaction conflicts combined with queue retry timing. Retrying transient conflicts inside the function with a short back-off, or avoiding hot counters, would remove the 60-second tail.

---

## 10. Costs and clean-up

Every service is pay-per-use, so an idle deployment costs almost nothing. The full set of 13 experiment runs cost **well under US$5**, plus a few cents for the EC2 instance.

When you have finished:
```bash
# 1. Terminate the EC2 load generator (EC2 console → Instances → Terminate)
# 2. Delete the stack (tables, functions, queues, API, bus)
cd backend && sam delete --stack-name booking-dev
# 3. Optionally delete the IAM role k6-runner-role and the CLI access key
```
`sam delete` removes the DynamoDB tables and their data, so **export or collect your results first**.

---

## 11. Troubleshooting

| Problem | Cause and fix |
|---|---|
| `zsh: command not found: sam` | Install the SAM CLI (`brew install aws-sam-cli`), then open a new terminal |
| `sam build` fails with a Python version error | Install Python **3.12** (`brew install python@3.12`); SAM looks for `python3.12` |
| The Console region selector is locked on "Global" | Normal on IAM pages. Open a regional service such as Lambda, then choose **eu-west-2** |
| A booking stays `PENDING` | Look for `processor_error` lines in `/aws/lambda/booking-dev-processor` (CloudWatch Logs Insights) and check the DLQ |
| `POST /bookings` returns 500 | The event could not be published. Look for `api_error` lines in `/aws/lambda/booking-dev-api` |
| The Flutter release build cannot connect | Add the `INTERNET` permission to the Android manifest |
| E3 fails with `AccessDeniedException ... lambda:GetFunction` | Add `lambda:GetFunction` to the EC2 role policy, then run again |
| E3 fails with `ResourceConflictException: update in progress` | A previous update was still applying. Wait a minute and run again; the script restores memory to 512 MB |
| `scp: No such file or directory` with `~/...` | Remove the `~/` from the remote path (`host:loadtests/raw/...`) |
| E1 or E2 throttled (429) or many errors | The Lambda concurrency quota is too low. Request 1000 (see Prerequisites) |
| `analyze.py` says "E1: no runs found" | `k6.csv.gz` or `meta.txt` is missing from `analysis/raw/E1-r*`. Copy them from EC2 |
| `pip install` is refused on macOS | Use the virtual environment (`python3.12 -m venv .venv`) |

---

## 12. Known limitations

- One provider, region, runtime and application (AWS eu-west-2, Python 3.12 on arm64, campus event booking).
- Synthetic workload (a fixed request mix and 1 s think time), at a maximum of 200 concurrent users.
- Polling adds up to one polling interval of error to client completion times.
- Small clock differences between AWS services may affect segments of only a few milliseconds.
- In the dissertation dataset, E3 server-side data (Init Duration) was collected for run 1 only.
- Cost figures are estimates based on list prices and estimated SQS and DynamoDB request counts.

---

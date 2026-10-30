# Mobile client (Flutter)

A lightweight campus event-booking app that acts as the test platform for the serverless back end.
Every API call is timed with a `Stopwatch` and stored as a CSV row (see `lib/metrics/timing_recorder.dart`).

```
lib/
  main.dart                       # app entry, checks API_BASE_URL is set
  config.dart                     # --dart-define settings, polling interval (500 ms), timeouts
  models.dart                     # EventItem, Booking
  api/booking_api.dart            # HTTP client with timing for every call + bookAndWait()
  metrics/timing_recorder.dart    # in-memory records, CSV export, p50/p95/p99 summary
  screens/events_screen.dart      # GET /events list, "Book" button
  screens/booking_status_screen.dart  # POST /bookings, then poll status until CONFIRMED/REJECTED
  screens/metrics_screen.dart     # live summary table, sequential benchmark, CSV export
```

## Run (release build for measurements)

```bash
flutter run --release \
  --dart-define=API_BASE_URL=https://zx1b39r9w8.execute-api.eu-west-2.amazonaws.com \
  --dart-define=RUN_ID=F1-r1
```
Change `RUN_ID` for every run (e.g. `F1-r1`, `F1-r2`, `F-cold-r1`) and record it in `docs/experiment-log.md`.

## CSV columns

| Column | Meaning |
|---|---|
| runId | value of `RUN_ID` |
| seq | order of the measurement in this app session |
| startEpochMs | client wall clock when the request started (epoch ms) |
| endpoint | `GET /events`, `POST /bookings`, `GET /bookings/{id}` or `BOOKING_COMPLETION` |
| httpStatus | HTTP status code (empty on timeout or network error) |
| durationMs | client-side Stopwatch, includes connection set-up (design.md 5.1) |
| bookingId | links client rows to server-side DynamoDB records and logs |
| correlationId | `X-Correlation-Id` response header |
| bookingStatus | status in the response body, if any |
| pollCount | `BOOKING_COMPLETION` rows only: number of status checks |
| error | `HTTP 4xx/5xx`, `TIMEOUT`, `COMPLETION_TIMEOUT` or an exception type |

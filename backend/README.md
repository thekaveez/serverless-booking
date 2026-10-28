# Backend (AWS SAM)

Synchronous path: HTTP API → ApiFunction → DynamoDB.
Asynchronous path: ApiFunction → EventBridge → SQS (+ DLQ) → ProcessorFunction → DynamoDB.
Python 3.12, arm64.

```
backend/
  template.yaml            # infrastructure as code
  src/api/app.py           # ApiFunction handler (3 routes)
  src/api/requirements.txt # empty: boto3 is provided by the Lambda runtime
  src/processor/app.py     # ProcessorFunction (SQS consumer)
  scripts/show_booking.py  # timing breakdown for one booking
  scripts/seed_events.py   # seed / reset the Events table
  scripts/smoke_test.sh    # curl checks against the deployed API
```

Deploy:   `sam build && sam deploy` (use `--guided` the first time)
Seed:     `python scripts/seed_events.py`
Test:     `./scripts/smoke_test.sh`
Remove:   `sam delete --stack-name booking-dev`

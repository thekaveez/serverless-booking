"""ProcessorFunction - asynchronous booking processor.

Triggered by SQS (BookingQueue), which receives BookingRequested events from EventBridge.
For each message it atomically:
  1. decrements Events.seatsAvailable if seatsAvailable > 0, and
  2. moves the booking from PENDING to CONFIRMED, storing timestamps t1-t5.
If the event is sold out, the booking becomes REJECTED (reason SOLD_OUT).
If the booking is no longer PENDING, the message is a duplicate delivery and is skipped (idempotency).

Timestamps are Unix epoch milliseconds (UTC). See docs/design.md, sections 4 and 5.
"""

import json
import os
import time

import boto3
from botocore.exceptions import ClientError

EVENTS_TABLE = os.environ["EVENTS_TABLE"]
BOOKINGS_TABLE = os.environ["BOOKINGS_TABLE"]

_ddb = boto3.client("dynamodb")
_is_cold_start = True


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def _n(value) -> dict:
    return {"N": str(int(value))}


def _log(**fields):
    print(json.dumps({"type": "booking_processed", **fields}))


def _process_record(record, cold_start, memory_mb):
    t4 = now_ms()  # processingStartedAt
    attrs = record.get("attributes", {})
    t2 = int(attrs.get("SentTimestamp", 0))                    # sqsSentAt
    t3 = int(attrs.get("ApproximateFirstReceiveTimestamp", 0))  # sqsFirstReceivedAt
    receive_count = int(attrs.get("ApproximateReceiveCount", 1))

    envelope = json.loads(record["body"])
    detail = envelope["detail"]
    booking_id = detail["bookingId"]
    event_id = detail["eventId"]
    t0 = int(detail["requestedAt"])
    t1 = int(detail.get("publishRequestedAt", t0))
    run_id = detail.get("runId", "none")

    timing_values = {
        ":t1": _n(t1), ":t2": _n(t2), ":t3": _n(t3), ":t4": _n(t4),
        ":rc": _n(receive_count), ":cold": {"BOOL": cold_start}, ":mem": _n(memory_mb),
        ":pending": {"S": "PENDING"},
    }
    timing_set = ("publishRequestedAt = :t1, sqsSentAt = :t2, sqsFirstReceivedAt = :t3, "
                  "processingStartedAt = :t4, receiveCount = :rc, coldStart = :cold, "
                  "processorMemoryMb = :mem, confirmedAt = :t5")

    t5 = now_ms()  # confirmedAt: the committing write is issued now
    commit_start = time.perf_counter()
    outcome, reason = "CONFIRMED", None
    try:
        _ddb.transact_write_items(TransactItems=[
            {"Update": {
                "TableName": EVENTS_TABLE,
                "Key": {"eventId": {"S": event_id}},
                "UpdateExpression": "SET seatsAvailable = seatsAvailable - :one",
                "ConditionExpression": "seatsAvailable > :zero",
                "ExpressionAttributeValues": {":one": _n(1), ":zero": _n(0)},
            }},
            {"Update": {
                "TableName": BOOKINGS_TABLE,
                "Key": {"bookingId": {"S": booking_id}},
                "UpdateExpression": f"SET #s = :confirmed, {timing_set}",
                "ConditionExpression": "#s = :pending",
                "ExpressionAttributeNames": {"#s": "status"},
                "ExpressionAttributeValues": {**timing_values, ":t5": _n(t5),
                                              ":confirmed": {"S": "CONFIRMED"}},
            }},
        ])
    except ClientError as err:
        if err.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        codes = [r.get("Code") for r in err.response.get("CancellationReasons", [])]
        booking_check = codes[1] if len(codes) > 1 else None
        seats_check = codes[0] if codes else None

        if booking_check == "ConditionalCheckFailed":
            outcome = "DUPLICATE_SKIPPED"   # already processed (at-least-once delivery)
        elif seats_check == "ConditionalCheckFailed":
            outcome, reason = "REJECTED", "SOLD_OUT"
            t5 = now_ms()
            try:
                _ddb.update_item(
                    TableName=BOOKINGS_TABLE,
                    Key={"bookingId": {"S": booking_id}},
                    UpdateExpression=f"SET #s = :rejected, reason = :reason, {timing_set}",
                    ConditionExpression="#s = :pending",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={**timing_values, ":t5": _n(t5),
                                               ":rejected": {"S": "REJECTED"},
                                               ":reason": {"S": "SOLD_OUT"}},
                )
            except ClientError as err2:
                if err2.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                outcome = "DUPLICATE_SKIPPED"
        else:
            raise  # e.g. TransactionConflict -> let SQS retry this message
    commit_ms = round((time.perf_counter() - commit_start) * 1000, 2)

    _log(bookingId=booking_id, eventId=event_id, outcome=outcome, reason=reason, runId=run_id,
         coldStart=cold_start, memoryMb=memory_mb, receiveCount=receive_count, commitMs=commit_ms,
         tPublish=t1 - t0, tRoute=t2 - t1, tQueue=t3 - t2, tInvoke=t4 - t3, tProcess=t5 - t4,
         tTotal=t5 - t0)


def handler(event, context):
    global _is_cold_start
    cold_start, _is_cold_start = _is_cold_start, False
    memory_mb = int(context.memory_limit_in_mb)

    failures = []
    for record in event.get("Records", []):
        try:
            # Every record in a cold invocation waited for the cold start, so all are flagged.
            _process_record(record, cold_start, memory_mb)
        except Exception as exc:  # noqa: BLE001 - report the single message as failed
            print(json.dumps({"type": "processor_error", "messageId": record.get("messageId"),
                              "error": repr(exc), "requestId": context.aws_request_id}))
            failures.append({"itemIdentifier": record["messageId"]})

    # Partial batch response: only failed messages return to the queue (then the DLQ after 3 tries).
    return {"batchItemFailures": failures}

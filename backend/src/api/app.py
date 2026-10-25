"""ApiFunction - synchronous request path.

Routes (API Gateway HTTP API, payload format 2.0):
  GET  /events                 -> list bookable events
  POST /bookings               -> create a PENDING booking, publish BookingRequested, return 202
  GET  /bookings/{bookingId}   -> current booking status

Timestamps are Unix epoch milliseconds (UTC). See docs/design.md, sections 4 and 5.
"""

import base64
import json
import os
import time
import uuid
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

EVENTS_TABLE = os.environ["EVENTS_TABLE"]
BOOKINGS_TABLE = os.environ["BOOKINGS_TABLE"]
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "")  # empty until Step 3

# Created once per execution environment (re-used across warm invocations).
_dynamodb = boto3.resource("dynamodb")
_events = _dynamodb.Table(EVENTS_TABLE)
_bookings = _dynamodb.Table(BOOKINGS_TABLE)
_eventbridge = boto3.client("events") if EVENT_BUS_NAME else None

_is_cold_start = True


def now_ms() -> int:
    return time.time_ns() // 1_000_000


# ---------- helpers ----------

def _json_default(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Not serialisable: {type(value)}")


def _response(status, body, correlation_id):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "X-Correlation-Id": correlation_id,
        },
        "body": json.dumps(body, default=_json_default),
    }


def _error(status, code, message, correlation_id):
    return _response(status, {"error": code, "message": message}, correlation_id)


def _parse_body(event):
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    return json.loads(raw) if raw else {}


# ---------- route handlers ----------

def list_events(ctx):
    items, kwargs = [], {}
    while True:
        page = _events.scan(**kwargs)
        items.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    items.sort(key=lambda e: e.get("startsAt", 0))
    return _response(200, {"events": items, "count": len(items)}, ctx["correlationId"])


def create_booking(event, ctx):
    t0 = ctx["t0"]  # requestedAt: handler received the request

    try:
        body = _parse_body(event)
    except (ValueError, UnicodeDecodeError):
        return _error(400, "VALIDATION_ERROR", "Body must be valid JSON", ctx["correlationId"])

    event_id = body.get("eventId")
    user_ref = body.get("userRef") or "user-anon"
    if not isinstance(event_id, str) or not event_id.strip():
        return _error(400, "VALIDATION_ERROR", "eventId is required", ctx["correlationId"])
    if not isinstance(user_ref, str) or len(user_ref) > 64:
        return _error(400, "VALIDATION_ERROR", "userRef must be a string (max 64 chars)", ctx["correlationId"])

    found = _events.get_item(Key={"eventId": event_id}, ProjectionExpression="eventId")
    if "Item" not in found:
        return _error(404, "EVENT_NOT_FOUND", f"Event {event_id} does not exist", ctx["correlationId"])

    booking_id = f"b-{uuid.uuid4()}"
    correlation_id = ctx["headerCorrelationId"] or booking_id
    ctx["correlationId"] = correlation_id
    ctx["bookingId"] = booking_id

    _bookings.put_item(
        Item={
            "bookingId": booking_id,
            "eventId": event_id,
            "userRef": user_ref,
            "status": "PENDING",
            "requestedAt": t0,
            "runId": ctx["runId"],
            "correlationId": correlation_id,
        },
        ConditionExpression="attribute_not_exists(bookingId)",
    )

    if _eventbridge is not None:
        publish_requested_at = now_ms()  # t1
        detail = {
            "schemaVersion": 1,
            "bookingId": booking_id,
            "eventId": event_id,
            "userRef": user_ref,
            "requestedAt": t0,
            "publishRequestedAt": publish_requested_at,
            "correlationId": correlation_id,
            "runId": ctx["runId"],
        }
        failed = False
        try:
            result = _eventbridge.put_events(
                Entries=[{
                    "Source": "booking.api",
                    "DetailType": "BookingRequested",
                    "EventBusName": EVENT_BUS_NAME,
                    "Detail": json.dumps(detail),
                }]
            )
            failed = result.get("FailedEntryCount", 0) > 0
        except ClientError:
            failed = True

        if failed:
            # Do not leave the booking stuck in PENDING; record the failure.
            _bookings.update_item(
                Key={"bookingId": booking_id},
                UpdateExpression="SET #s = :s, reason = :r, confirmedAt = :t",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":s": "REJECTED", ":r": "PUBLISH_FAILED", ":t": now_ms()},
            )
            return _error(500, "INTERNAL_ERROR", "Could not publish booking event", correlation_id)

    return _response(
        202,
        {"bookingId": booking_id, "status": "PENDING", "requestedAt": t0},
        correlation_id,
    )


def get_booking(event, ctx):
    booking_id = (event.get("pathParameters") or {}).get("bookingId", "")
    found = _bookings.get_item(Key={"bookingId": booking_id})
    item = found.get("Item")
    if not item:
        return _error(404, "BOOKING_NOT_FOUND", f"Booking {booking_id} does not exist", ctx["correlationId"])
    ctx["bookingId"] = booking_id
    body = {
        "bookingId": item["bookingId"],
        "eventId": item["eventId"],
        "status": item["status"],
        "requestedAt": item.get("requestedAt"),
        "confirmedAt": item.get("confirmedAt"),
        "reason": item.get("reason"),
    }
    return _response(200, body, ctx["correlationId"])


# ---------- entry point ----------

def handler(event, context):
    global _is_cold_start
    t0 = now_ms()
    cold_start, _is_cold_start = _is_cold_start, False

    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    header_corr = headers.get("x-correlation-id")
    ctx = {
        "t0": t0,
        "runId": headers.get("x-run-id", "none"),
        "headerCorrelationId": header_corr,
        "correlationId": header_corr or context.aws_request_id,
        "bookingId": None,
    }
    route = event.get("routeKey", "")

    try:
        if route == "GET /events":
            response = list_events(ctx)
        elif route == "POST /bookings":
            response = create_booking(event, ctx)
        elif route == "GET /bookings/{bookingId}":
            response = get_booking(event, ctx)
        else:
            response = _error(404, "NOT_FOUND", f"No route {route}", ctx["correlationId"])
    except Exception as exc:  # noqa: BLE001 - every failure must be logged and counted
        print(json.dumps({"type": "api_error", "route": route, "error": repr(exc),
                          "requestId": context.aws_request_id, "runId": ctx["runId"]}))
        response = _error(500, "INTERNAL_ERROR", "Unexpected error", ctx["correlationId"])

    # One structured log line per request -> queried with CloudWatch Logs Insights.
    print(json.dumps({
        "type": "api_request",
        "route": route,
        "status": response["statusCode"],
        "handlerMs": now_ms() - t0,
        "coldStart": cold_start,
        "memoryMb": int(context.memory_limit_in_mb),
        "runId": ctx["runId"],
        "correlationId": ctx["correlationId"],
        "bookingId": ctx["bookingId"],
        "requestId": context.aws_request_id,
    }))
    return response

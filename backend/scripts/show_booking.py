"""Print a booking's stored timestamps and the T_publish ... T_total breakdown (design.md 5.2).

Usage: python scripts/show_booking.py <bookingId> [--stack booking-dev]
"""
import argparse
import boto3

SEGMENTS = [("T_publish", "requestedAt", "publishRequestedAt"),
            ("T_route", "publishRequestedAt", "sqsSentAt"),
            ("T_queue", "sqsSentAt", "sqsFirstReceivedAt"),
            ("T_invoke", "sqsFirstReceivedAt", "processingStartedAt"),
            ("T_process", "processingStartedAt", "confirmedAt"),
            ("T_total", "requestedAt", "confirmedAt")]

p = argparse.ArgumentParser()
p.add_argument("booking_id"); p.add_argument("--stack", default="booking-dev")
p.add_argument("--region", default="eu-west-2")
a = p.parse_args()
item = boto3.resource("dynamodb", region_name=a.region).Table(f"{a.stack}-bookings") \
    .get_item(Key={"bookingId": a.booking_id}).get("Item")
if not item:
    raise SystemExit("Booking not found")
print(f"status={item['status']} reason={item.get('reason')} coldStart={item.get('coldStart')} "
      f"receiveCount={item.get('receiveCount')}")
for name, start, end in SEGMENTS:
    if start in item and end in item:
        print(f"  {name:<10} {int(item[end]) - int(item[start]):>6} ms")

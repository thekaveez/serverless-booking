"""Seed (or reset) the Events table.

Usage:
  python scripts/seed_events.py                      # stack booking-dev, capacity 1,000,000
  python scripts/seed_events.py --capacity 5         # small capacity to test SOLD_OUT rejections
  python scripts/seed_events.py --stack booking-dev --count 10

Running it again resets seatsAvailable to capacity (do this before every experiment run).
"""

import argparse
from datetime import datetime, timedelta, timezone

import boto3

EVENT_NAMES = [
    ("Cloud Computing Guest Lecture", "Paisley Campus, Room A101"),
    ("Serverless Workshop", "Paisley Campus, Lab E205"),
    ("Careers Fair 2026", "Paisley Campus, Main Hall"),
    ("Flutter Meetup", "Glasgow Campus, Room G12"),
    ("AI and Ethics Panel", "Lanarkshire Campus, Lecture Theatre 1"),
    ("Hackathon Kick-off", "Paisley Campus, Library Hub"),
    ("Cyber Security Talk", "Ayr Campus, Room 1.04"),
    ("DevOps Bootcamp", "Glasgow Campus, Lab G3"),
    ("Data Visualisation Seminar", "Paisley Campus, Room D110"),
    ("End of Term Social", "Paisley Campus, Student Union"),
]


def table_from_stack(stack_name: str, region: str) -> str:
    cfn = boto3.client("cloudformation", region_name=region)
    outputs = cfn.describe_stacks(StackName=stack_name)["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in outputs if o["OutputKey"] == "EventsTableName")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stack", default="booking-dev")
    parser.add_argument("--region", default="eu-west-2")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--capacity", type=int, default=1_000_000)
    args = parser.parse_args()

    table_name = table_from_stack(args.stack, args.region)
    table = boto3.resource("dynamodb", region_name=args.region).Table(table_name)

    base = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    with table.batch_writer(overwrite_by_pkeys=["eventId"]) as batch:
        for i, (name, venue) in enumerate(EVENT_NAMES[: args.count], start=1):
            batch.put_item(Item={
                "eventId": f"evt-{i:03d}",
                "name": name,
                "venue": venue,
                "startsAt": int((base + timedelta(days=i)).timestamp() * 1000),
                "capacity": args.capacity,
                "seatsAvailable": args.capacity,
            })
    print(f"Seeded {min(args.count, len(EVENT_NAMES))} events into {table_name} "
          f"(capacity {args.capacity}).")


if __name__ == "__main__":
    main()

"""Collect the server-side data for one experiment run into CSV files.

Writes to <out>/ :
  api_report.csv         Lambda REPORT lines for ApiFunction (duration, billed, memory, initDuration)
  processor_report.csv   Lambda REPORT lines for ProcessorFunction
  api_requests.csv       ApiFunction structured logs (type=api_request) for this run
  processor_events.csv   ProcessorFunction structured logs (booking_processed / processor_error)
  gateway_access.csv     API Gateway access logs (responseLatency, integrationLatency, status)
  bookings.csv           DynamoDB Bookings items whose runId starts with --run-id (t0..t5 timestamps)

CloudWatch Logs Insights returns at most 10,000 rows per query, so the time window is split
into chunks, and any chunk that hits the limit is split again automatically.

Usage (from backend/.venv or any Python with boto3):
  python analysis/collect_run.py --run-id E1-r1 \
      --start 2026-11-14T10:00:00Z --end 2026-11-14T10:25:00Z --out analysis/raw/E1-r1
--end is padded by 2 minutes by default, so late asynchronous completions are included.
"""

import argparse
import csv
import os
import time
from datetime import datetime, timedelta, timezone

import boto3
from decimal import Decimal

from boto3.dynamodb.conditions import Attr

LIMIT = 10_000

QUERIES = {
    "api_report.csv": ("api", """
        filter @type = "REPORT"
        | fields @timestamp, @requestId, @duration, @billedDuration, @memorySize,
                 @maxMemoryUsed, @initDuration"""),
    "processor_report.csv": ("processor", """
        filter @type = "REPORT"
        | fields @timestamp, @requestId, @duration, @billedDuration, @memorySize,
                 @maxMemoryUsed, @initDuration"""),
    "api_requests.csv": ("api", """
        filter type = "api_request" and runId like /^{run}/
        | fields @timestamp, route, status, handlerMs, coldStart, memoryMb, runId,
                 correlationId, bookingId, requestId"""),
    "processor_events.csv": ("processor", """
        filter (type = "booking_processed" and runId like /^{run}/) or type = "processor_error"
        | fields @timestamp, type, bookingId, eventId, outcome, reason, runId, coldStart,
                 memoryMb, receiveCount, commitMs, tPublish, tRoute, tQueue, tInvoke,
                 tProcess, tTotal, messageId, error"""),
    "gateway_access.csv": ("gateway", """
        fields @timestamp, requestId, requestTime, routeKey, status, responseLatency,
               integrationLatency, integrationStatus"""),
}


def parse_time(s: str) -> datetime:
    if s.isdigit():
        return datetime.fromtimestamp(int(s) / (1000 if len(s) > 10 else 1), timezone.utc)
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def run_query(logs, group, query, start, end):
    qid = logs.start_query(logGroupName=group, startTime=int(start.timestamp()),
                           endTime=int(end.timestamp()), queryString=query + f"\n| limit {LIMIT}",
                           limit=LIMIT)["queryId"]
    while True:
        res = logs.get_query_results(queryId=qid)
        if res["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
            break
        time.sleep(1)
    if res["status"] != "Complete":
        raise RuntimeError(f"Query {res['status']} on {group}")
    return [{f["field"]: f["value"] for f in row} for row in res["results"]]


def query_window(logs, group, query, start, end, chunk_s=300):
    """Split [start, end) into chunks; split again any chunk that returns LIMIT rows."""
    rows, t = [], start
    while t < end:
        t2 = min(t + timedelta(seconds=chunk_s), end)
        part = run_query(logs, group, query, t, t2)
        if len(part) >= LIMIT and (t2 - t).total_seconds() > 2:
            rows.extend(query_window(logs, group, query, t, t2, chunk_s=max(1, chunk_s // 4)))
        else:
            rows.extend(part)
        t = t2
    return rows


def dedupe(rows):
    """Chunk boundaries can overlap by up to one second; @ptr identifies each log event."""
    seen, out = set(), []
    for r in rows:
        ptr = r.pop("@ptr", None)
        if ptr is None or ptr not in seen:
            seen.add(ptr)
            out.append(r)
    return out


def _plain(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def write_csv(path, rows):
    fields = sorted({k for r in rows for k in r}) if rows else ["empty"]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"  {os.path.basename(path):<22} {len(rows):>7} rows")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run-id", required=True, help="runId prefix, e.g. E1-r1 or E3-r1")
    p.add_argument("--start", required=True, help="ISO time (UTC) or epoch s/ms")
    p.add_argument("--end", required=True, help="ISO time (UTC) or epoch s/ms")
    p.add_argument("--pad-minutes", type=int, default=2)
    p.add_argument("--out", required=True)
    p.add_argument("--stack", default="booking-dev")
    p.add_argument("--region", default="eu-west-2")
    a = p.parse_args()

    start = parse_time(a.start)
    end = parse_time(a.end) + timedelta(minutes=a.pad_minutes)
    os.makedirs(a.out, exist_ok=True)
    groups = {
        "api": f"/aws/lambda/{a.stack}-api",
        "processor": f"/aws/lambda/{a.stack}-processor",
        "gateway": f"/aws/apigateway/{a.stack}-http-api",
    }
    logs = boto3.client("logs", region_name=a.region)

    print(f"Collecting {a.run_id}: {start.isoformat()} -> {end.isoformat()}")
    for filename, (group_key, query) in QUERIES.items():
        rows = dedupe(query_window(logs, groups[group_key], query.format(run=a.run_id), start, end))
        write_csv(os.path.join(a.out, filename), rows)

    table = boto3.resource("dynamodb", region_name=a.region).Table(f"{a.stack}-bookings")
    items, kwargs = [], {"FilterExpression": Attr("runId").begins_with(a.run_id)}
    while True:
        page = table.scan(**kwargs)
        items.extend({k: _plain(v) for k, v in it.items()} for it in page["Items"])
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    write_csv(os.path.join(a.out, "bookings.csv"), items)
    print("Done.")


if __name__ == "__main__":
    main()

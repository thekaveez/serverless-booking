"""E3 - Cold start vs memory size (design.md 5.6 and 6).

For each memory size (128, 512, 1024 MB):
  1. set MemorySize on BOTH functions (ApiFunction and ProcessorFunction);
  2. COLD series: N times -> change the COLD_START_NONCE env var on both functions
     (this discards all warm execution environments), wait until the update finishes,
     then make one booking (POST + poll until CONFIRMED/REJECTED);
  3. WARM series: N bookings in a row with no configuration change.
Memory is restored to 512 MB at the end (also on Ctrl+C or error).

Each booking is labelled with X-Run-Id = <run>-m<memory>-<cold|warm>, so the server-side
data (Init Duration, coldStart flag, T_* breakdown) can be matched to the client rows.

Usage (from the EC2 load generator, or your laptop):
  python3 e3_cold_start.py --run-id E3-r1 --out raw/E3-r1/e3_client.csv
  python3 e3_cold_start.py --run-id E3-pilot --memory 512 --n 3 --out raw/E3-pilot/e3_client.csv
"""

import argparse
import csv
import http.client
import json
import os
import time
import uuid
from urllib.parse import urlparse

import boto3

DEFAULT_MEMORY = 512


def now_ms() -> int:
    return time.time_ns() // 1_000_000


class Api:
    """Keep-alive HTTPS client (re-connects if the connection drops)."""

    def __init__(self, base_url: str):
        u = urlparse(base_url)
        self.host = u.netloc
        self.conn_cls = http.client.HTTPConnection if u.scheme == "http" else http.client.HTTPSConnection
        self.conn = None

    def request(self, method, path, run_id, body=None):
        headers = {"Content-Type": "application/json", "X-Run-Id": run_id}
        payload = json.dumps(body) if body is not None else None
        for attempt in (1, 2):
            if self.conn is None:
                self.conn = self.conn_cls(self.host, timeout=15)
            try:
                start = time.perf_counter()
                self.conn.request(method, path, body=payload, headers=headers)
                res = self.conn.getresponse()
                data = res.read()
                ms = (time.perf_counter() - start) * 1000
                return res.status, json.loads(data or b"{}"), ms
            except (http.client.HTTPException, OSError):
                self.conn.close()
                self.conn = None
                if attempt == 2:
                    raise
        raise RuntimeError("unreachable")


def stack_outputs(stack, region):
    cfn = boto3.client("cloudformation", region_name=region)
    outs = cfn.describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    return {o["OutputKey"]: o["OutputValue"] for o in outs}


def update_functions(lam, functions, memory=None, force_cold=False):
    """Apply memory and/or a new nonce to all functions, then wait for each update."""
    for fn in functions:
        cfg = lam.get_function_configuration(FunctionName=fn)
        kwargs = {"FunctionName": fn}
        if memory is not None and cfg["MemorySize"] != memory:
            kwargs["MemorySize"] = memory
        if force_cold:
            # update_function_configuration REPLACES all variables, so merge with existing ones.
            variables = dict(cfg.get("Environment", {}).get("Variables", {}))
            variables["COLD_START_NONCE"] = uuid.uuid4().hex[:12]
            kwargs["Environment"] = {"Variables": variables}
        if len(kwargs) > 1:
            lam.update_function_configuration(**kwargs)
    waiter = lam.get_waiter("function_updated_v2")
    for fn in functions:
        waiter.wait(FunctionName=fn, WaiterConfig={"Delay": 1, "MaxAttempts": 120})


def one_booking(api, run_id, poll_s, timeout_s):
    start_epoch = now_ms()
    t_start = time.perf_counter()
    status, body, post_ms = api.request(
        "POST", "/bookings", run_id, {"eventId": "evt-001", "userRef": f"user-{run_id}"})
    row = {"startEpochMs": start_epoch, "postStatus": status, "postMs": round(post_ms, 2),
           "bookingId": body.get("bookingId", ""), "finalStatus": "", "polls": 0,
           "completionMs": "", "error": ""}
    if status != 202:
        row["error"] = f"POST {status}"
        return row
    while time.perf_counter() - t_start < timeout_s:
        time.sleep(poll_s)
        s, b, _ = api.request("GET", f"/bookings/{row['bookingId']}", run_id)
        row["polls"] += 1
        if s == 200 and b.get("status") != "PENDING":
            row["finalStatus"] = b["status"]
            row["completionMs"] = round((time.perf_counter() - t_start) * 1000, 2)
            return row
    row["error"] = "COMPLETION_TIMEOUT"
    return row


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run-id", required=True, help="e.g. E3-r1")
    p.add_argument("--out", required=True, help="CSV output path")
    p.add_argument("--stack", default="booking-dev")
    p.add_argument("--region", default="eu-west-2")
    p.add_argument("--memory", type=int, nargs="+", default=[128, 512, 1024])
    p.add_argument("--n", type=int, default=30, help="bookings per series (cold and warm)")
    p.add_argument("--poll-ms", type=int, default=200)
    p.add_argument("--warm-gap-s", type=float, default=1.0, help="pause between warm bookings")
    a = p.parse_args()

    outs = stack_outputs(a.stack, a.region)
    api = Api(outs["ApiUrl"])
    functions = [outs["ApiFunctionName"], outs["ProcessorFunctionName"]]
    lam = boto3.client("lambda", region_name=a.region)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    fields = ["runId", "memoryMb", "kind", "iteration", "startEpochMs", "postStatus", "postMs",
              "bookingId", "finalStatus", "polls", "completionMs", "error"]
    with open(a.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        try:
            for mem in a.memory:
                print(f"\n=== {mem} MB ===")
                update_functions(lam, functions, memory=mem)
                for kind in ("cold", "warm"):
                    run_id = f"{a.run_id}-m{mem}-{kind}"
                    for i in range(1, a.n + 1):
                        if kind == "cold":
                            update_functions(lam, functions, force_cold=True)
                        try:
                            row = one_booking(api, run_id, a.poll_ms / 1000, 15)
                        except Exception as exc:  # noqa: BLE001 - record and continue
                            row = {"error": repr(exc)}
                        row.update(runId=run_id, memoryMb=mem, kind=kind, iteration=i)
                        w.writerow(row)
                        f.flush()
                        print(f"{run_id} #{i:>2}: POST {row.get('postMs', '-')} ms, "
                              f"completion {row.get('completionMs', '-')} ms {row.get('error', '')}")
                        if kind == "warm":
                            time.sleep(a.warm_gap_s)
        finally:
            print(f"\nRestoring memory to {DEFAULT_MEMORY} MB ...")
            update_functions(lam, functions, memory=DEFAULT_MEMORY)
    print(f"Done. Client data: {a.out}")


if __name__ == "__main__":
    main()

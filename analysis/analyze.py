"""Turn all experiment runs into the result tables and charts for the dissertation.

Usage (from the project root, with backend/.venv active):
    pip install pandas matplotlib          # once
    python analysis/analyze.py             # reads analysis/raw, writes analysis/results

Input folders in analysis/raw/ (one per run, named by run ID):
    E1-r1 ... E1-r3   E2-r1 ...   E3-r1 ...   E4-r1 ...   F1-r1 (Flutter CSV)
Each k6 run folder holds k6.csv.gz + meta.txt (from run_k6.sh) and the six CSV files
from collect_run.py. E3 folders hold e3_client.csv + the six CSV files.
Missing experiments are skipped, so the script can be run at any time.

Outputs in analysis/results/:
    e1_per_run.csv, e1_summary.csv, e2_..., e3_..., e4_..., f1_summary.csv, cost.csv
    fig_*.png (charts, 200 dpi, ready for the report)
    summary.md (all key tables in one file)

Percentiles use the nearest-rank method (same as the Flutter app).
Across repetitions, the summary tables give the mean of the per-run values, with
min and max across runs, so run-to-run variation is visible.
"""

import argparse
import glob
import math
import os
import re
from datetime import datetime, timezone

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

# --------------------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------------------
E1_STEPS = [10, 50, 100, 200]
E1_RAMP_S, E1_HOLD_S = 30, 300
E2_BURST_S = 30
SEGMENTS = ["tPublish", "tRoute", "tQueue", "tInvoke", "tProcess"]
SEGMENT_LABELS = {"tPublish": "Publish (API + write)", "tRoute": "EventBridge to SQS",
                  "tQueue": "Wait in queue", "tInvoke": "Lambda invoke",
                  "tProcess": "Processing"}

# AWS list prices used for the cost estimate (USD). CHECK these on the AWS pricing pages
# for eu-west-2 on the day you write the report, update them here, and state the date.
PRICES = {
    "lambda_gb_s_arm": 0.0000133334,   # per GB-second, arm64
    "lambda_request": 0.20 / 1e6,      # per invocation
    "apigw_http_request": 1.00 / 1e6,  # HTTP API, per request (first 300M)
    "eventbridge_event": 1.00 / 1e6,   # custom events published
    "sqs_request": 0.40 / 1e6,         # standard queue, per request
    "ddb_wru": 0.625 / 1e6,            # on-demand write request unit
    "ddb_rru": 0.125 / 1e6,            # on-demand read request unit
}
PRICES_NOTE = "List prices entered in analyze.py (PRICES); verify for eu-west-2 and state the date checked."

# Chart style (validated reference palette, light mode)
C1, C2, C3, C4, C5 = "#257de0", "#f47230", "#00b894", "#f2a600", "#6a4ce2"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2,
    "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "axes.spines.top": False, "axes.spines.right": False, "axes.titlesize": 11,
    "axes.titleweight": "bold", "axes.titlecolor": INK, "legend.frameon": False,
    "figure.dpi": 100, "axes.axisbelow": True, "savefig.dpi": 200, "savefig.bbox": "tight",
})


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------
def pctl(values, p):
    """Nearest-rank percentile."""
    v = np.sort(np.asarray(pd.Series(values).dropna(), dtype=float))
    if len(v) == 0:
        return np.nan
    rank = max(1, math.ceil(p / 100 * len(v)))
    return float(v[rank - 1])


def stats(values, prefix=""):
    s = pd.Series(values).dropna().astype(float)
    return {f"{prefix}n": len(s), f"{prefix}mean": s.mean() if len(s) else np.nan,
            f"{prefix}p50": pctl(s, 50), f"{prefix}p95": pctl(s, 95), f"{prefix}p99": pctl(s, 99),
            f"{prefix}max": s.max() if len(s) else np.nan}


def run_dirs(raw, prefix):
    return sorted(d for d in glob.glob(os.path.join(raw, f"{prefix}-r*")) if os.path.isdir(d))


def read_csv(path):
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return pd.DataFrame()
    df = pd.read_csv(path)
    return pd.DataFrame() if list(df.columns) == ["empty"] else df


def read_meta(run_dir):
    meta = {}
    path = os.path.join(run_dir, "meta.txt")
    if os.path.exists(path):
        for line in open(path):
            if "=" in line:
                k, v = line.strip().split("=", 1)
                meta[k] = v
    return meta


def utc_epoch(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()


def logs_epoch(series):
    """CloudWatch '@timestamp' strings (UTC) -> epoch seconds."""
    return pd.to_datetime(series, utc=True).astype("int64") / 1e9


def load_k6(run_dir):
    path = os.path.join(run_dir, "k6.csv.gz")
    if not os.path.exists(path):
        return pd.DataFrame()
    df = pd.read_csv(path, low_memory=False)
    tags = df["extra_tags"].fillna("").str.split("&")
    for key in ("step", "phase"):
        df[key] = tags.map(lambda t, k=key: next((x.split("=", 1)[1] for x in t if x.startswith(k + "=")), None))
    return df


def load_bookings(run_dir):
    b = read_csv(os.path.join(run_dir, "bookings.csv"))
    if b.empty:
        return b
    for c in ["requestedAt", "publishRequestedAt", "sqsSentAt", "sqsFirstReceivedAt",
              "processingStartedAt", "confirmedAt"]:
        b[c] = pd.to_numeric(b.get(c), errors="coerce")
    b["receiveCount"] = pd.to_numeric(b.get("receiveCount"), errors="coerce")
    b.attrs["pending"] = int((~b["status"].isin(["CONFIRMED", "REJECTED"])).sum())
    pending = b.attrs["pending"]
    b = b[b["status"].isin(["CONFIRMED", "REJECTED"])].copy()
    b.attrs["pending"] = pending
    b["tPublish"] = b.publishRequestedAt - b.requestedAt
    b["tRoute"] = b.sqsSentAt - b.publishRequestedAt
    b["tQueue"] = b.sqsFirstReceivedAt - b.sqsSentAt
    b["tInvoke"] = b.processingStartedAt - b.sqsFirstReceivedAt
    b["tProcess"] = b.confirmedAt - b.processingStartedAt
    b["tTotal"] = b.confirmedAt - b.requestedAt
    b["cold"] = b["coldStart"].astype(str).str.lower().isin(["true", "1"])
    b["retried"] = b["receiveCount"] > 1
    return b


def async_stats(book):
    """Event-processing statistics + retry measures for a set of finished bookings."""
    out = stats(book.tTotal, "async_")
    first = book[~book.retried]
    out["async_first_attempt_p95"] = pctl(first.tTotal, 95)
    out["retry_pct"] = 100 * book.retried.mean() if len(book) else np.nan
    out["retried_n"] = int(book.retried.sum())
    return out


def load_report(run_dir, which):
    r = read_csv(os.path.join(run_dir, f"{which}_report.csv"))
    if r.empty:
        return r
    r["t"] = logs_epoch(r["@timestamp"])
    r["init"] = pd.to_numeric(r["@initDuration"], errors="coerce")
    r["billed"] = pd.to_numeric(r["@billedDuration"], errors="coerce")
    r["memMb"] = (pd.to_numeric(r["@memorySize"], errors="coerce") / 1e6).round()
    return r


def e1_step(elapsed_s):
    t = 0
    for vus in E1_STEPS:
        if elapsed_s < t + E1_RAMP_S:
            return f"ramp-to-{vus}"
        t += E1_RAMP_S
        if elapsed_s < t + E1_HOLD_S:
            return str(vus)
        t += E1_HOLD_S
    return "end"


def aggregate(per_run, keys, value_cols):
    """Mean across repetitions + min/max, for each group in keys."""
    g = per_run.groupby(keys)[value_cols]
    out = g.mean().add_suffix("_mean").join(g.min().add_suffix("_min")).join(g.max().add_suffix("_max"))
    out["runs"] = per_run.groupby(keys).size()
    return out.reset_index()


def md_table(df, cols, headers, fmt=None):
    fmt = fmt or {}
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            if isinstance(v, (float, np.floating)):
                cells.append("–" if pd.isna(v) else format(v, fmt.get(c, ".0f")))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def save(fig, out, name):
    fig.savefig(os.path.join(out, name))
    plt.close(fig)
    print(f"  chart  {name}")


# --------------------------------------------------------------------------------------
# E1 - scalability
# --------------------------------------------------------------------------------------
def analyse_e1(raw, out, md):
    rows = []
    for d in run_dirs(raw, "E1"):
        run = os.path.basename(d)
        k6 = load_k6(d)
        if k6.empty:
            continue
        start = utc_epoch(read_meta(d)["start_utc"])
        dur = k6[k6.metric_name == "http_req_duration"]
        reqs = k6[k6.metric_name == "http_reqs"]
        failed = k6[k6.metric_name == "http_req_failed"]
        book = load_bookings(d)
        if not book.empty:
            book["step"] = ((book.requestedAt / 1000) - start).map(e1_step)
        cold = {}
        for fn in ("api", "processor"):
            rep = load_report(d, fn)
            if not rep.empty:
                rep["step"] = (rep.t - start).map(e1_step)
                cold[fn] = rep
        for vus in E1_STEPS:
            s = str(vus)
            row = {"run": run, "vus": vus}
            row.update(stats(dur[dur.step == s].metric_value, "http_"))
            for ep, short in [("GET /events", "events"), ("POST /bookings", "post"),
                              ("GET /bookings/{id}", "get")]:
                row[f"{short}_p95"] = pctl(dur[(dur.step == s) & (dur.name == ep)].metric_value, 95)
            row["throughput_rps"] = len(reqs[reqs.step == s]) / E1_HOLD_S
            f = failed[failed.step == s].metric_value
            row["error_rate_pct"] = 100 * f.mean() if len(f) else np.nan
            if not book.empty:
                row.update(async_stats(book[book.step == s]))
                row["pending_after_run"] = book.attrs.get("pending", 0) if vus == E1_STEPS[-1] else np.nan
            for fn, rep in cold.items():
                part = rep[rep.step == s]
                ramp = rep[rep.step == f"ramp-to-{vus}"]
                row[f"{fn}_invocations"] = len(part)
                row[f"{fn}_cold_starts"] = int(part.init.notna().sum())
                row[f"{fn}_cold_starts_ramp"] = int(ramp.init.notna().sum())
            rows.append(row)
    if not rows:
        print("E1: no runs found")
        return
    per = pd.DataFrame(rows)
    per.to_csv(os.path.join(out, "e1_per_run.csv"), index=False)
    cols = [c for c in ["http_p50", "http_p95", "http_p99", "throughput_rps", "error_rate_pct",
                        "async_p50", "async_first_attempt_p95", "async_p99", "retry_pct",
                        "api_cold_starts_ramp", "processor_cold_starts_ramp"] if c in per]
    summ = aggregate(per, ["vus"], cols)
    summ.to_csv(os.path.join(out, "e1_summary.csv"), index=False)

    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    for col, colour, label in [("http_p50", C1, "Response time p50"), ("http_p95", C2, "Response time p95"),
                               ("async_p50", C3, "Event processing p50"),
                               ("async_first_attempt_p95", C5, "Event processing p95 (first attempt)")]:
        if f"{col}_mean" not in summ:
            continue
        y = summ[f"{col}_mean"]
        err = [y - summ[f"{col}_min"], summ[f"{col}_max"] - y]
        ax.errorbar(summ.vus, y, yerr=err, color=colour, marker="o", ms=5, lw=2, capsize=3, label=label)
    ax.set_xlabel("Concurrent virtual users")
    ax.set_ylabel("Milliseconds")
    ax.set_xticks(E1_STEPS)
    ax.set_title("E1: latency as load increases (mean of runs; bars = min–max)")
    ax.legend(loc="upper left", fontsize=9)
    save(fig, out, "fig_e1_latency.png")

    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    y = summ["throughput_rps_mean"]
    ax.errorbar(summ.vus, y, yerr=[y - summ["throughput_rps_min"], summ["throughput_rps_max"] - y],
                color=C1, marker="o", ms=5, lw=2, capsize=3)
    ax.set_xlabel("Concurrent virtual users")
    ax.set_ylabel("Requests per second")
    ax.set_xticks(E1_STEPS)
    ax.set_title("E1: throughput scales with load")
    save(fig, out, "fig_e1_throughput.png")

    md.append("## E1 – Scalability (stepped load)\n")
    md.append(md_table(summ, ["vus"] + [f"{c}_mean" for c in cols],
                       ["VUs", "p50 (ms)", "p95 (ms)", "p99 (ms)", "Throughput (req/s)", "Errors (%)",
                        "Async p50 (ms)", "Async p95 1st attempt (ms)", "Async p99 (ms)", "Retried (%)",
                        "API cold starts in ramp", "Processor cold starts in ramp"][:len(cols) + 1],
                       {"error_rate_pct_mean": ".2f", "throughput_rps_mean": ".1f", "retry_pct_mean": ".2f"}))
    md.append(f"\nMean of {int(summ.runs.max())} runs; per-run values in e1_per_run.csv. Cold starts happen while "
              "users are added (ramp), so they are counted in the ramp before each step. Bookings still PENDING "
              f"after the runs: {int(per.pending_after_run.sum()) if 'pending_after_run' in per else 'n/a'}.\n")
    print(f"E1: {per.run.nunique()} runs")


# --------------------------------------------------------------------------------------
# E2 - burst
# --------------------------------------------------------------------------------------
def analyse_e2(raw, out, md):
    rows, series = [], {}
    for d in run_dirs(raw, "E2"):
        run = os.path.basename(d)
        k6 = load_k6(d)
        if k6.empty:
            continue
        start = utc_epoch(read_meta(d)["start_utc"])
        dur = k6[k6.metric_name == "http_req_duration"]
        failed = k6[k6.metric_name == "http_req_failed"]
        book = load_bookings(d)
        if not book.empty:
            book["phase"] = np.where((book.requestedAt / 1000 - start) < E2_BURST_S, "first-30s", "steady")
        reps = {fn: load_report(d, fn) for fn in ("api", "processor")}
        for phase in ("first-30s", "steady"):
            row = {"run": run, "phase": phase}
            row.update(stats(dur[dur.phase == phase].metric_value, "http_"))
            f = failed[failed.phase == phase].metric_value
            row["error_rate_pct"] = 100 * f.mean() if len(f) else np.nan
            if not book.empty:
                row.update(async_stats(book[book.phase == phase]))
                row["pending_after_run"] = book.attrs.get("pending", 0) if phase == "steady" else np.nan
            for fn, rep in reps.items():
                if rep.empty:
                    continue
                early = (rep.t - start) < E2_BURST_S
                part = rep[early] if phase == "first-30s" else rep[~early]
                row[f"{fn}_cold_starts"] = int(part.init.notna().sum())
            rows.append(row)
        sec = dur.assign(sec=dur.timestamp - dur.timestamp.min()).groupby("sec").metric_value
        series[run] = sec.apply(lambda v: pctl(v, 95))
    if not rows:
        print("E2: no runs found")
        return
    per = pd.DataFrame(rows)
    per.to_csv(os.path.join(out, "e2_per_run.csv"), index=False)
    cols = [c for c in ["http_p50", "http_p95", "http_p99", "error_rate_pct", "async_p50",
                        "async_first_attempt_p95", "retry_pct", "api_cold_starts", "processor_cold_starts"] if c in per]
    summ = aggregate(per, ["phase"], cols)
    summ.to_csv(os.path.join(out, "e2_summary.csv"), index=False)

    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    for (run, s), colour in zip(series.items(), [C1, C2, C3]):
        ax.plot(s.index, s.values, color=colour, lw=1.6, label=run)
    ax.axvspan(0, E2_BURST_S, color=GRID, alpha=0.6, lw=0)
    ax.text(2, ax.get_ylim()[1] * 0.92, "first 30 s", color=INK2, fontsize=9)
    ax.set_xlabel("Seconds since burst start")
    ax.set_ylabel("p95 response time (ms)")
    ax.set_title("E2: 200 users arrive at once – latency spike, then recovery")
    ax.legend(fontsize=9)
    save(fig, out, "fig_e2_burst.png")

    md.append("## E2 – Burst (200 users at once)\n")
    md.append(md_table(summ, ["phase"] + [f"{c}_mean" for c in cols],
                       ["Phase", "p50 (ms)", "p95 (ms)", "p99 (ms)", "Errors (%)", "Async p50 (ms)",
                        "Async p95 1st attempt (ms)", "Retried (%)", "API cold starts", "Processor cold starts"][:len(cols) + 1],
                       {"error_rate_pct_mean": ".2f", "retry_pct_mean": ".2f"}))
    md.append(f"\nMean of {int(summ.runs.max())} runs. Bookings still PENDING after the runs: "
              f"{int(per.pending_after_run.sum()) if 'pending_after_run' in per else 'n/a'}.\n")
    print(f"E2: {per.run.nunique()} runs")


# --------------------------------------------------------------------------------------
# E3 - cold start vs memory
# --------------------------------------------------------------------------------------
def analyse_e3(raw, out, md, include_pilot=False):
    dirs = run_dirs(raw, "E3") + ([os.path.join(raw, "E3-pilot")] if include_pilot else [])
    rows = []
    for d in dirs:
        run = os.path.basename(d)
        client = read_csv(os.path.join(d, "e3_client.csv"))
        if client.empty:
            continue
        book = load_bookings(d)
        reps = {fn: load_report(d, fn) for fn in ("api", "processor")}
        for (mem, kind), part in client.groupby(["memoryMb", "kind"]):
            row = {"run": run, "memoryMb": int(mem), "kind": kind}
            row.update(stats(part.postMs, "post_"))
            row.update(stats(part.completionMs, "completion_"))
            row["errors"] = int(part["error"].notna().sum())
            if not book.empty:
                b = book[book.runId == part.runId.iloc[0]]
                row.update(stats(b.tInvoke, "tinvoke_"))
                row["cold_flag_pct"] = 100 * b.cold.mean() if len(b) else np.nan
            if kind == "cold":
                for fn, rep in reps.items():
                    if not rep.empty:
                        row[f"{fn}_init_mean"] = rep[(rep.memMb == mem) & rep.init.notna()].init.mean()
            rows.append(row)
    if not rows:
        print("E3: no runs found")
        return
    per = pd.DataFrame(rows)
    per.to_csv(os.path.join(out, "e3_per_run.csv"), index=False)
    cols = [c for c in ["post_p50", "post_p95", "completion_p50", "completion_p95", "tinvoke_p50",
                        "api_init_mean", "processor_init_mean", "cold_flag_pct"] if c in per]
    summ = aggregate(per, ["memoryMb", "kind"], cols)
    summ.to_csv(os.path.join(out, "e3_summary.csv"), index=False)

    mems = sorted(summ.memoryMb.unique())
    x = np.arange(len(mems))
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    w = 0.36
    for i, (kind, colour) in enumerate([("cold", C2), ("warm", C1)]):
        s = summ[summ.kind == kind].set_index("memoryMb").reindex(mems)
        ax.bar(x + (i - 0.5) * w, s["completion_p50_mean"], w * 0.94, color=colour, label=f"{kind.title()} start")
    ax.set_xticks(x, [f"{m} MB" for m in mems])
    ax.set_ylabel("Median booking completion (ms)")
    ax.set_title("E3: cold starts slow the whole booking; memory size matters")
    ax.legend(fontsize=9, loc="upper left", bbox_to_anchor=(1.0, 1.0))
    save(fig, out, "fig_e3_completion.png")

    cold = summ[summ.kind == "cold"].set_index("memoryMb").reindex(mems)
    if "api_init_mean_mean" in cold:
        fig, ax = plt.subplots(figsize=(6.4, 3.2))
        ax.bar(x - w / 2, cold["api_init_mean_mean"], w * 0.94, color=C1, label="ApiFunction")
        ax.bar(x + w / 2, cold["processor_init_mean_mean"], w * 0.94, color=C3, label="ProcessorFunction")
        ax.set_xticks(x, [f"{m} MB" for m in mems])
        ax.set_ylabel("Mean Init Duration (ms)")
        ax.set_title("E3: Lambda initialisation time by memory size")
        ax.legend(fontsize=9, loc="upper left", bbox_to_anchor=(1.0, 1.0))
        save(fig, out, "fig_e3_init.png")

    md.append("## E3 – Cold start vs memory\n")
    md.append(md_table(summ, ["memoryMb", "kind"] + [f"{c}_mean" for c in cols],
                       ["Memory (MB)", "Start", "POST p50 (ms)", "POST p95 (ms)", "Completion p50 (ms)",
                        "Completion p95 (ms)", "T_invoke p50 (ms)", "API init (ms)", "Processor init (ms)",
                        "Cold flag (%)"][:len(cols) + 2]))
    md.append(f"\nMean of {int(summ.runs.max())} runs; client times measured from the load generator.\n")
    print(f"E3: {per.run.nunique()} runs")


# --------------------------------------------------------------------------------------
# E4 - sync vs async
# --------------------------------------------------------------------------------------
def analyse_e4(raw, out, md):
    rows = []
    for d in run_dirs(raw, "E4"):
        run = os.path.basename(d)
        k6 = load_k6(d)
        if k6.empty:
            continue
        dur = k6[k6.metric_name == "http_req_duration"]
        comp = k6[k6.metric_name == "booking_completion_ms"].metric_value
        timeouts = k6[k6.metric_name == "booking_completion_timeouts"].metric_value.sum()
        failed = k6[k6.metric_name == "http_req_failed"].metric_value
        book = load_bookings(d)
        row = {"run": run}
        row.update(stats(dur[dur.name == "POST /bookings"].metric_value, "post_"))
        row.update(stats(comp, "completion_"))
        row["completion_timeouts"] = int(timeouts)
        row["error_rate_pct"] = 100 * failed.mean() if len(failed) else np.nan
        if not book.empty:
            row.update(async_stats(book))
            first = book[~book.retried]
            for seg in SEGMENTS:
                row[f"{seg}_mean"] = first[seg].mean()   # first-attempt bookings only
            row["bookings"] = len(book)
            row["pending_after_run"] = book.attrs.get("pending", 0)
        rows.append(row)
    if not rows:
        print("E4: no runs found")
        return
    per = pd.DataFrame(rows)
    per.to_csv(os.path.join(out, "e4_per_run.csv"), index=False)
    cols = [c for c in ["post_p50", "post_p95", "completion_p50", "completion_p95", "async_p50",
                        "async_first_attempt_p95", "retry_pct", "completion_timeouts", "error_rate_pct"]
            + [f"{s}_mean" for s in SEGMENTS] if c in per]
    per["all"] = "all"
    summ = aggregate(per, ["all"], cols)
    summ.to_csv(os.path.join(out, "e4_summary.csv"), index=False)

    fig, ax = plt.subplots(figsize=(6.4, 2.8))
    labels = ["API reply (POST)", "Server event processing", "Client sees final status"]
    keys = ["post", "async_first_attempt", "completion"]
    yy = np.arange(len(keys))[::-1]
    p50 = [summ[f"{k.replace('_first_attempt', '')}_p50_mean"].iloc[0] for k in keys]
    p95 = [summ[f"{k}_p95_mean"].iloc[0] for k in keys]
    ax.barh(yy + 0.18, p50, 0.34, color=C1, label="p50")
    ax.barh(yy - 0.18, p95, 0.34, color=C2, label="p95")
    ax.set_yticks(yy, labels)
    ax.set_xlabel("Milliseconds")
    ax.set_title("E4: the API replies long before the booking is confirmed")
    ax.legend(fontsize=9, loc="upper left", bbox_to_anchor=(1.0, 1.0))
    ax.grid(axis="y", visible=False)
    save(fig, out, "fig_e4_sync_async.png")

    if all(f"{s}_mean_mean" in summ for s in SEGMENTS):
        fig, ax = plt.subplots(figsize=(6.4, 1.9))
        left = 0
        for seg, colour in zip(SEGMENTS, [C1, C2, C3, C4, C5]):
            v = summ[f"{seg}_mean_mean"].iloc[0]
            ax.barh([0], [v], left=left, color=colour, edgecolor="white", linewidth=2,
                    label=f"{SEGMENT_LABELS[seg]} ({v:.0f} ms)")
            left += v
        ax.set_yticks([])
        ax.set_xlabel("Mean milliseconds per booking")
        ax.set_title("E4: where the event processing time goes (first-attempt bookings)")
        ax.legend(fontsize=8.5, ncol=2, loc="upper center", bbox_to_anchor=(0.5, -0.45))
        ax.grid(axis="y", visible=False)
        save(fig, out, "fig_e4_breakdown.png")

    md.append("## E4 – Synchronous reply vs asynchronous completion (50 users)\n")
    md.append(md_table(summ, [f"{c}_mean" for c in cols],
                       ["POST p50", "POST p95", "Completion p50", "Completion p95", "Async p50",
                        "Async p95 1st attempt", "Retried (%)", "Completion timeouts (>15 s)", "Errors (%)"]
                       + [SEGMENT_LABELS[s] + " (mean)" for s in SEGMENTS][:len(cols) - 9],
                       {"error_rate_pct_mean": ".2f", "retry_pct_mean": ".2f", "completion_timeouts_mean": ".0f"}))
    md.append(f"\nAll times in ms; mean of {int(summ.runs.max())} runs. Segment means use first-attempt bookings "
              "(a retried booking waits the 60 s SQS visibility timeout). Bookings still PENDING after the runs: "
              f"{int(per.pending_after_run.sum())}.\n")
    print(f"E4: {per.run.nunique()} runs")


# --------------------------------------------------------------------------------------
# F1 - Flutter client
# --------------------------------------------------------------------------------------
def analyse_f1(raw, out, md):
    files = sorted(glob.glob(os.path.join(raw, "F1-r*", "*.csv")))
    if not files:
        print("F1: no Flutter CSV found")
        return
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    rows = []
    for ep, part in df.groupby("endpoint"):
        ok = part[part["error"].isna()]
        row = {"endpoint": ep, "errors": int(part["error"].notna().sum())}
        row.update(stats(ok.durationMs))
        rows.append(row)
    summ = pd.DataFrame(rows)
    summ.to_csv(os.path.join(out, "f1_summary.csv"), index=False)
    md.append("## F1 – Flutter app on a physical device\n")
    md.append(md_table(summ, ["endpoint", "n", "p50", "p95", "p99", "max", "errors"],
                       ["Endpoint", "n", "p50 (ms)", "p95 (ms)", "p99 (ms)", "max (ms)", "Errors"]))
    md.append("\nClient-side Stopwatch times (include network and connection set-up).\n")
    print(f"F1: {len(files)} file(s)")


# --------------------------------------------------------------------------------------
# Cost
# --------------------------------------------------------------------------------------
def analyse_cost(raw, out, md):
    rows = []
    for d in sorted(glob.glob(os.path.join(raw, "E[124]-r*"))):
        run = os.path.basename(d)
        api_req = read_csv(os.path.join(d, "api_requests.csv"))
        gw = read_csv(os.path.join(d, "gateway_access.csv"))
        book = load_bookings(d)
        reps = [load_report(d, fn) for fn in ("api", "processor")]
        if api_req.empty or any(r.empty for r in reps):
            continue
        gb_s = sum((r.billed / 1000 * r.memMb / 1024).sum() for r in reps)
        invocations = sum(len(r) for r in reps)
        n_book = len(book)
        routes = api_req.route.value_counts()
        # DynamoDB request units (estimate): scan of 10 small items ~1 RRU; GetItem eventually
        # consistent 0.5 RRU; PutItem 1 WRU; transaction of 2 small updates = 4 WRU.
        rru = routes.get("GET /events", 0) * 1 + routes.get("POST /bookings", 0) * 0.5 \
            + routes.get("GET /bookings/{bookingId}", 0) * 0.5
        wru = routes.get("POST /bookings", 0) * 1 + n_book * 4
        sqs_requests = n_book * 3  # send + receive + delete per message (upper bound; receives are batched)
        cost = {
            "Lambda compute": gb_s * PRICES["lambda_gb_s_arm"],
            "Lambda requests": invocations * PRICES["lambda_request"],
            "API Gateway": len(gw) * PRICES["apigw_http_request"],
            "EventBridge": n_book * PRICES["eventbridge_event"],
            "SQS": sqs_requests * PRICES["sqs_request"],
            "DynamoDB": wru * PRICES["ddb_wru"] + rru * PRICES["ddb_rru"],
        }
        total = sum(cost.values())
        rows.append({"run": run, "experiment": run.split("-")[0], "api_requests": len(gw),
                     "bookings": n_book, "lambda_gb_s": gb_s, **{f"usd_{k}": v for k, v in cost.items()},
                     "usd_total": total,
                     "usd_per_1000_requests": 1000 * total / len(gw) if len(gw) else np.nan,
                     "usd_per_1000_bookings": 1000 * total / n_book if n_book else np.nan})
    if not rows:
        print("Cost: no complete runs found")
        return
    per = pd.DataFrame(rows)
    per.to_csv(os.path.join(out, "cost.csv"), index=False)
    summ = per.groupby("experiment")[["api_requests", "bookings", "usd_total", "usd_per_1000_requests",
                                      "usd_per_1000_bookings"]].mean().reset_index()
    md.append("## Estimated cost\n")
    md.append(md_table(summ, ["experiment", "api_requests", "bookings", "usd_total", "usd_per_1000_requests",
                              "usd_per_1000_bookings"],
                       ["Experiment", "API requests / run", "Bookings / run", "USD / run", "USD per 1,000 requests",
                        "USD per 1,000 bookings"],
                       {"usd_total": ".4f", "usd_per_1000_requests": ".4f", "usd_per_1000_bookings": ".4f"}))
    md.append(f"\n{PRICES_NOTE} DynamoDB and SQS request counts are estimates (see analyze.py).\n")
    print(f"Cost: {len(per)} runs")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--raw", default="analysis/raw")
    p.add_argument("--out", default="analysis/results")
    p.add_argument("--include-pilot", action="store_true", help="also analyse E3-pilot (for testing)")
    a = p.parse_args()
    os.makedirs(a.out, exist_ok=True)
    md = ["# Experiment results\n", f"Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC from {a.raw}.\n"]
    analyse_e1(a.raw, a.out, md)
    analyse_e2(a.raw, a.out, md)
    analyse_e3(a.raw, a.out, md, a.include_pilot)
    analyse_e4(a.raw, a.out, md)
    analyse_f1(a.raw, a.out, md)
    analyse_cost(a.raw, a.out, md)
    with open(os.path.join(a.out, "summary.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print(f"Done -> {a.out}/summary.md")


if __name__ == "__main__":
    main()

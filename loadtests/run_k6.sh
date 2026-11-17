#!/usr/bin/env bash
# Run one k6 experiment and keep everything for that run in raw/<RUN_ID>/.
# Usage: ./run_k6.sh <script.js> <RUN_ID>        e.g. ./run_k6.sh e1_scalability.js E1-r1
set -euo pipefail
SCRIPT="$1"; RUN_ID="$2"
: "${BASE_URL:?export BASE_URL=https://<api-id>.execute-api.eu-west-2.amazonaws.com first}"
DIR="raw/$RUN_ID"; mkdir -p "$DIR"
[ -e "$DIR/k6.csv.gz" ] && { echo "$DIR already has results - use a new RUN_ID"; exit 1; }

START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "run_id=$RUN_ID"            >  "$DIR/meta.txt"
echo "script=$SCRIPT"            >> "$DIR/meta.txt"
echo "start_utc=$START"          >> "$DIR/meta.txt"
echo "k6=$(k6 version | head -1)" >> "$DIR/meta.txt"
echo "host=$(hostname)"          >> "$DIR/meta.txt"

k6 run -e BASE_URL="$BASE_URL" -e RUN_ID="$RUN_ID" \
  --out csv="$DIR/k6.csv.gz" "$SCRIPT" 2>&1 | tee "$DIR/k6_summary.txt"

END=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "end_utc=$END" >> "$DIR/meta.txt"
echo
echo "Finished $RUN_ID: $START -> $END"
echo "Collect server data (on your laptop):"
echo "  python analysis/collect_run.py --run-id $RUN_ID --start $START --end $END --out analysis/raw/$RUN_ID"

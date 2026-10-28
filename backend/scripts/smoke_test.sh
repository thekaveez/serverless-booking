#!/usr/bin/env bash
# Quick end-to-end check of the deployed synchronous path.
# Usage: ./scripts/smoke_test.sh [stack-name]
set -euo pipefail
STACK="${1:-booking-dev}"
API=$(aws cloudformation describe-stacks --stack-name "$STACK" --region eu-west-2 \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
echo "API: $API"
H=(-H "Content-Type: application/json" -H "X-Run-Id: smoke")

echo; echo "1) GET /events"
curl -s -o /tmp/events.json -w "   -> HTTP %{http_code} in %{time_total}s\n" "${H[@]}" "$API/events"
python3 -c 'import json;d=json.load(open("/tmp/events.json"));print("   events:",d["count"],"| first:",d["events"][0]["name"])'

echo; echo "2) POST /bookings"
RESP=$(curl -s "${H[@]}" -X POST "$API/bookings" -d '{"eventId":"evt-001","userRef":"user-smoke"}')
echo "   $RESP"
BID=$(printf '%s' "$RESP" | python3 -c 'import sys,json;print(json.load(sys.stdin)["bookingId"])')

echo; echo "3) Poll GET /bookings/$BID every 200 ms until it is no longer PENDING"
for i in $(seq 1 50); do
  STATUS=$(curl -s "${H[@]}" "$API/bookings/$BID" | python3 -c 'import sys,json;print(json.load(sys.stdin)["status"])')
  [ "$STATUS" != "PENDING" ] && break
  sleep 0.2
done
echo "   status after ~$((i * 200)) ms of polling: $STATUS"
if [ -f .venv/bin/python ]; then
  echo "   server-side breakdown:"; .venv/bin/python scripts/show_booking.py "$BID" --stack "$STACK" | sed 's/^/   /'
fi

echo; echo "4) Error cases (expect 404, 400, 404)"
curl -s -o /dev/null -w "   unknown event   -> %{http_code}\n" "${H[@]}" -X POST "$API/bookings" -d '{"eventId":"evt-999"}'
curl -s -o /dev/null -w "   missing eventId -> %{http_code}\n" "${H[@]}" -X POST "$API/bookings" -d '{}'
curl -s -o /dev/null -w "   unknown booking -> %{http_code}\n" "${H[@]}" "$API/bookings/b-does-not-exist"

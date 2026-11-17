#!/usr/bin/env bash
# Pre-run checks (design.md section 6). Run on your LAPTOP from backend/ with the venv active:
#   cd backend && source .venv/bin/activate && ../loadtests/pre_run.sh
set -euo pipefail
STACK="${STACK:-booking-dev}"
out() { aws cloudformation describe-stacks --stack-name "$STACK" --region eu-west-2 \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }

echo "1) Reseeding events (capacity 1,000,000)"
python scripts/seed_events.py --stack "$STACK"

for Q in BookingQueueUrl BookingDLQUrl; do
  N=$(aws sqs get-queue-attributes --queue-url "$(out $Q)" --region eu-west-2 \
      --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible \
      --query "Attributes.[ApproximateNumberOfMessages,ApproximateNumberOfMessagesNotVisible]" --output text)
  echo "2) $Q messages (visible, in-flight): $N"
done

for FN in ApiFunctionName ProcessorFunctionName; do
  M=$(aws lambda get-function-configuration --function-name "$(out $FN)" --region eu-west-2 --query MemorySize)
  echo "3) $FN memory: ${M} MB"
done

C=$(aws lambda get-account-settings --region eu-west-2 --query AccountLimit.ConcurrentExecutions)
echo "4) Account concurrency limit: $C"
echo "5) Now (UTC): $(date -u +%Y-%m-%dT%H:%M:%SZ). Log the pre-checks in docs/experiment-log.md."
echo "   Expect: both queues '0 0', memory 512 MB (except during E3), concurrency 1000."

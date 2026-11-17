# Load tests (k6) and E3 cold-start runner

| File | Purpose | Runs on |
|---|---|---|
| `common.js` | shared helpers, request mix (60/30/10), `X-Run-Id` header | - |
| `smoke.js` | pilot: 5 VUs for 1 min | EC2 |
| `e1_scalability.js` | E1: 10 → 50 → 100 → 200 VUs, 5 min each (~22 min) | EC2 |
| `e2_burst.js` | E2: 200 VUs at once for 3 min (after ≥ 15 min idle) | EC2 |
| `e4_sync_async.js` | E4: 50 VUs, POST then poll every 200 ms, 5 min | EC2 |
| `e3_cold_start.py` | E3: forced cold vs warm at 128 / 512 / 1024 MB | EC2 |
| `run_k6.sh` | runs one k6 script and saves `raw/<RUN_ID>/` (CSV, summary, start/end times) | EC2 |
| `pre_run.sh` | reseed, check queues are empty, check memory and concurrency | laptop |
| `ec2-role-policy.json` | IAM permissions for the EC2 instance (needed only for E3) | - |
| `../analysis/collect_run.py` | download logs and DynamoDB data for a run | laptop |

---

## A. One-time EC2 set-up (about 15 minutes)

### A1. IAM role for the instance (needed for E3)
1. IAM → **Roles** → **Create role**. Trusted entity: **AWS service** → **EC2**. Click **Next**.
2. Skip the permissions list (click **Next**). Name it `k6-runner-role` and create it.
3. Open the role → **Add permissions** → **Create inline policy** → **JSON**. Paste `ec2-role-policy.json` and name it `e3-cold-start-control`.

### A2. Launch the instance
EC2 (region **eu-west-2**) → **Launch instance**:

| Setting | Value |
|---|---|
| Name | `k6-load-generator` |
| AMI | Amazon Linux 2023 (64-bit **Arm**) |
| Instance type | `t4g.small` (2 vCPU, 2 GB, about $0.02 per hour) |
| Key pair | Create new → `k6-key` (RSA, .pem). Save it to `~/.ssh/k6-key.pem` |
| Network | Allow SSH traffic from **My IP** only |
| Advanced details → IAM instance profile | `k6-runner-role` |

On your Mac: `chmod 400 ~/.ssh/k6-key.pem`

### A3. Connect and install k6 and boto3
```bash
ssh -i ~/.ssh/k6-key.pem ec2-user@<public-ip>

# on the instance - use the same k6 version as your Mac (v2.3.0):
K6V=v2.3.0
curl -sSL -o k6.tgz https://github.com/grafana/k6/releases/download/$K6V/k6-$K6V-linux-arm64.tar.gz
tar xzf k6.tgz && sudo mv k6-$K6V-linux-arm64/k6 /usr/local/bin/ && k6 version
sudo dnf install -y python3-pip && pip3 install --user boto3
ulimit -n 65535
```

### A4. Copy the scripts (from your Mac)
```bash
cd ~/Projects/serverless-booking
scp -i ~/.ssh/k6-key.pem -r loadtests ec2-user@<public-ip>:~/
```

### A5. Stop the instance when you are not testing
EC2 → Instances → **Stop instance**. A stopped instance costs almost nothing, but **terminate** it after the experiments finish. The public IP changes after each stop/start.

---

## B. Procedure for every run

```
LAPTOP  1. cd backend && source .venv/bin/activate && ../loadtests/pre_run.sh
        2. Check: queues "0 0", memory 512 MB, concurrency 1000. Wait >= 10 min since the last run
           (>= 15 min before E2).
EC2     3. cd ~/loadtests && export BASE_URL=https://zx1b39r9w8.execute-api.eu-west-2.amazonaws.com
        4. ./run_k6.sh e1_scalability.js E1-r1          (or e2_burst.js E2-r1, e4_sync_async.js E4-r1)
           # E3 instead:  python3 e3_cold_start.py --run-id E3-r1 --out raw/E3-r1/e3_client.csv
LAPTOP  5. cd ~/Projects/serverless-booking && source backend/.venv/bin/activate
           scp -i ~/.ssh/k6-key.pem -r ec2-user@<ip>:~/loadtests/raw/E1-r1 analysis/raw/
        6. python analysis/collect_run.py --run-id E1-r1 --start <start_utc> --end <end_utc> \
              --out analysis/raw/E1-r1          (times are in raw/E1-r1/meta.txt)
        7. Add the run to docs/experiment-log.md (template in section 4).
```

**Pilot first:** `./run_k6.sh smoke.js k6-pilot` and `python3 e3_cold_start.py --run-id E3-pilot --memory 512 --n 3 --out raw/E3-pilot/e3_client.csv`, then collect both. This checks the full pipeline before the real runs.

**Suggested order:** E3 (r1–r3) → E4 (r1–r3) → E1 (r1–r3) → E2 (r1–r3). E2 needs ≥ 15 idle minutes before each repetition, so plan breaks around it.

**Run IDs:** `E1-r1 … E1-r3`, `E2-r1 …`, `E3-r1 …`, `E4-r1 …`. Never reuse a run ID: the scripts refuse to overwrite existing results.

## Notes
- k6's `http_req_duration` excludes DNS and TCP/TLS set-up (design.md 5.1). The raw CSV also contains `http_req_connecting` and `http_req_tls_handshaking` if needed.
- E1 tags each request with `step` (`10`, `50`, `100`, `200` or `ramp-to-N`). Analyse only the steady steps, not the ramps.
- E2 tags requests `phase=first-30s` or `steady` to separate the scaling burst from steady state.
- E3 labels bookings `E3-r1-m128-cold`, `E3-r1-m128-warm`, … and restores memory to 512 MB when it finishes (also on Ctrl+C).

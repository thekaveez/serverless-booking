// Pilot / smoke load test: 5 VUs for 1 minute with the E1 request mix.
// Use this to check the EC2 set-up and the data pipeline before real runs.
//
// k6 run -e BASE_URL=$API -e RUN_ID=k6-pilot --out csv=raw/k6-pilot/k6.csv.gz smoke.js
import { sleep } from 'k6';
import exec from 'k6/execution';
import { RUN_ID, mixedRequest } from './common.js';

export const options = {
  vus: 5,
  duration: '1m',
  tags: { runId: RUN_ID, experiment: 'pilot' },
  thresholds: { http_req_failed: ['rate<0.01'] },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

const state = {};

export default function () {
  mixedRequest(state, `${RUN_ID}-${exec.vu.idInTest}`);
  sleep(1);
}

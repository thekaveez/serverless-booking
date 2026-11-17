// E2 - Burst workload (design.md section 6).
// Precondition: no traffic for >= 15 minutes (so most execution environments are gone).
// All 200 VUs start at once and run for 3 minutes.
//
// k6 run -e BASE_URL=$API -e RUN_ID=E2-r1 --out csv=raw/E2-r1/k6.csv.gz e2_burst.js
import { sleep } from 'k6';
import exec from 'k6/execution';
import { RUN_ID, mixedRequest } from './common.js';

export const options = {
  scenarios: {
    burst: { executor: 'constant-vus', vus: 200, duration: '3m' },
  },
  tags: { runId: RUN_ID, experiment: 'E2' },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

const state = {};

export default function () {
  // Tag the first 30 s separately: this is where scaling and cold starts happen.
  const elapsed = (Date.now() - exec.scenario.startTime) / 1000;
  mixedRequest(state, `${RUN_ID}-${exec.vu.idInTest}`, { phase: elapsed < 30 ? 'first-30s' : 'steady' });
  sleep(1);
}

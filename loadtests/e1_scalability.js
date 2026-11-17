// E1 - Workload and scalability (design.md section 6).
// Stepped load 10 -> 50 -> 100 -> 200 VUs, 5 min per step, 30 s ramp between steps.
// Each VU sends one request then sleeps 1 s (think time).  Total duration ~22 min.
//
// k6 run -e BASE_URL=$API -e RUN_ID=E1-r1 --out csv=raw/E1-r1/k6.csv.gz e1_scalability.js
import { sleep } from 'k6';
import exec from 'k6/execution';
import { RUN_ID, mixedRequest } from './common.js';

const STEPS = [10, 50, 100, 200];
const RAMP_S = 30;
const HOLD_S = 300;

export const options = {
  scenarios: {
    stepped: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: STEPS.flatMap((vus) => [
        { duration: `${RAMP_S}s`, target: vus },
        { duration: `${HOLD_S}s`, target: vus },
      ]),
      gracefulRampDown: '10s',
    },
  },
  tags: { runId: RUN_ID, experiment: 'E1' },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

// Label each request with the step it belongs to, so analysis can exclude ramp periods.
function currentStep() {
  const elapsed = (Date.now() - exec.scenario.startTime) / 1000;
  let t = 0;
  for (const vus of STEPS) {
    if (elapsed < t + RAMP_S) return `ramp-to-${vus}`;
    t += RAMP_S;
    if (elapsed < t + HOLD_S) return `${vus}`;
    t += HOLD_S;
  }
  return 'end';
}

const state = {}; // per-VU (each VU has its own copy of module state)

export default function () {
  mixedRequest(state, `${RUN_ID}-${exec.vu.idInTest}`, { step: currentStep() });
  sleep(1);
}

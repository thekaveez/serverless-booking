// E4 - Synchronous response time vs asynchronous completion time (design.md 5.3, 6).
// 50 VUs for 5 minutes. Each iteration: POST /bookings, then poll every 200 ms
// until the booking is CONFIRMED/REJECTED (max 15 s), then think for 1 s.
//
// k6 run -e BASE_URL=$API -e RUN_ID=E4-r1 --out csv=raw/E4-r1/k6.csv.gz e4_sync_async.js
import { sleep } from 'k6';
import exec from 'k6/execution';
import { Trend, Counter, Rate } from 'k6/metrics';
import { RUN_ID, createBooking, getBooking } from './common.js';

const POLL_MS = 200;
const TIMEOUT_MS = 15000;

const completion = new Trend('booking_completion_ms', true); // POST sent -> final status seen
const polls = new Trend('booking_poll_count');
const timeouts = new Counter('booking_completion_timeouts');
const confirmedRate = new Rate('booking_confirmed');

export const options = {
  scenarios: {
    sync_async: { executor: 'constant-vus', vus: 50, duration: '5m' },
  },
  tags: { runId: RUN_ID, experiment: 'E4' },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
};

export default function () {
  const start = Date.now();
  const { bookingId } = createBooking(`${RUN_ID}-${exec.vu.idInTest}`);
  if (!bookingId) { sleep(1); return; }

  let status = 'PENDING';
  let n = 0;
  while (status === 'PENDING' && Date.now() - start < TIMEOUT_MS) {
    sleep(POLL_MS / 1000);
    const res = getBooking(bookingId);
    n++;
    if (res.status === 200) {
      try { status = res.json('status'); } catch (_) { /* keep polling */ }
    }
  }

  if (status === 'PENDING') {
    timeouts.add(1);
  } else {
    completion.add(Date.now() - start);
    polls.add(n);
    confirmedRate.add(status === 'CONFIRMED');
  }
  sleep(1);
}

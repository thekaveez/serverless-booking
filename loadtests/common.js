// Shared helpers for all k6 experiments (design.md sections 5 and 6).
// Required env vars:  BASE_URL  (API base URL, no trailing slash)
//                     RUN_ID    (e.g. E1-r1; sent as X-Run-Id and added as a tag)
import http from 'k6/http';
import { check } from 'k6';

export const BASE_URL = __ENV.BASE_URL;
export const RUN_ID = __ENV.RUN_ID || 'k6-pilot';
export const EVENT_COUNT = 10; // evt-001 ... evt-010 (seed_events.py)

if (!BASE_URL) {
  throw new Error('Set BASE_URL, e.g. -e BASE_URL=https://xxxx.execute-api.eu-west-2.amazonaws.com');
}

export const HEADERS = { 'Content-Type': 'application/json', 'X-Run-Id': RUN_ID };

export function randomEventId() {
  const n = 1 + Math.floor(Math.random() * EVENT_COUNT);
  return `evt-${String(n).padStart(3, '0')}`;
}

// The "name" tag groups URLs with different booking IDs into one endpoint.
export function listEvents(tags = {}) {
  const res = http.get(`${BASE_URL}/events`, {
    headers: HEADERS, tags: { name: 'GET /events', ...tags },
  });
  check(res, { 'GET /events 200': (r) => r.status === 200 });
  return res;
}

export function createBooking(vuRef, tags = {}) {
  const res = http.post(
    `${BASE_URL}/bookings`,
    JSON.stringify({ eventId: randomEventId(), userRef: `user-${vuRef}` }),
    { headers: HEADERS, tags: { name: 'POST /bookings', ...tags } },
  );
  check(res, { 'POST /bookings 202': (r) => r.status === 202 });
  let bookingId = null;
  if (res.status === 202) {
    try { bookingId = res.json('bookingId'); } catch (_) { /* ignore */ }
  }
  return { res, bookingId };
}

export function getBooking(bookingId, tags = {}) {
  const res = http.get(`${BASE_URL}/bookings/${bookingId}`, {
    headers: HEADERS, tags: { name: 'GET /bookings/{id}', ...tags },
  });
  check(res, { 'GET /bookings/{id} 200': (r) => r.status === 200 });
  return res;
}

// Request mix for E1/E2: 60% GET /events, 30% POST /bookings, 10% GET /bookings/{id}.
// Each VU remembers its last booking; if it has none yet, the 10% branch books instead.
export function mixedRequest(state, vuRef, tags = {}) {
  const r = Math.random();
  if (r < 0.6) {
    listEvents(tags);
  } else if (r < 0.9 || !state.lastBookingId) {
    const { bookingId } = createBooking(vuRef, tags);
    if (bookingId) state.lastBookingId = bookingId;
  } else {
    getBooking(state.lastBookingId, tags);
  }
}

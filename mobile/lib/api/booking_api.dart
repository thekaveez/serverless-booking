import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import '../config.dart';
import '../metrics/timing_recorder.dart';
import '../models.dart';

class ApiException implements Exception {
  final int? statusCode;
  final String message;
  ApiException(this.statusCode, this.message);
  @override
  String toString() => 'ApiException($statusCode): $message';
}

/// Result of waiting for the asynchronous path to finish.
class CompletionResult {
  final Booking booking;
  final double completionMs; // POST sent -> first non-PENDING response
  final double postMs;
  final int pollCount;
  CompletionResult(
    this.booking,
    this.completionMs,
    this.postMs,
    this.pollCount,
  );
}

/// API client. Every call is timed with a Stopwatch and recorded in [TimingRecorder].
///
/// A single [http.Client] is re-used, so connections are kept alive between calls,
/// as a real app would do. Only the first request (or one after the connection
/// closes) pays for DNS and TLS set-up.
class BookingApi {
  BookingApi({http.Client? client, TimingRecorder? recorder})
    : _client = client ?? http.Client(),
      _recorder = recorder ?? TimingRecorder.instance;

  final http.Client _client;
  final TimingRecorder _recorder;

  Uri _uri(String path) => Uri.parse('${AppConfig.apiBaseUrl}$path');

  Map<String, String> get _headers => {
    'Content-Type': 'application/json',
    'X-Run-Id': AppConfig.runId,
  };

  /// Times one HTTP call and records it (including failures).
  Future<(http.Response, double)> _timed(
    String endpointLabel,
    Future<http.Response> Function() call, {
    String? bookingId,
  }) async {
    final seq = _recorder.nextSeq();
    final startEpochMs = DateTime.now().millisecondsSinceEpoch;
    final sw = Stopwatch()..start();
    try {
      final res = await call().timeout(AppConfig.requestTimeout);
      sw.stop();
      final ms = sw.elapsedMicroseconds / 1000.0;
      String? status;
      try {
        final body = jsonDecode(res.body);
        if (body is Map && body['status'] is String) {
          status = body['status'] as String;
        }
        bookingId ??= body is Map ? body['bookingId'] as String? : null;
      } catch (_) {
        /* non-JSON body: ignore */
      }
      _recorder.add(
        TimingRecord(
          runId: AppConfig.runId,
          seq: seq,
          startEpochMs: startEpochMs,
          endpoint: endpointLabel,
          httpStatus: res.statusCode,
          durationMs: ms,
          bookingId: bookingId,
          correlationId: res.headers['x-correlation-id'],
          bookingStatus: status,
          error: res.statusCode >= 400 ? 'HTTP ${res.statusCode}' : null,
        ),
      );
      return (res, ms);
    } catch (e) {
      sw.stop();
      _recorder.add(
        TimingRecord(
          runId: AppConfig.runId,
          seq: seq,
          startEpochMs: startEpochMs,
          endpoint: endpointLabel,
          durationMs: sw.elapsedMicroseconds / 1000.0,
          bookingId: bookingId,
          error: e is TimeoutException ? 'TIMEOUT' : e.runtimeType.toString(),
        ),
      );
      rethrow;
    }
  }

  void _check(http.Response res) {
    if (res.statusCode >= 400) {
      String msg = res.body;
      try {
        msg = (jsonDecode(res.body) as Map)['message'] as String? ?? res.body;
      } catch (_) {}
      throw ApiException(res.statusCode, msg);
    }
  }

  Future<List<EventItem>> listEvents() async {
    final (res, _) = await _timed(
      'GET /events',
      () => _client.get(_uri('/events'), headers: _headers),
    );
    _check(res);
    final body = jsonDecode(res.body) as Map<String, dynamic>;
    return (body['events'] as List)
        .map((e) => EventItem.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<(String bookingId, double ms)> createBooking(
    String eventId,
    String userRef,
  ) async {
    final (res, ms) = await _timed(
      'POST /bookings',
      () => _client.post(
        _uri('/bookings'),
        headers: _headers,
        body: jsonEncode({'eventId': eventId, 'userRef': userRef}),
      ),
    );
    _check(res);
    final body = jsonDecode(res.body) as Map<String, dynamic>;
    return (body['bookingId'] as String, ms);
  }

  Future<Booking> getBooking(String bookingId) async {
    final (res, _) = await _timed(
      'GET /bookings/{id}',
      () => _client.get(_uri('/bookings/$bookingId'), headers: _headers),
      bookingId: bookingId,
    );
    _check(res);
    return Booking.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  /// Creates a booking and polls until it is CONFIRMED or REJECTED.
  /// Records an extra BOOKING_COMPLETION row (design.md 5.3).
  Future<CompletionResult> bookAndWait(
    String eventId,
    String userRef, {
    void Function(Booking)? onPoll,
  }) async {
    final seq = _recorder.nextSeq();
    final startEpochMs = DateTime.now().millisecondsSinceEpoch;
    final total = Stopwatch()..start();

    final (bookingId, postMs) = await createBooking(eventId, userRef);
    var polls = 0;
    Booking? booking;
    String? error;
    try {
      while (true) {
        await Future.delayed(AppConfig.pollInterval);
        booking = await getBooking(bookingId);
        polls++;
        onPoll?.call(booking);
        if (booking.isFinal) break;
        if (total.elapsed > AppConfig.completionTimeout) {
          error = 'COMPLETION_TIMEOUT';
          break;
        }
      }
    } catch (e) {
      error = e.toString();
      rethrow;
    } finally {
      total.stop();
      _recorder.add(
        TimingRecord(
          runId: AppConfig.runId,
          seq: seq,
          startEpochMs: startEpochMs,
          endpoint: 'BOOKING_COMPLETION',
          durationMs: total.elapsedMicroseconds / 1000.0,
          bookingId: bookingId,
          bookingStatus: booking?.status,
          pollCount: polls,
          error: error,
        ),
      );
    }
    return CompletionResult(
      booking,
      total.elapsedMicroseconds / 1000.0,
      postMs,
      polls,
    );
  }

  void close() => _client.close();
}

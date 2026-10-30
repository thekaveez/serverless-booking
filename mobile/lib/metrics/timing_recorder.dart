import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';

/// One measurement row. Written to CSV for analysis in Python (pandas).
///
/// [endpoint] is one of: GET /events, POST /bookings, GET /bookings/{id},
/// or BOOKING_COMPLETION (POST sent -> first non-PENDING status received; design.md 5.3).
class TimingRecord {
  final String runId;
  final int seq;
  final int startEpochMs; // client wall clock when the request started
  final String endpoint;
  final int? httpStatus;
  final double durationMs; // Stopwatch, includes connection set-up (design.md 5.1)
  final String? bookingId;
  final String? correlationId;
  final String? bookingStatus;
  final int? pollCount;
  final String? error;

  TimingRecord({
    required this.runId,
    required this.seq,
    required this.startEpochMs,
    required this.endpoint,
    required this.durationMs,
    this.httpStatus,
    this.bookingId,
    this.correlationId,
    this.bookingStatus,
    this.pollCount,
    this.error,
  });

  static const csvHeader =
      'runId,seq,startEpochMs,endpoint,httpStatus,durationMs,bookingId,'
      'correlationId,bookingStatus,pollCount,error';

  String toCsvRow() => [
        runId,
        seq,
        startEpochMs,
        endpoint,
        httpStatus ?? '',
        durationMs.toStringAsFixed(2),
        bookingId ?? '',
        correlationId ?? '',
        bookingStatus ?? '',
        pollCount ?? '',
        error ?? '',
      ].map(_escape).join(',');

  static String _escape(Object v) {
    final s = v.toString();
    return (s.contains(',') || s.contains('"') || s.contains('\n'))
        ? '"${s.replaceAll('"', '""')}"'
        : s;
  }
}

class EndpointSummary {
  final String endpoint;
  final int count;
  final int errors;
  final double p50, p95, p99, mean, max;

  EndpointSummary(this.endpoint, this.count, this.errors, this.p50, this.p95,
      this.p99, this.mean, this.max);
}

/// In-memory store of all measurements in this app session.
class TimingRecorder extends ChangeNotifier {
  TimingRecorder._();
  static final TimingRecorder instance = TimingRecorder._();

  final List<TimingRecord> _records = [];
  int _seq = 0;

  List<TimingRecord> get records => List.unmodifiable(_records);
  int nextSeq() => ++_seq;

  void add(TimingRecord r) {
    _records.add(r);
    notifyListeners();
  }

  void clear() {
    _records.clear();
    _seq = 0;
    notifyListeners();
  }

  String toCsv() => ([TimingRecord.csvHeader] +
          _records.map((r) => r.toCsvRow()).toList())
      .join('\n');

  /// Writes the CSV to the app documents directory and returns the file.
  Future<File> saveCsv(String runId) async {
    final dir = await getApplicationDocumentsDirectory();
    final stamp = DateTime.now().toUtc().toIso8601String().replaceAll(':', '-');
    final file = File('${dir.path}/flutter_${runId}_$stamp.csv');
    return file.writeAsString(toCsv());
  }

  /// Nearest-rank percentile, the same method used in the Python analysis.
  static double percentile(List<double> sorted, double p) {
    if (sorted.isEmpty) return double.nan;
    final rank = (p / 100 * sorted.length).ceil().clamp(1, sorted.length);
    return sorted[rank - 1];
  }

  List<EndpointSummary> summary() {
    final byEndpoint = <String, List<TimingRecord>>{};
    for (final r in _records) {
      byEndpoint.putIfAbsent(r.endpoint, () => []).add(r);
    }
    return byEndpoint.entries.map((e) {
      final ok = e.value.where((r) => r.error == null).toList();
      final d = ok.map((r) => r.durationMs).toList()..sort();
      final mean = d.isEmpty ? double.nan : d.reduce((a, b) => a + b) / d.length;
      return EndpointSummary(
        e.key,
        e.value.length,
        e.value.length - ok.length,
        percentile(d, 50),
        percentile(d, 95),
        percentile(d, 99),
        mean,
        d.isEmpty ? double.nan : d.reduce(math.max),
      );
    }).toList()
      ..sort((a, b) => a.endpoint.compareTo(b.endpoint));
  }
}

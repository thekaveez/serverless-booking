import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:share_plus/share_plus.dart';

import '../api/booking_api.dart';
import '../config.dart';
import '../metrics/timing_recorder.dart';

/// Shows live measurement summaries, runs the sequential benchmark
/// (design.md section 6: "100 sequential bookings") and exports the CSV.
class MetricsScreen extends StatefulWidget {
  const MetricsScreen({super.key, required this.api});
  final BookingApi api;

  @override
  State<MetricsScreen> createState() => _MetricsScreenState();
}

class _MetricsScreenState extends State<MetricsScreen> {
  final _recorder = TimingRecorder.instance;
  final _countCtrl = TextEditingController(text: '100');
  final _eventCtrl = TextEditingController(text: 'evt-001');
  final _pauseCtrl = TextEditingController(text: '0');

  bool _running = false;
  bool _cancel = false;
  int _done = 0;
  int _total = 0;
  int _failures = 0;

  @override
  void initState() {
    super.initState();
    _recorder.addListener(_onChange);
  }

  @override
  void dispose() {
    _recorder.removeListener(_onChange);
    _countCtrl.dispose();
    _eventCtrl.dispose();
    _pauseCtrl.dispose();
    super.dispose();
  }

  void _onChange() {
    if (mounted) setState(() {});
  }

  Future<void> _runBenchmark() async {
    final n = int.tryParse(_countCtrl.text) ?? 100;
    final pauseMs = int.tryParse(_pauseCtrl.text) ?? 0;
    final eventId = _eventCtrl.text.trim();
    setState(() {
      _running = true;
      _cancel = false;
      _done = 0;
      _total = n;
      _failures = 0;
    });
    for (var i = 1; i <= n && !_cancel; i++) {
      try {
        await widget.api.bookAndWait(eventId, 'user-${AppConfig.runId}-$i');
      } catch (_) {
        _failures++; // already recorded as an error row
      }
      if (!mounted) return;
      setState(() => _done = i);
      if (pauseMs > 0) await Future.delayed(Duration(milliseconds: pauseMs));
    }
    if (mounted) setState(() => _running = false);
  }

  Future<void> _export() async {
    final file = await _recorder.saveCsv(AppConfig.runId);
    await SharePlus.instance.share(ShareParams(
      files: [XFile(file.path, mimeType: 'text/csv')],
      subject: 'Flutter timings ${AppConfig.runId}',
    ));
  }

  Future<void> _copy() async {
    await Clipboard.setData(ClipboardData(text: _recorder.toCsv()));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('Copied ${_recorder.records.length} rows as CSV')),
    );
  }

  String _f(double v) => v.isNaN ? '-' : v.toStringAsFixed(0);

  @override
  Widget build(BuildContext context) {
    final summary = _recorder.summary();
    return Scaffold(
      appBar: AppBar(title: const Text('Measurements')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Text('Run ID: ${AppConfig.runId}', style: const TextStyle(fontWeight: FontWeight.bold)),
          Text('API: ${AppConfig.apiBaseUrl}', style: const TextStyle(fontSize: 12)),
          Text('Rows recorded: ${_recorder.records.length}'),
          const SizedBox(height: 16),

          // ---- Summary table ----
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: DataTable(
              columnSpacing: 16,
              columns: const [
                DataColumn(label: Text('Endpoint')),
                DataColumn(label: Text('n'), numeric: true),
                DataColumn(label: Text('err'), numeric: true),
                DataColumn(label: Text('p50'), numeric: true),
                DataColumn(label: Text('p95'), numeric: true),
                DataColumn(label: Text('p99'), numeric: true),
                DataColumn(label: Text('max'), numeric: true),
              ],
              rows: [
                for (final s in summary)
                  DataRow(cells: [
                    DataCell(Text(s.endpoint)),
                    DataCell(Text('${s.count}')),
                    DataCell(Text('${s.errors}')),
                    DataCell(Text(_f(s.p50))),
                    DataCell(Text(_f(s.p95))),
                    DataCell(Text(_f(s.p99))),
                    DataCell(Text(_f(s.max))),
                  ]),
              ],
            ),
          ),
          const Text('All times in ms (client-side Stopwatch).', style: TextStyle(fontSize: 12)),
          const Divider(height: 32),

          // ---- Benchmark ----
          Text('Sequential benchmark', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          Row(children: [
            Expanded(
              child: TextField(
                controller: _countCtrl,
                enabled: !_running,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'Bookings'),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: TextField(
                controller: _eventCtrl,
                enabled: !_running,
                decoration: const InputDecoration(labelText: 'Event ID'),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: TextField(
                controller: _pauseCtrl,
                enabled: !_running,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'Pause (ms)'),
              ),
            ),
          ]),
          const SizedBox(height: 12),
          if (_running) ...[
            LinearProgressIndicator(value: _total == 0 ? null : _done / _total),
            const SizedBox(height: 8),
            Text('$_done / $_total bookings, $_failures failed'),
            const SizedBox(height: 8),
            OutlinedButton(
              onPressed: () => setState(() => _cancel = true),
              child: const Text('Stop after current booking'),
            ),
          ] else
            FilledButton.icon(
              onPressed: _runBenchmark,
              icon: const Icon(Icons.play_arrow),
              label: const Text('Run benchmark'),
            ),
          const Divider(height: 32),

          // ---- Export ----
          Wrap(spacing: 12, runSpacing: 8, children: [
            FilledButton.tonalIcon(
              onPressed: _recorder.records.isEmpty || _running ? null : _export,
              icon: const Icon(Icons.ios_share),
              label: const Text('Export CSV'),
            ),
            OutlinedButton.icon(
              onPressed: _recorder.records.isEmpty ? null : _copy,
              icon: const Icon(Icons.copy),
              label: const Text('Copy CSV'),
            ),
            TextButton.icon(
              onPressed: _running ? null : _recorder.clear,
              icon: const Icon(Icons.delete_outline),
              label: const Text('Clear'),
            ),
          ]),
        ],
      ),
    );
  }
}

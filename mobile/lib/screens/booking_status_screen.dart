import 'package:flutter/material.dart';

import '../api/booking_api.dart';
import '../models.dart';

/// Creates one booking and shows its status as the asynchronous path completes.
class BookingStatusScreen extends StatefulWidget {
  const BookingStatusScreen({
    super.key,
    required this.api,
    required this.event,
    required this.userRef,
  });

  final BookingApi api;
  final EventItem event;
  final String userRef;

  @override
  State<BookingStatusScreen> createState() => _BookingStatusScreenState();
}

class _BookingStatusScreenState extends State<BookingStatusScreen> {
  Booking? _latest;
  CompletionResult? _result;
  Object? _error;
  int _polls = 0;

  @override
  void initState() {
    super.initState();
    _run();
  }

  Future<void> _run() async {
    try {
      final result = await widget.api.bookAndWait(
        widget.event.eventId,
        widget.userRef,
        onPoll: (b) {
          if (mounted) setState(() { _latest = b; _polls++; });
        },
      );
      if (mounted) setState(() => _result = result);
    } catch (e) {
      if (mounted) setState(() => _error = e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final status = _result?.booking.status ?? _latest?.status ?? 'SENDING';
    final (icon, colour) = switch (status) {
      'CONFIRMED' => (Icons.check_circle, Colors.green),
      'REJECTED' => (Icons.cancel, Colors.red),
      _ => (Icons.hourglass_top, Colors.orange),
    };

    return Scaffold(
      appBar: AppBar(title: const Text('Booking')),
      body: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(widget.event.name, style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 24),
            if (_error != null)
              Text('Error: $_error', style: const TextStyle(color: Colors.red))
            else
              Row(children: [
                Icon(icon, color: colour, size: 40),
                const SizedBox(width: 12),
                Text(status, style: Theme.of(context).textTheme.headlineSmall),
                if (_result == null) ...[
                  const SizedBox(width: 12),
                  const SizedBox(
                      width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)),
                ],
              ]),
            if (_latest?.reason != null) Text('Reason: ${_latest!.reason}'),
            const SizedBox(height: 24),
            if (_latest != null) Text('Booking ID: ${_latest!.bookingId}'),
            Text('Status checks: $_polls'),
            if (_result != null) ...[
              const SizedBox(height: 16),
              Text('POST /bookings response time: ${_result!.postMs.toStringAsFixed(0)} ms'),
              Text('Booking completion time: ${_result!.completionMs.toStringAsFixed(0)} ms'),
              if (_result!.booking.requestedAt != null &&
                  _result!.booking.confirmedAt != null)
                Text('Server-side processing (T_total): '
                    '${_result!.booking.confirmedAt! - _result!.booking.requestedAt!} ms'),
            ],
          ],
        ),
      ),
    );
  }
}

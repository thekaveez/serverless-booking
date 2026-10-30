import 'package:flutter/material.dart';

import '../api/booking_api.dart';
import '../config.dart';
import '../models.dart';
import 'booking_status_screen.dart';
import 'metrics_screen.dart';

class EventsScreen extends StatefulWidget {
  const EventsScreen({super.key, required this.api});
  final BookingApi api;

  @override
  State<EventsScreen> createState() => _EventsScreenState();
}

class _EventsScreenState extends State<EventsScreen> {
  late Future<List<EventItem>> _future;

  @override
  void initState() {
    super.initState();
    _future = widget.api.listEvents();
  }

  Future<void> _refresh() async {
    final f = widget.api.listEvents();
    setState(() => _future = f);
    await f.catchError((_) => <EventItem>[]);
  }

  String _date(DateTime d) =>
      '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year} '
      '${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Campus Events'),
        actions: [
          IconButton(
            tooltip: 'Measurements',
            icon: const Icon(Icons.speed),
            onPressed: () => Navigator.push(
              context,
              MaterialPageRoute(builder: (_) => MetricsScreen(api: widget.api)),
            ),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _refresh,
        child: FutureBuilder<List<EventItem>>(
          future: _future,
          builder: (context, snap) {
            if (snap.connectionState != ConnectionState.done) {
              return const Center(child: CircularProgressIndicator());
            }
            if (snap.hasError) {
              return ListView(children: [
                Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text('Could not load events:\n${snap.error}\n\nPull down to retry.'),
                ),
              ]);
            }
            final events = snap.data!;
            return ListView.separated(
              itemCount: events.length,
              separatorBuilder: (context, index) => const Divider(height: 1),
              itemBuilder: (context, i) {
                final e = events[i];
                return ListTile(
                  title: Text(e.name),
                  subtitle: Text('${e.venue}\n${_date(e.startsAtDate)} · '
                      '${e.seatsAvailable} of ${e.capacity} seats left'),
                  isThreeLine: true,
                  trailing: FilledButton(
                    onPressed: e.seatsAvailable > 0
                        ? () => Navigator.push(
                              context,
                              MaterialPageRoute(
                                builder: (_) => BookingStatusScreen(
                                  api: widget.api,
                                  event: e,
                                  userRef: 'user-${AppConfig.runId}',
                                ),
                              ),
                            ).then((_) => _refresh())
                        : null,
                    child: const Text('Book'),
                  ),
                );
              },
            );
          },
        ),
      ),
    );
  }
}

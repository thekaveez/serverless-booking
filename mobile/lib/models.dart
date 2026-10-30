class EventItem {
  final String eventId;
  final String name;
  final String venue;
  final int startsAt;
  final int capacity;
  final int seatsAvailable;

  const EventItem({
    required this.eventId,
    required this.name,
    required this.venue,
    required this.startsAt,
    required this.capacity,
    required this.seatsAvailable,
  });

  factory EventItem.fromJson(Map<String, dynamic> j) => EventItem(
        eventId: j['eventId'] as String,
        name: j['name'] as String? ?? '',
        venue: j['venue'] as String? ?? '',
        startsAt: (j['startsAt'] as num?)?.toInt() ?? 0,
        capacity: (j['capacity'] as num?)?.toInt() ?? 0,
        seatsAvailable: (j['seatsAvailable'] as num?)?.toInt() ?? 0,
      );

  DateTime get startsAtDate =>
      DateTime.fromMillisecondsSinceEpoch(startsAt, isUtc: true).toLocal();
}

class Booking {
  final String bookingId;
  final String eventId;
  final String status; // PENDING | CONFIRMED | REJECTED
  final int? requestedAt;
  final int? confirmedAt;
  final String? reason;

  const Booking({
    required this.bookingId,
    required this.eventId,
    required this.status,
    this.requestedAt,
    this.confirmedAt,
    this.reason,
  });

  bool get isFinal => status != 'PENDING';

  factory Booking.fromJson(Map<String, dynamic> j) => Booking(
        bookingId: j['bookingId'] as String,
        eventId: j['eventId'] as String? ?? '',
        status: j['status'] as String? ?? 'PENDING',
        requestedAt: (j['requestedAt'] as num?)?.toInt(),
        confirmedAt: (j['confirmedAt'] as num?)?.toInt(),
        reason: j['reason'] as String?,
      );
}

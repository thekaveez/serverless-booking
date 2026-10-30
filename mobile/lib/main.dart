import 'package:flutter/material.dart';

import 'api/booking_api.dart';
import 'config.dart';
import 'screens/events_screen.dart';

void main() {
  runApp(BookingApp(api: BookingApi()));
}

class BookingApp extends StatelessWidget {
  const BookingApp({super.key, required this.api});
  final BookingApi api;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Campus Events',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(colorSchemeSeed: const Color(0xFF005EB8), useMaterial3: true),
      home: AppConfig.isConfigured
          ? EventsScreen(api: api)
          : const _NotConfiguredScreen(),
    );
  }
}

class _NotConfiguredScreen extends StatelessWidget {
  const _NotConfiguredScreen();

  @override
  Widget build(BuildContext context) {
    return const Scaffold(
      body: Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text(
            'API_BASE_URL is not set.\n\nRun with:\n'
            'flutter run --release --dart-define=API_BASE_URL=https://<api-id>.execute-api.eu-west-2.amazonaws.com',
            textAlign: TextAlign.center,
          ),
        ),
      ),
    );
  }
}

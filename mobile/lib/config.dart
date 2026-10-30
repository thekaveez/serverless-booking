/// Build-time configuration, passed with --dart-define. Example:
///   flutter run --release \
///     --dart-define=API_BASE_URL=https://zx1b39r9w8.execute-api.eu-west-2.amazonaws.com \
///     --dart-define=RUN_ID=F1-r1
class AppConfig {
  static const String apiBaseUrl = String.fromEnvironment('API_BASE_URL');

  /// Labels every request (X-Run-Id header) and every CSV row.
  static const String runId =
      String.fromEnvironment('RUN_ID', defaultValue: 'flutter-manual');

  /// Polling interval for GET /bookings/{id} (design.md 5.3: 500 ms in Flutter).
  static const Duration pollInterval = Duration(milliseconds: 500);

  /// Give up waiting for CONFIRMED/REJECTED after this long.
  static const Duration completionTimeout = Duration(seconds: 15);

  /// Per-request HTTP timeout.
  static const Duration requestTimeout = Duration(seconds: 10);

  static bool get isConfigured => apiBaseUrl.isNotEmpty;
}

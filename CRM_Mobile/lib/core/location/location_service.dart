import 'package:geolocator/geolocator.dart';

class GeoPointResult {
  GeoPointResult({
    required this.latitude,
    required this.longitude,
    this.accuracy,
    this.address = '',
    this.city = '',
    this.state = '',
    this.source = 'mobile_gps',
    this.capturedAt,
  });

  final double latitude;
  final double longitude;
  final double? accuracy;
  final String address;
  final String city;
  final String state;
  final String source;
  final String? capturedAt;

  Map<String, dynamic> toJson() => {
        'latitude': double.parse(latitude.toStringAsFixed(6)),
        'longitude': double.parse(longitude.toStringAsFixed(6)),
        if (accuracy != null) 'accuracy': accuracy!.round(),
        if (address.isNotEmpty) 'address': address,
        if (city.isNotEmpty) 'city': city,
        if (state.isNotEmpty) 'state': state,
        'source': source,
        if (capturedAt != null) 'captured_at': capturedAt,
      };

  static GeoPointResult? fromJson(dynamic raw) {
    if (raw is! Map) return null;
    final lat = (raw['latitude'] as num?)?.toDouble();
    final lng = (raw['longitude'] as num?)?.toDouble();
    if (lat == null || lng == null) return null;
    return GeoPointResult(
      latitude: lat,
      longitude: lng,
      accuracy: (raw['accuracy'] as num?)?.toDouble(),
      address: '${raw['address'] ?? ''}'.trim(),
      city: '${raw['city'] ?? ''}'.trim(),
      state: '${raw['state'] ?? ''}'.trim(),
      source: '${raw['source'] ?? 'gps'}'.trim(),
      capturedAt: raw['captured_at'] as String?,
    );
  }
}

class LocationService {
  static GeoPointResult? _cached;
  static DateTime? _cachedAt;

  static GeoPointResult? get cached =>
      (_cached != null && _cachedAt != null && DateTime.now().difference(_cachedAt!).inMinutes < 3) ? _cached : null;

  static void remember(GeoPointResult? point) {
    if (point == null) return;
    _cached = point;
    _cachedAt = DateTime.now();
  }

  /// Fetch current device GPS coordinates cleanly (requests permission if needed, never crashes if denied/off).
  static Future<GeoPointResult?> capture({bool forceFresh = false}) async {
    if (!forceFresh && cached != null) {
      return cached;
    }
    try {
      final enabled = await Geolocator.isLocationServiceEnabled();
      if (!enabled) {
        return await _lastKnownFallback();
      }
      var perm = await Geolocator.checkPermission();
      if (perm == LocationPermission.denied) {
        perm = await Geolocator.requestPermission();
      }
      if (perm == LocationPermission.denied || perm == LocationPermission.deniedForever) {
        return await _lastKnownFallback();
      }
      final pos = await Geolocator.getCurrentPosition(
        locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.high,
          timeLimit: Duration(seconds: 7),
        ),
      );
      final res = GeoPointResult(
        latitude: pos.latitude,
        longitude: pos.longitude,
        accuracy: pos.accuracy,
        source: 'mobile_gps',
        capturedAt: DateTime.now().toUtc().toIso8601String(),
      );
      remember(res);
      return res;
    } catch (_) {
      return _lastKnownFallback();
    }
  }

  static Future<GeoPointResult?> _lastKnownFallback() async {
    try {
      final last = await Geolocator.getLastKnownPosition();
      if (last == null) return _cached;
      final res = GeoPointResult(
        latitude: last.latitude,
        longitude: last.longitude,
        accuracy: last.accuracy,
        source: 'mobile_gps',
        capturedAt: DateTime.now().toUtc().toIso8601String(),
      );
      remember(res);
      return res;
    } catch (_) {
      return _cached;
    }
  }
}

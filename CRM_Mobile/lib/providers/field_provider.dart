import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/network/api_client.dart';
import '../models/models.dart';
import 'project_provider.dart';

final productsProvider = FutureProvider.autoDispose<List<ProductItem>>((ref) async {
  final projectId = ref.watch(activeProjectProvider);
  final api = ref.watch(apiClientProvider);
  final res = await api.get(
    '/api/products/',
    query: {'project': ?projectId},
  );
  final raw = res.data;
  final list = raw is List
      ? raw
      : (raw is Map && raw['results'] is List)
          ? raw['results'] as List
          : <dynamic>[];
  return list
      .whereType<Map>()
      .map((e) => ProductItem.fromJson(Map<String, dynamic>.from(e)))
      .where((p) => projectId == null || p.project == null || p.project == projectId)
      .toList();
});

final visitsProvider = FutureProvider.autoDispose<List<VisitItem>>((ref) async {
  final projectId = ref.watch(activeProjectProvider);
  final api = ref.watch(apiClientProvider);
  final res = await api.get(
    '/api/visits/',
    query: {
      'project': ?projectId,
      'upcoming': 1,
    },
  );
  final raw = res.data;
  final list = raw is List
      ? raw
      : (raw is Map && raw['results'] is List)
          ? raw['results'] as List
          : <dynamic>[];
  return list.whereType<Map>().map((e) => VisitItem.fromJson(Map<String, dynamic>.from(e))).toList();
});

final visitStatusFilterProvider = StateProvider<String>((ref) => '');
final visitDateFilterProvider = StateProvider<String>((ref) => ''); // '', 'today', 'upcoming'
final visitTeamFilterProvider = StateProvider<int?>((ref) => null);
final visitBdmFilterProvider = StateProvider<int?>((ref) => null);
final visitSearchFilterProvider = StateProvider<String>((ref) => '');

final allVisitsProvider = FutureProvider.autoDispose<List<VisitItem>>((ref) async {
  final projectId = ref.watch(activeProjectProvider);
  final statusFilter = ref.watch(visitStatusFilterProvider);
  final dateFilter = ref.watch(visitDateFilterProvider);
  final teamId = ref.watch(visitTeamFilterProvider);
  final bdmId = ref.watch(visitBdmFilterProvider);
  final searchQ = ref.watch(visitSearchFilterProvider);
  final api = ref.watch(apiClientProvider);
  final q = <String, dynamic>{
    'project': ?projectId,
    if (statusFilter.isNotEmpty) 'status': statusFilter,
    if (dateFilter == 'today') 'today': '1',
    if (dateFilter == 'upcoming') 'upcoming': '1',
    'team': ?teamId,
    'bdm': ?bdmId,
    if (searchQ.trim().isNotEmpty) 'q': searchQ.trim(),
  };
  final res = await api.get('/api/visits/', query: q);
  final raw = res.data;
  final list = raw is List
      ? raw
      : (raw is Map && raw['results'] is List)
          ? raw['results'] as List
          : <dynamic>[];
  return list.whereType<Map>().map((e) => VisitItem.fromJson(Map<String, dynamic>.from(e))).toList();
});

final followUpSearchFilterProvider = StateProvider<String>((ref) => '');
final followUpTeamFilterProvider = StateProvider<int?>((ref) => null);
final followUpBdmFilterProvider = StateProvider<int?>((ref) => null);

final followUpsProvider = FutureProvider.autoDispose<FollowUpsHub>((ref) async {
  final projectId = ref.watch(activeProjectProvider);
  final searchQ = ref.watch(followUpSearchFilterProvider);
  final teamId = ref.watch(followUpTeamFilterProvider);
  final bdmId = ref.watch(followUpBdmFilterProvider);
  final api = ref.watch(apiClientProvider);
  final res = await api.get(
    '/api/follow-ups/',
    query: {
      'project': ?projectId,
      'team': ?teamId,
      'bdm': ?bdmId,
      if (searchQ.trim().isNotEmpty) 'q': searchQ.trim(),
    },
  );
  return FollowUpsHub.fromJson(Map<String, dynamic>.from(res.data as Map));
});

final notificationsProvider = FutureProvider.autoDispose<List<NotificationItem>>((ref) async {
  final api = ref.watch(apiClientProvider);
  final res = await api.get('/api/notifications/');
  final raw = res.data;
  final list = raw is List
      ? raw
      : (raw is Map && raw['results'] is List)
          ? raw['results'] as List
          : <dynamic>[];
  return list
      .whereType<Map>()
      .map((e) => NotificationItem.fromJson(Map<String, dynamic>.from(e)))
      .toList();
});

final leadDetailProvider = FutureProvider.autoDispose.family<LeadItem, int>((ref, id) async {
  final api = ref.watch(apiClientProvider);
  final res = await api.get('/api/leads/$id/');
  return LeadItem.fromJson(Map<String, dynamic>.from(res.data as Map));
});

/// Single-call Lead Workspace (lead + custom form + history + activity + products + verification).
final leadWorkspaceProvider = FutureProvider.autoDispose.family<LeadWorkspace, int>((ref, id) async {
  final api = ref.watch(apiClientProvider);
  final res = await api.get('/api/leads/$id/workspace/');
  return LeadWorkspace.fromJson(Map<String, dynamic>.from(res.data as Map));
});

final leadActivityProvider =
    FutureProvider.autoDispose.family<List<ActivityEvent>, int>((ref, id) async {
  final api = ref.watch(apiClientProvider);
  final res = await api.get('/api/leads/$id/activity/');
  final raw = res.data;
  final list = raw is Map && raw['events'] is List
      ? raw['events'] as List
      : raw is List
          ? raw
          : <dynamic>[];
  return list.whereType<Map>().map((e) => ActivityEvent.fromJson(Map<String, dynamic>.from(e))).toList();
});

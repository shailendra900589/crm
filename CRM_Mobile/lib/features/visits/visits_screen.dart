import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/network/api_client.dart';
import '../../core/theme/app_theme.dart';
import '../../core/widgets/lottie_box.dart';
import '../../models/models.dart';
import '../../providers/field_provider.dart';
import '../../providers/form_provider.dart';

class VisitsScreen extends ConsumerStatefulWidget {
  const VisitsScreen({super.key});

  @override
  ConsumerState<VisitsScreen> createState() => _VisitsScreenState();
}

class _VisitsScreenState extends ConsumerState<VisitsScreen> {
  final _searchCtrl = TextEditingController();
  Timer? _debounce;

  @override
  void initState() {
    super.initState();
    _searchCtrl.text = ref.read(visitSearchFilterProvider);
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _searchCtrl.dispose();
    super.dispose();
  }

  Future<void> _complete(BuildContext context, int id) async {
    final remarks = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Complete visit', style: TextStyle(fontWeight: FontWeight.w800)),
        content: TextField(controller: remarks, decoration: const InputDecoration(labelText: 'Remarks'), maxLines: 2),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Complete')),
        ],
      ),
    );
    final text = remarks.text.trim();
    remarks.dispose();
    if (ok != true) return;
    try {
      final api = ref.read(apiClientProvider);
      await api.patch('/api/visits/$id/complete/', data: {
        if (text.isNotEmpty) 'remarks': text,
      });
      ref.invalidate(visitsProvider);
      ref.invalidate(allVisitsProvider);
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Visit completed')));
      }
    } catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(ref.read(apiClientProvider).errorMessage(e))),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final visits = ref.watch(allVisitsProvider);
    final statusFilter = ref.watch(visitStatusFilterProvider);
    final dateFilter = ref.watch(visitDateFilterProvider);
    final teamFilter = ref.watch(visitTeamFilterProvider);
    final bdmFilter = ref.watch(visitBdmFilterProvider);
    final ws = ref.watch(mobileWorkspaceProvider).valueOrNull;
    final teams = ws?.teams ?? const <TeamOption>[];
    final bdms = ws?.bdms ?? const <BdmOption>[];

    return Scaffold(
      appBar: AppBar(
        title: const Text('My Visits', style: TextStyle(fontWeight: FontWeight.w800, color: AppColors.ocean)),
        actions: [
          IconButton(onPressed: () => ref.invalidate(allVisitsProvider), icon: const Icon(Icons.refresh_rounded)),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 6),
            child: TextField(
              controller: _searchCtrl,
              onChanged: (v) {
                _debounce?.cancel();
                _debounce = Timer(const Duration(milliseconds: 300), () {
                  ref.read(visitSearchFilterProvider.notifier).state = v.trim();
                });
              },
              decoration: InputDecoration(
                hintText: 'Search lead, city, remarks…',
                prefixIcon: const Icon(Icons.search_rounded, size: 20),
                isDense: true,
                suffixIcon: _searchCtrl.text.isNotEmpty
                    ? IconButton(
                        icon: const Icon(Icons.close_rounded, size: 18),
                        onPressed: () {
                          _searchCtrl.clear();
                          ref.read(visitSearchFilterProvider.notifier).state = '';
                        },
                      )
                    : null,
              ),
            ),
          ),
          SizedBox(
            height: 44,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 16),
              children: [
                for (final d in const [
                  MapEntry('', 'All Dates'),
                  MapEntry('today', 'Today'),
                  MapEntry('upcoming', 'Upcoming'),
                ]) ...[
                  ChoiceChip(
                    label: Text(d.value, style: const TextStyle(fontSize: 12)),
                    selected: dateFilter == d.key,
                    onSelected: (_) => ref.read(visitDateFilterProvider.notifier).state = d.key,
                  ),
                  const SizedBox(width: 6),
                ],
                for (final s in const [
                  MapEntry('scheduled', 'Scheduled'),
                  MapEntry('completed', 'Completed'),
                  MapEntry('missed', 'Missed'),
                ]) ...[
                  ChoiceChip(
                    label: Text(s.value, style: const TextStyle(fontSize: 12)),
                    selected: statusFilter == s.key,
                    onSelected: (_) {
                      ref.read(visitStatusFilterProvider.notifier).state = statusFilter == s.key ? '' : s.key;
                    },
                  ),
                  const SizedBox(width: 6),
                ],
                if (teams.isNotEmpty) ...[
                  PopupMenuButton<int>(
                    onSelected: (v) {
                      ref.read(visitTeamFilterProvider.notifier).state = v == -1 ? null : v;
                      ref.read(visitBdmFilterProvider.notifier).state = null;
                    },
                    itemBuilder: (_) => [
                      const PopupMenuItem(value: -1, child: Text('All Teams')),
                      for (final t in teams) PopupMenuItem(value: t.id, child: Text(t.name)),
                    ],
                    child: Chip(
                      label: Text(
                        teams.where((t) => t.id == teamFilter).firstOrNull?.name ?? 'Team',
                        style: const TextStyle(fontSize: 12),
                      ),
                    ),
                  ),
                  const SizedBox(width: 6),
                ],
                if (bdms.isNotEmpty)
                  PopupMenuButton<int>(
                    onSelected: (v) => ref.read(visitBdmFilterProvider.notifier).state = v == -1 ? null : v,
                    itemBuilder: (_) => [
                      const PopupMenuItem(value: -1, child: Text('All BDMs')),
                      for (final b in bdms) PopupMenuItem(value: b.id, child: Text(b.name)),
                    ],
                    child: Chip(
                      label: Text(
                        bdms.where((b) => b.id == bdmFilter).firstOrNull?.name ?? 'BDM',
                        style: const TextStyle(fontSize: 12),
                      ),
                    ),
                  ),
              ],
            ),
          ),
          Expanded(
            child: visits.when(
              data: (list) {
                if (list.isEmpty) {
                  return ListView(
                    children: const [
                      SizedBox(height: 40),
                      LottieBox(url: LottieBox.empty, height: 150),
                      Center(child: Text('No visits matching filters')),
                    ],
                  );
                }
                return RefreshIndicator(
                  onRefresh: () async => ref.invalidate(allVisitsProvider),
                  child: ListView.separated(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
                    itemCount: list.length,
                    separatorBuilder: (context, index) => const SizedBox(height: 10),
                    itemBuilder: (context, i) {
                      final v = list[i];
                      return Card(
                        child: Padding(
                          padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              ListTile(
                                contentPadding: EdgeInsets.zero,
                                title: Text(v.leadName, style: const TextStyle(fontWeight: FontWeight.w700)),
                                subtitle: Text([
                                  if (v.scheduledDate.isNotEmpty) v.scheduledDate,
                                  v.status,
                                  if (v.visitType.isNotEmpty) v.visitType,
                                  if (v.merchantCity.isNotEmpty) v.merchantCity,
                                ].join(' · ')),
                                trailing: const Icon(Icons.chevron_right_rounded),
                                onTap: v.lead > 0 ? () => context.push('/leads/${v.lead}') : null,
                              ),
                              if (v.isScheduled)
                                Align(
                                  alignment: Alignment.centerRight,
                                  child: FilledButton.tonal(
                                    onPressed: () => _complete(context, v.id),
                                    child: const Text('Mark complete'),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      );
                    },
                  ),
                );
              },
              loading: () => const Center(child: CircularProgressIndicator()),
              error: (e, _) => Center(child: Text('$e')),
            ),
          ),
        ],
      ),
    );
  }
}

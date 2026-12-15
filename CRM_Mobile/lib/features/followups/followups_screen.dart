import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/theme/app_theme.dart';
import '../../core/widgets/lottie_box.dart';
import '../../models/models.dart';
import '../../providers/field_provider.dart';
import '../../providers/form_provider.dart';

class FollowUpsScreen extends ConsumerStatefulWidget {
  const FollowUpsScreen({super.key});

  @override
  ConsumerState<FollowUpsScreen> createState() => _FollowUpsScreenState();
}

class _FollowUpsScreenState extends ConsumerState<FollowUpsScreen> {
  final _searchCtrl = TextEditingController();
  Timer? _debounce;

  @override
  void initState() {
    super.initState();
    _searchCtrl.text = ref.read(followUpSearchFilterProvider);
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _searchCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final hub = ref.watch(followUpsProvider);
    final teamFilter = ref.watch(followUpTeamFilterProvider);
    final bdmFilter = ref.watch(followUpBdmFilterProvider);
    final ws = ref.watch(mobileWorkspaceProvider).valueOrNull;
    final teams = ws?.teams ?? const <TeamOption>[];
    final bdms = ws?.bdms ?? const <BdmOption>[];

    return Scaffold(
      appBar: AppBar(
        title: const Text('Follow-ups', style: TextStyle(fontWeight: FontWeight.w800, color: AppColors.ocean)),
        actions: [
          IconButton(onPressed: () => ref.invalidate(followUpsProvider), icon: const Icon(Icons.refresh_rounded)),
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
                  ref.read(followUpSearchFilterProvider.notifier).state = v.trim();
                });
              },
              decoration: InputDecoration(
                hintText: 'Search merchant, mobile, city, BDM…',
                prefixIcon: const Icon(Icons.search_rounded, size: 20),
                isDense: true,
                suffixIcon: _searchCtrl.text.isNotEmpty
                    ? IconButton(
                        icon: const Icon(Icons.close_rounded, size: 18),
                        onPressed: () {
                          _searchCtrl.clear();
                          ref.read(followUpSearchFilterProvider.notifier).state = '';
                        },
                      )
                    : null,
              ),
            ),
          ),
          if (teams.isNotEmpty || bdms.isNotEmpty)
            SizedBox(
              height: 44,
              child: ListView(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.symmetric(horizontal: 16),
                children: [
                  if (teams.isNotEmpty) ...[
                    PopupMenuButton<int>(
                      onSelected: (v) {
                        ref.read(followUpTeamFilterProvider.notifier).state = v == -1 ? null : v;
                        ref.read(followUpBdmFilterProvider.notifier).state = null;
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
                  if (bdms.isNotEmpty) ...[
                    PopupMenuButton<int>(
                      onSelected: (v) => ref.read(followUpBdmFilterProvider.notifier).state = v == -1 ? null : v,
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
                    const SizedBox(width: 6),
                  ],
                  if (teamFilter != null || bdmFilter != null || _searchCtrl.text.isNotEmpty)
                    ActionChip(
                      label: const Text('Reset', style: TextStyle(fontSize: 12)),
                      onPressed: () {
                        _searchCtrl.clear();
                        ref.read(followUpSearchFilterProvider.notifier).state = '';
                        ref.read(followUpTeamFilterProvider.notifier).state = null;
                        ref.read(followUpBdmFilterProvider.notifier).state = null;
                      },
                    ),
                ],
              ),
            ),
          Expanded(
            child: hub.when(
              data: (data) {
                final sections = <(String, Color, List<LeadItem>)>[
                  ('Overdue (${data.counts['overdue'] ?? 0})', AppColors.coral, data.overdue),
                  ('Due today (${data.counts['due_today'] ?? 0})', AppColors.warning, data.dueToday),
                  ('Upcoming (${data.counts['upcoming'] ?? 0})', AppColors.ocean, data.upcoming),
                ];
                final empty = data.overdue.isEmpty && data.dueToday.isEmpty && data.upcoming.isEmpty;
                if (empty) {
                  return ListView(
                    children: const [
                      SizedBox(height: 40),
                      LottieBox(url: LottieBox.team, height: 140),
                      Center(child: Text('All clear — no follow-ups queued')),
                    ],
                  );
                }
                return RefreshIndicator(
                  onRefresh: () async => ref.invalidate(followUpsProvider),
                  child: ListView(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
                    children: [
                      for (final section in sections) ...[
                        if (section.$3.isNotEmpty) ...[
                          Padding(
                            padding: const EdgeInsets.only(top: 8, bottom: 8),
                            child: Text(
                              section.$1,
                              style: TextStyle(fontWeight: FontWeight.w800, color: section.$2, fontSize: 16),
                            ),
                          ),
                          ...section.$3.map(
                            (l) => Card(
                              child: ListTile(
                                title: Text(l.merchantName, style: const TextStyle(fontWeight: FontWeight.w700)),
                                subtitle: Text([
                                  if (l.followUpDate != null)
                                    'FU ${l.followUpDate!.length >= 10 ? l.followUpDate!.substring(0, 10) : l.followUpDate}',
                                  l.statusDisplay,
                                  if (l.bdmName != null && l.bdmName!.isNotEmpty) l.bdmName!,
                                  if (l.merchantCity.isNotEmpty) l.merchantCity,
                                ].join(' · ')),
                                trailing: const Icon(Icons.chevron_right_rounded),
                                onTap: () => context.push('/leads/${l.id}'),
                              ),
                            ),
                          ),
                        ],
                      ],
                    ],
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

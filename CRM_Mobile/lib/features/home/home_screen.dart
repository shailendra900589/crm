import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/theme/app_theme.dart';
import '../../core/widgets/kpi_card.dart';
import '../../core/widgets/lottie_box.dart';
import '../../models/models.dart';
import '../../providers/auth_provider.dart';
import '../../providers/form_provider.dart';
import '../../providers/project_provider.dart';

class HomeScreen extends ConsumerWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final user = ref.watch(authProvider).user;
    final wsAsync = ref.watch(mobileWorkspaceProvider);
    final activeId = ref.watch(activeProjectProvider);
    final filter = ref.watch(homeFilterProvider);
    final workdesk = user?.isLeader == true ? 'Team Workdesk' : 'My Workdesk';

    ref.listen(mobileWorkspaceProvider, (_, next) {
      next.whenData((ws) {
        if (ws.projects.isNotEmpty) {
          ref.read(activeProjectProvider.notifier).ensureDefault(ws.projects);
        }
      });
    });

    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Hi, ${user?.displayName ?? 'there'}',
              style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 18, color: AppColors.ocean),
            ),
            Text(
              '${user?.role ?? ''} · ${user?.organizationName ?? workdesk}',
              style: TextStyle(fontSize: 12, color: AppColors.ink.withValues(alpha: 0.5)),
            ),
          ],
        ),
        actions: [
          IconButton(
            onPressed: () => ref.invalidate(mobileWorkspaceProvider),
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      body: RefreshIndicator(
        color: AppColors.ocean,
        onRefresh: () async {
          ref.invalidate(mobileWorkspaceProvider);
          await ref.read(formSyncProvider.notifier).refresh(force: true);
        },
        child: wsAsync.when(
          loading: () => ListView(
            padding: const EdgeInsets.all(40),
            children: const [Center(child: CircularProgressIndicator())],
          ),
          error: (e, _) => ListView(
            padding: const EdgeInsets.all(24),
            children: [
              const LottieBox(url: LottieBox.empty, height: 120),
              Text('$e', textAlign: TextAlign.center),
            ],
          ),
          data: (ws) {
            final d = ws.dashboard;
            final list = ws.projects;
            final selected = activeId != null && list.any((p) => p.id == activeId)
                ? activeId
                : (ws.activeProjectId ?? (list.isNotEmpty ? list.first.id : null));
            final f = ws.customForm;

            return ListView(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
              children: [
                Text(workdesk, style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16, color: AppColors.ocean)),
                const SizedBox(height: 10),
                if (list.isEmpty)
                  const Text('No projects assigned')
                else
                  DropdownButtonFormField<int>(
                    key: ValueKey('project-$selected'),
                    initialValue: selected,
                    decoration: const InputDecoration(
                      labelText: 'Active project',
                      prefixIcon: Icon(Icons.folder_outlined),
                    ),
                    items: list.map((p) => DropdownMenuItem(value: p.id, child: Text(p.name))).toList(),
                    onChanged: (v) {
                      if (v != null) {
                        ref.read(activeProjectProvider.notifier).setProject(v);
                        ref.read(homeFilterProvider.notifier).state = filter.copyWith(clearTeam: true, clearBdm: true);
                      }
                    },
                  ),
                const SizedBox(height: 10),
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  child: Row(
                    children: [
                      for (final p in const [
                        MapEntry('', 'All Dates'),
                        MapEntry('today', 'Today'),
                        MapEntry('7d', '7 Days'),
                        MapEntry('this_month', 'This Month'),
                      ])
                        Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: ChoiceChip(
                            label: Text(p.value, style: const TextStyle(fontSize: 12)),
                            selected: filter.range == p.key,
                            onSelected: (_) {
                              ref.read(homeFilterProvider.notifier).state = filter.copyWith(
                                range: filter.range == p.key ? '' : p.key,
                              );
                            },
                          ),
                        ),
                      if (filter.hasAny)
                        ActionChip(
                          avatar: const Icon(Icons.close_rounded, size: 16),
                          label: const Text('Reset', style: TextStyle(fontSize: 12)),
                          onPressed: () => ref.read(homeFilterProvider.notifier).state = const CrmFilterState(),
                        ),
                    ],
                  ),
                ),
                if (ws.teams.isNotEmpty || ws.bdms.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      if (ws.teams.isNotEmpty)
                        Expanded(
                          child: DropdownButtonFormField<int?>(
                            key: ValueKey('team-${filter.teamId}'),
                            initialValue: ws.teams.any((t) => t.id == filter.teamId) ? filter.teamId : null,
                            decoration: const InputDecoration(
                              labelText: 'Team',
                              isDense: true,
                              contentPadding: EdgeInsets.symmetric(horizontal: 10, vertical: 10),
                            ),
                            items: [
                              const DropdownMenuItem<int?>(value: null, child: Text('All Teams')),
                              ...ws.teams.map((t) => DropdownMenuItem<int?>(value: t.id, child: Text(t.name))),
                            ],
                            onChanged: (v) {
                              final matched = ws.teams.where((t) => t.id == v).firstOrNull;
                              final keepBdm = matched == null ||
                                  matched.members.isEmpty ||
                                  (filter.bdmId != null && matched.members.contains(filter.bdmId));
                              ref.read(homeFilterProvider.notifier).state = filter.copyWith(
                                teamId: v,
                                clearTeam: v == null,
                                clearBdm: !keepBdm,
                              );
                            },
                          ),
                        ),
                      if (ws.teams.isNotEmpty && ws.bdms.isNotEmpty) const SizedBox(width: 8),
                      if (ws.bdms.isNotEmpty)
                        Expanded(
                          child: () {
                            final activeTeam = ws.teams.where((t) => t.id == filter.teamId).firstOrNull;
                            final visibleBdms = activeTeam != null && activeTeam.members.isNotEmpty
                                ? ws.bdms.where((b) => activeTeam.members.contains(b.id)).toList()
                                : ws.bdms;
                            return DropdownButtonFormField<int?>(
                              key: ValueKey('bdm-${filter.teamId}-${filter.bdmId}'),
                              initialValue: visibleBdms.any((b) => b.id == filter.bdmId) ? filter.bdmId : null,
                              decoration: const InputDecoration(
                                labelText: 'BDM',
                                isDense: true,
                                contentPadding: EdgeInsets.symmetric(horizontal: 10, vertical: 10),
                              ),
                              items: [
                                const DropdownMenuItem<int?>(value: null, child: Text('All BDMs')),
                                ...visibleBdms.map((b) => DropdownMenuItem<int?>(value: b.id, child: Text(b.name))),
                              ],
                              onChanged: (v) {
                                ref.read(homeFilterProvider.notifier).state = filter.copyWith(
                                  bdmId: v,
                                  clearBdm: v == null,
                                );
                              },
                            );
                          }(),
                        ),
                    ],
                  ),
                ],
                const SizedBox(height: 14),
                if (f != null)
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: AppColors.mist,
                      borderRadius: BorderRadius.circular(16),
                    ),
                    child: Row(
                      children: [
                        const Icon(Icons.sync_rounded, color: AppColors.ocean, size: 18),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            'Form live · ${f.title}${f.updatedAt.length >= 16 ? ' · v ${f.updatedAt.substring(0, 16)}' : ''}',
                            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                          ),
                        ),
                      ],
                    ),
                  ),
                const SizedBox(height: 14),
                Column(
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: KpiCard(
                            label: user?.isLeader == true ? 'Team leads' : 'Leads',
                            value: '${d.totalLeads}',
                          ),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: KpiCard(
                            label: 'Confirmed',
                            value: '${d.ordersConfirmed}',
                            accent: AppColors.success,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        Expanded(
                          child: KpiCard(
                            label: 'Follow-ups',
                            value: '${d.followUpsDueToday}',
                            accent: AppColors.warning,
                          ),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: KpiCard(
                            label: 'Conversion',
                            value: '${d.conversionRate.toStringAsFixed(0)}%',
                            accent: AppColors.coral,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 16),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text('Today snapshot', style: TextStyle(fontWeight: FontWeight.w800, fontSize: 16)),
                            const SizedBox(height: 12),
                            _Bar(label: 'Confirmed', value: d.ordersConfirmed, color: AppColors.success, max: d.totalLeads),
                            const SizedBox(height: 8),
                            _Bar(label: 'Follow-ups', value: d.followUpsDueToday, color: AppColors.warning, max: d.totalLeads),
                            const SizedBox(height: 8),
                            _Bar(
                              label: 'Open',
                              value: (d.totalLeads - d.ordersConfirmed).clamp(0, 999999),
                              color: AppColors.ocean,
                              max: d.totalLeads,
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                    if (user?.canPage('leads') != false)
                      FilledButton.icon(
                        onPressed: () => context.go('/form'),
                        icon: const Icon(Icons.dynamic_form_rounded),
                        label: const Text('Start step-by-step onboarding'),
                      ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        if (user?.canPage('follow-ups') != false)
                          Expanded(
                            child: OutlinedButton.icon(
                              onPressed: () => context.push('/follow-ups'),
                              icon: const Icon(Icons.event_available_rounded, size: 18),
                              label: Text('Follow-ups (${d.followUpsDueToday})'),
                            ),
                          ),
                        if (user?.canPage('follow-ups') != false && user?.canPage('visits') != false)
                          const SizedBox(width: 8),
                        if (user?.canPage('visits') != false)
                          Expanded(
                            child: OutlinedButton.icon(
                              onPressed: () => context.go('/visits'),
                              icon: const Icon(Icons.place_outlined, size: 18),
                              label: const Text('Visits'),
                            ),
                          ),
                      ],
                    ),
                  ],
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

class _Bar extends StatelessWidget {
  const _Bar({required this.label, required this.value, required this.color, required this.max});

  final String label;
  final int value;
  final Color color;
  final int max;

  @override
  Widget build(BuildContext context) {
    final pct = max <= 0 ? 0.0 : (value / max).clamp(0.0, 1.0);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(child: Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600))),
            Text('$value', style: TextStyle(fontWeight: FontWeight.w800, color: color)),
          ],
        ),
        const SizedBox(height: 4),
        ClipRRect(
          borderRadius: BorderRadius.circular(6),
          child: LinearProgressIndicator(
            value: pct == 0 ? 0.02 : pct,
            minHeight: 8,
            backgroundColor: AppColors.mist,
            color: color,
          ),
        ),
      ],
    );
  }
}

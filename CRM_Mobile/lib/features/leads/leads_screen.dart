import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../core/theme/app_theme.dart';
import '../../core/widgets/lottie_box.dart';
import '../../models/models.dart';
import '../../providers/auth_provider.dart';
import '../../providers/form_provider.dart';
import '../../providers/project_provider.dart';

class LeadsScreen extends ConsumerStatefulWidget {
  const LeadsScreen({super.key});

  @override
  ConsumerState<LeadsScreen> createState() => _LeadsScreenState();
}

class _LeadsScreenState extends ConsumerState<LeadsScreen> {
  final _searchCtrl = TextEditingController();
  Timer? _debounce;

  @override
  void initState() {
    super.initState();
    _searchCtrl.text = ref.read(leadFilterProvider).q;
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _searchCtrl.dispose();
    super.dispose();
  }

  void _onSearchChanged(String val) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 300), () {
      final f = ref.read(leadFilterProvider);
      ref.read(leadFilterProvider.notifier).state = f.copyWith(q: val.trim());
    });
  }

  Future<void> _pickTeam(List<TeamOption> teams, CrmFilterState filter) async {
    final chosen = await showModalBottomSheet<int?>(
      context: context,
      builder: (ctx) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          children: [
            const ListTile(title: Text('Filter by Team', style: TextStyle(fontWeight: FontWeight.w800))),
            ListTile(
              title: const Text('All Teams'),
              trailing: filter.teamId == null ? const Icon(Icons.check_rounded) : null,
              onTap: () => Navigator.pop(ctx, -1),
            ),
            for (final t in teams)
              ListTile(
                title: Text(t.name),
                trailing: filter.teamId == t.id ? const Icon(Icons.check_rounded) : null,
                onTap: () => Navigator.pop(ctx, t.id),
              ),
          ],
        ),
      ),
    );
    if (chosen == null) return;
    if (chosen == -1) {
      ref.read(leadFilterProvider.notifier).state = filter.copyWith(clearTeam: true);
    } else {
      final t = teams.where((x) => x.id == chosen).firstOrNull;
      final keepBdm = t == null || t.members.isEmpty || (filter.bdmId != null && t.members.contains(filter.bdmId));
      ref.read(leadFilterProvider.notifier).state = filter.copyWith(
        teamId: chosen,
        clearBdm: !keepBdm,
      );
    }
  }

  Future<void> _pickBdm(List<BdmOption> bdms, CrmFilterState filter) async {
    final chosen = await showModalBottomSheet<int?>(
      context: context,
      builder: (ctx) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          children: [
            const ListTile(title: Text('Filter by BDM', style: TextStyle(fontWeight: FontWeight.w800))),
            ListTile(
              title: const Text('All BDMs'),
              trailing: filter.bdmId == null ? const Icon(Icons.check_rounded) : null,
              onTap: () => Navigator.pop(ctx, -1),
            ),
            for (final b in bdms)
              ListTile(
                title: Text(b.name),
                subtitle: b.role.isNotEmpty ? Text(b.role) : null,
                trailing: filter.bdmId == b.id ? const Icon(Icons.check_rounded) : null,
                onTap: () => Navigator.pop(ctx, b.id),
              ),
          ],
        ),
      ),
    );
    if (chosen == null) return;
    if (chosen == -1) {
      ref.read(leadFilterProvider.notifier).state = filter.copyWith(clearBdm: true);
    } else {
      ref.read(leadFilterProvider.notifier).state = filter.copyWith(bdmId: chosen);
    }
  }

  @override
  Widget build(BuildContext context) {
    final leads = ref.watch(leadsProvider);
    final filter = ref.watch(leadFilterProvider);
    final ws = ref.watch(mobileWorkspaceProvider).valueOrNull;
    final teams = ws?.teams ?? const <TeamOption>[];
    final activeTeam = teams.where((t) => t.id == filter.teamId).firstOrNull;
    final allBdms = ws?.bdms ?? const <BdmOption>[];
    final bdms = activeTeam != null && activeTeam.members.isNotEmpty
        ? allBdms.where((b) => activeTeam.members.contains(b.id)).toList()
        : allBdms;

    final user = ref.watch(authProvider).user;
    final title = user?.isLeader == true ? 'Team Leads' : 'My Leads';
    final activeId = ref.watch(activeProjectProvider);
    final freshDirect = (ref.watch(projectsProvider).valueOrNull ?? const [])
        .any((p) => p.id == activeId && p.freshDirectEnabled);

    return Scaffold(
      appBar: AppBar(
        title: Text(title, style: const TextStyle(fontWeight: FontWeight.w800, color: AppColors.ocean)),
        actions: [
          IconButton(
            onPressed: () => ref.invalidate(leadsProvider),
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      floatingActionButton: freshDirect
          ? FloatingActionButton.extended(
              backgroundColor: AppColors.coral,
              foregroundColor: Colors.white,
              onPressed: () => context.go('/form'),
              icon: const Icon(Icons.add_rounded),
              label: const Text('Fresh Direct'),
            )
          : null,
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 6),
            child: TextField(
              controller: _searchCtrl,
              onChanged: _onSearchChanged,
              decoration: InputDecoration(
                hintText: 'Search merchant, mobile, city, BDM…',
                prefixIcon: const Icon(Icons.search_rounded, size: 20),
                isDense: true,
                suffixIcon: _searchCtrl.text.isNotEmpty
                    ? IconButton(
                        icon: const Icon(Icons.close_rounded, size: 18),
                        onPressed: () {
                          _searchCtrl.clear();
                          ref.read(leadFilterProvider.notifier).state = filter.copyWith(q: '');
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
                FilterChip(
                  label: const Text('Overdue', style: TextStyle(fontSize: 12)),
                  selected: filter.overdueOnly,
                  onSelected: (v) => ref.read(leadFilterProvider.notifier).state = filter.copyWith(overdueOnly: v),
                ),
                const SizedBox(width: 6),
                for (final r in const [
                  MapEntry('today', 'Today'),
                  MapEntry('7d', '7D'),
                  MapEntry('this_month', 'Month'),
                ]) ...[
                  ChoiceChip(
                    label: Text(r.value, style: const TextStyle(fontSize: 12)),
                    selected: filter.range == r.key,
                    onSelected: (_) {
                      ref.read(leadFilterProvider.notifier).state = filter.copyWith(
                        range: filter.range == r.key ? '' : r.key,
                      );
                    },
                  ),
                  const SizedBox(width: 6),
                ],
                PopupMenuButton<String>(
                  initialValue: filter.status,
                  onSelected: (v) => ref.read(leadFilterProvider.notifier).state = filter.copyWith(status: v),
                  itemBuilder: (_) => [
                    const PopupMenuItem(value: '', child: Text('All Statuses')),
                    for (final s in LeadItem.statusOptions)
                      PopupMenuItem(value: s.key, child: Text(s.value)),
                  ],
                  child: Chip(
                    avatar: const Icon(Icons.flag_outlined, size: 16),
                    label: Text(
                      filter.status.isEmpty
                          ? 'Status'
                          : LeadItem.statusOptions.where((s) => s.key == filter.status).firstOrNull?.value ?? filter.status,
                      style: const TextStyle(fontSize: 12),
                    ),
                  ),
                ),
                if (teams.isNotEmpty) ...[
                  const SizedBox(width: 6),
                  ActionChip(
                    avatar: const Icon(Icons.groups_outlined, size: 16),
                    label: Text(activeTeam?.name ?? 'Team', style: const TextStyle(fontSize: 12)),
                    onPressed: () => _pickTeam(teams, filter),
                  ),
                ],
                if (bdms.isNotEmpty) ...[
                  const SizedBox(width: 6),
                  ActionChip(
                    avatar: const Icon(Icons.person_outline_rounded, size: 16),
                    label: Text(
                      bdms.where((b) => b.id == filter.bdmId).firstOrNull?.name ?? 'BDM',
                      style: const TextStyle(fontSize: 12),
                    ),
                    onPressed: () => _pickBdm(bdms, filter),
                  ),
                ],
                if (filter.hasAny) ...[
                  const SizedBox(width: 6),
                  ActionChip(
                    avatar: const Icon(Icons.clear_all_rounded, size: 16),
                    label: const Text('Reset', style: TextStyle(fontSize: 12)),
                    onPressed: () {
                      _searchCtrl.clear();
                      ref.read(leadFilterProvider.notifier).state = const CrmFilterState();
                    },
                  ),
                ],
              ],
            ),
          ),
          Expanded(
            child: leads.when(
              data: (list) {
                if (list.isEmpty) {
                  return ListView(
                    children: [
                      const SizedBox(height: 40),
                      const LottieBox(url: LottieBox.empty, height: 160),
                      const SizedBox(height: 8),
                      Center(
                        child: Text(
                          filter.hasAny
                              ? 'No leads match current filters'
                              : 'No leads yet — open Form to onboard',
                        ),
                      ),
                    ],
                  );
                }
                return RefreshIndicator(
                  onRefresh: () async => ref.invalidate(leadsProvider),
                  child: ListView.separated(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 88),
                    itemCount: list.length,
                    separatorBuilder: (context, index) => const SizedBox(height: 10),
                    itemBuilder: (context, i) {
                      final l = list[i];
                      return Card(
                        child: ListTile(
                          contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                          title: Text(l.merchantName, style: const TextStyle(fontWeight: FontWeight.w700)),
                          subtitle: Text(
                            [
                              if (l.merchantCity.isNotEmpty) l.merchantCity,
                              l.statusDisplay,
                              if (l.productName != null) l.productName!,
                              if (user?.isLeader == true && l.bdmName != null && l.bdmName!.isNotEmpty) l.bdmName!,
                              if (l.submittedByName != null && l.submittedAt != null)
                                'Submitted ${l.submittedByName} (${l.submittedAt!.length >= 16 ? l.submittedAt!.substring(0, 16).replaceFirst('T', ' ') : l.submittedAt})',
                              if (l.followUpDate != null && l.followUpDate!.isNotEmpty)
                                'FU ${l.followUpDate!.length >= 10 ? l.followUpDate!.substring(0, 10) : l.followUpDate}',
                            ].join(' · '),
                          ),
                          trailing: const Icon(Icons.chevron_right_rounded),
                          onTap: () => context.push('/leads/${l.id}'),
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

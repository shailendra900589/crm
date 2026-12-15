import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:intl/intl.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../core/network/api_client.dart';
import '../../core/theme/app_theme.dart';
import '../../models/models.dart';
import '../../providers/field_provider.dart';
import '../../providers/form_provider.dart';

class LeadDetailScreen extends ConsumerStatefulWidget {
  const LeadDetailScreen({super.key, required this.leadId});

  final int leadId;

  @override
  ConsumerState<LeadDetailScreen> createState() => _LeadDetailScreenState();
}

class _LeadDetailScreenState extends ConsumerState<LeadDetailScreen> {
  bool _busy = false;

  String _fmtDt(String? raw) {
    if (raw == null || raw.isEmpty) return '—';
    final dt = DateTime.tryParse(raw)?.toLocal();
    if (dt == null) return raw.replaceFirst('T', ' ').substring(0, raw.length.clamp(0, 16));
    return DateFormat('dd MMM yyyy, hh:mm a').format(dt);
  }

  void _invalidateWorkspace() {
    ref.invalidate(leadWorkspaceProvider(widget.leadId));
    ref.invalidate(leadDetailProvider(widget.leadId));
    ref.invalidate(leadActivityProvider(widget.leadId));
    ref.invalidate(leadsProvider);
    ref.invalidate(followUpsProvider);
    ref.invalidate(dashboardProvider);
    ref.invalidate(mobileWorkspaceProvider);
  }

  Future<void> _patch(Map<String, dynamic> data) async {
    setState(() => _busy = true);
    try {
      final api = ref.read(apiClientProvider);
      await api.patch('/api/leads/${widget.leadId}/', data: data);
      _invalidateWorkspace();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Saved')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(ref.read(apiClientProvider).errorMessage(e))),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pickFollowUp(LeadItem lead) async {
    final initial = DateTime.tryParse(lead.followUpDate ?? '') ?? DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: DateTime.now().subtract(const Duration(days: 1)),
      lastDate: DateTime.now().add(const Duration(days: 365)),
    );
    if (picked == null) return;
    final api = ref.read(apiClientProvider);
    setState(() => _busy = true);
    try {
      await api.patch('/api/leads/${widget.leadId}/follow_up/', data: {
        'follow_up_date': DateFormat('yyyy-MM-dd').format(picked),
      });
      _invalidateWorkspace();
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(api.errorMessage(e))),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _logCall() async {
    String outcome = 'answered';
    final notes = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          title: const Text('Log call', style: TextStyle(fontWeight: FontWeight.w800)),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              DropdownButtonFormField<String>(
                initialValue: outcome,
                items: const [
                  DropdownMenuItem(value: 'answered', child: Text('Answered')),
                  DropdownMenuItem(value: 'no_answer', child: Text('No answer')),
                  DropdownMenuItem(value: 'busy', child: Text('Busy')),
                  DropdownMenuItem(value: 'callback', child: Text('Callback')),
                  DropdownMenuItem(value: 'interested', child: Text('Interested')),
                  DropdownMenuItem(value: 'not_interested', child: Text('Not interested')),
                ],
                onChanged: (v) => setLocal(() => outcome = v ?? outcome),
                decoration: const InputDecoration(labelText: 'Outcome'),
              ),
              const SizedBox(height: 10),
              TextField(controller: notes, decoration: const InputDecoration(labelText: 'Notes'), maxLines: 2),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
          ],
        ),
      ),
    );
    final noteText = notes.text.trim();
    notes.dispose();
    if (ok != true) return;
    setState(() => _busy = true);
    try {
      final api = ref.read(apiClientProvider);
      await api.post('/api/leads/${widget.leadId}/log-call/', data: {
        'outcome': outcome,
        if (noteText.isNotEmpty) 'notes': noteText,
      });
      _invalidateWorkspace();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Call logged')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(ref.read(apiClientProvider).errorMessage(e))),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final wsAsync = ref.watch(leadWorkspaceProvider(widget.leadId));

    return Scaffold(
      appBar: AppBar(
        title: const Text('Lead Workspace', style: TextStyle(fontWeight: FontWeight.w800, color: AppColors.ocean)),
        actions: [
          IconButton(
            onPressed: _invalidateWorkspace,
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      body: wsAsync.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (e, _) => Center(child: Text('$e')),
        data: (ws) {
          final lead = ws.lead;
          final products = ws.products;
          final form = ws.customForm;
          final schemaLabels = <String, String>{
            for (final f in form?.schema ?? const <FormFieldModel>[]) f.fieldId: f.label,
          };
          final filledAnswers = lead.customData.entries
              .where((e) => e.value != null && '${e.value}'.trim().isNotEmpty)
              .toList();

          return ListView(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
            children: [
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        lead.merchantName,
                        style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800, color: AppColors.ocean),
                      ),
                      const SizedBox(height: 6),
                      Text([
                        if (lead.merchantMobile.isNotEmpty) lead.merchantMobile,
                        if (lead.merchantCity.isNotEmpty) lead.merchantCity,
                        if (lead.productName != null) lead.productName!,
                        if (lead.bdmName != null && lead.bdmName!.isNotEmpty) 'BDM ${lead.bdmName}',
                      ].join(' · ')),
                      if (lead.brandName.isNotEmpty)
                        Text(lead.brandName, style: TextStyle(color: AppColors.ink.withValues(alpha: 0.55))),
                      const SizedBox(height: 10),
                      Wrap(
                        spacing: 8,
                        runSpacing: 6,
                        children: [
                          Chip(label: Text(lead.statusDisplay), backgroundColor: AppColors.mist),
                          if (lead.followUpDate != null && lead.followUpDate!.isNotEmpty)
                            Chip(
                              avatar: const Icon(Icons.event, size: 16),
                              label: Text('FU ${lead.followUpDate!.substring(0, 10)}'),
                            ),
                          if (ws.verificationStatusDisplay != null)
                            Chip(
                              avatar: const Icon(Icons.verified_outlined, size: 16),
                              label: Text('Verify: ${ws.verificationStatusDisplay}'),
                            ),
                        ],
                      ),
                      if (lead.submittedByName != null || lead.submittedAt != null) ...[
                        const Divider(height: 20),
                        Text(
                          'Submitted by: ${lead.submittedByName ?? '—'} · ${_fmtDt(lead.submittedAt)}',
                          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                        ),
                        if (lead.firstSubmittedByName != null && lead.firstSubmittedByName != lead.submittedByName)
                          Padding(
                            padding: const EdgeInsets.only(top: 2),
                            child: Text(
                              'First submitted: ${lead.firstSubmittedByName} · ${_fmtDt(lead.firstSubmittedAt)}',
                              style: TextStyle(fontSize: 11, color: AppColors.ink.withValues(alpha: 0.6)),
                            ),
                          ),
                        if (lead.submissionLocation != null) ...[
                          const SizedBox(height: 8),
                          InkWell(
                            borderRadius: BorderRadius.circular(10),
                            onTap: () async {
                              final loc = lead.submissionLocation!;
                              final uri = Uri.parse('https://maps.google.com/?q=${loc.latitude},${loc.longitude}');
                              await launchUrl(uri, mode: LaunchMode.externalApplication);
                            },
                            child: Container(
                              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                              decoration: BoxDecoration(
                                color: AppColors.ocean.withValues(alpha: 0.08),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Row(
                                children: [
                                  const Icon(Icons.location_on_rounded, size: 16, color: AppColors.ocean),
                                  const SizedBox(width: 6),
                                  Expanded(
                                    child: Text(
                                      lead.submissionLocation!.address.isNotEmpty
                                          ? lead.submissionLocation!.address
                                          : '${lead.submissionLocation!.latitude.toStringAsFixed(5)}, ${lead.submissionLocation!.longitude.toStringAsFixed(5)}',
                                      style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700),
                                    ),
                                  ),
                                  const Icon(Icons.open_in_new_rounded, size: 14, color: AppColors.ocean),
                                ],
                              ),
                            ),
                          ),
                        ],
                      ],
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 12),
              const Text('Quick actions', style: TextStyle(fontWeight: FontWeight.w800)),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  FilledButton.icon(
                    onPressed: _busy ? null : () => context.push('/form?lead=${lead.id}'),
                    icon: const Icon(Icons.dynamic_form_rounded),
                    label: Text(filledAnswers.isEmpty ? 'Fill Form' : 'Update Form'),
                  ),
                  FilledButton.tonalIcon(
                    onPressed: _busy ? null : _logCall,
                    icon: const Icon(Icons.call_rounded),
                    label: const Text('Log call'),
                  ),
                  OutlinedButton.icon(
                    onPressed: _busy ? null : () => _pickFollowUp(lead),
                    icon: const Icon(Icons.calendar_month_rounded),
                    label: const Text('Follow-up'),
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
                      const Text('Status & Product', style: TextStyle(fontWeight: FontWeight.w700)),
                      const SizedBox(height: 8),
                      DropdownButtonFormField<String>(
                        key: ValueKey('status-${lead.status}'),
                        initialValue: LeadItem.statusOptions.any((e) => e.key == lead.status) ? lead.status : null,
                        items: LeadItem.statusOptions
                            .map((e) => DropdownMenuItem(value: e.key, child: Text(e.value)))
                            .toList(),
                        onChanged: _busy
                            ? null
                            : (v) {
                                if (v != null) _patch({'status': v});
                              },
                      ),
                      const SizedBox(height: 12),
                      DropdownButtonFormField<int>(
                        key: ValueKey('product-${lead.product}'),
                        initialValue:
                            lead.product != null && products.any((p) => p.id == lead.product) ? lead.product : null,
                        items: products.map((p) => DropdownMenuItem(value: p.id, child: Text(p.name))).toList(),
                        onChanged: _busy
                            ? null
                            : (v) {
                                if (v != null) _patch({'product': v});
                              },
                        decoration: const InputDecoration(hintText: 'Select product'),
                      ),
                      if (lead.notes.isNotEmpty) ...[
                        const SizedBox(height: 14),
                        const Text('Notes', style: TextStyle(fontWeight: FontWeight.w700)),
                        const SizedBox(height: 6),
                        Text(lead.notes, style: const TextStyle(fontSize: 13, height: 1.4)),
                      ],
                    ],
                  ),
                ),
              ),
              if (filledAnswers.isNotEmpty) ...[
                const SizedBox(height: 16),
                const Text('Submitted Form Answers', style: TextStyle(fontWeight: FontWeight.w800)),
                const SizedBox(height: 8),
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      children: filledAnswers.map((entry) {
                        final label = schemaLabels[entry.key] ?? entry.key.replaceAll('_', ' ');
                        final rawVal = '${entry.value}'.trim();
                        final lower = rawVal.split('?').first.toLowerCase();
                        final isUrl = rawVal.startsWith('http://') || rawVal.startsWith('https://') || rawVal.startsWith('/media/');
                        final isImg = isUrl &&
                            (lower.endsWith('.jpg') ||
                                lower.endsWith('.jpeg') ||
                                lower.endsWith('.png') ||
                                lower.endsWith('.webp') ||
                                lower.endsWith('.heic'));
                        final fullUrl = isUrl ? resolveCrmFileUrl(rawVal) : rawVal;
                        return Padding(
                          padding: const EdgeInsets.symmetric(vertical: 4),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Expanded(
                                flex: 2,
                                child: Text(label, style: TextStyle(fontSize: 12, color: AppColors.ink.withValues(alpha: 0.65))),
                              ),
                              Expanded(
                                flex: 3,
                                child: isImg
                                    ? Align(
                                        alignment: Alignment.centerRight,
                                        child: GestureDetector(
                                          onTap: () => showDialog<void>(
                                            context: context,
                                            builder: (ctx) => Dialog(
                                              child: InteractiveViewer(
                                                child: Image.network(fullUrl, fit: BoxFit.contain),
                                              ),
                                            ),
                                          ),
                                          child: ClipRRect(
                                            borderRadius: BorderRadius.circular(8),
                                            child: Image.network(
                                              fullUrl,
                                              height: 76,
                                              width: 112,
                                              fit: BoxFit.cover,
                                              errorBuilder: (ctx, err, st) => Text(
                                                'View photo',
                                                textAlign: TextAlign.right,
                                                style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: AppColors.ocean),
                                              ),
                                            ),
                                          ),
                                        ),
                                      )
                                    : isUrl
                                        ? Align(
                                            alignment: Alignment.centerRight,
                                            child: TextButton.icon(
                                              style: TextButton.styleFrom(
                                                padding: EdgeInsets.zero,
                                                minimumSize: const Size(0, 28),
                                                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                                              ),
                                              onPressed: () => launchUrl(Uri.parse(fullUrl), mode: LaunchMode.externalApplication),
                                              icon: const Icon(Icons.open_in_new_rounded, size: 14),
                                              label: const Text('Open file', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700)),
                                            ),
                                          )
                                        : Text(rawVal, textAlign: TextAlign.right, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700)),
                              ),
                            ],
                          ),
                        );
                      }).toList(),
                    ),
                  ),
                ),
              ],
              if (ws.submissionHistory.isNotEmpty) ...[
                const SizedBox(height: 16),
                const Text('Submission History', style: TextStyle(fontWeight: FontWeight.w800)),
                const SizedBox(height: 8),
                ...ws.submissionHistory.take(15).map(
                      (h) => Card(
                        child: ListTile(
                          dense: true,
                          leading: const Icon(Icons.history_rounded, color: AppColors.ocean),
                          title: Text('${h.submittedByName ?? 'System'} · ${h.actionDisplay}', style: const TextStyle(fontWeight: FontWeight.w700)),
                          subtitle: Text('${h.answerCount} fields · ${_fmtDt(h.submittedAt)}'),
                        ),
                      ),
                    ),
              ],
              const SizedBox(height: 16),
              const Text('Activity', style: TextStyle(fontWeight: FontWeight.w800)),
              const SizedBox(height: 8),
              if (ws.activity.isEmpty)
                const Text('No activity yet')
              else
                ...ws.activity.take(20).map(
                      (e) => Card(
                        child: ListTile(
                          dense: true,
                          title: Text(e.title, style: const TextStyle(fontWeight: FontWeight.w700)),
                          subtitle: Text([
                            if (e.detail.isNotEmpty) e.detail,
                            if (e.actor.isNotEmpty) e.actor,
                            if (e.at.isNotEmpty) _fmtDt(e.at),
                          ].join(' · ')),
                        ),
                      ),
                    ),
            ],
          );
        },
      ),
    );
  }
}

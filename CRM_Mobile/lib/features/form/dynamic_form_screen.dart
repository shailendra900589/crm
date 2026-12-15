import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';

import '../../core/location/location_service.dart';
import '../../core/network/api_client.dart';
import '../../core/theme/app_theme.dart';
import '../../core/widgets/lottie_box.dart';
import '../../models/models.dart';
import '../../providers/field_provider.dart';
import '../../providers/form_provider.dart';
import '../../providers/project_provider.dart';

class DynamicFormScreen extends ConsumerStatefulWidget {
  const DynamicFormScreen({super.key, this.leadId});

  final int? leadId;

  @override
  ConsumerState<DynamicFormScreen> createState() => _DynamicFormScreenState();
}

class _DynamicFormScreenState extends ConsumerState<DynamicFormScreen> {
  final _answers = <String, dynamic>{};
  final _freshName = TextEditingController();
  final _freshMobile = TextEditingController();
  final _freshCity = TextEditingController();
  int? _leadId;
  int? _prefilledLeadId;
  int? _productId;
  bool _submitting = false;
  bool _uploading = false;
  String? _error;
  bool _success = false;
  int _step = 0;
  GeoPointResult? _lastPhotoLocation;
  final _photoLocations = <String, GeoPointResult>{};

  @override
  void initState() {
    super.initState();
    _leadId = widget.leadId;
    // Warm up GPS silently so India Map pinning is ready on form submit
    LocationService.capture();
  }

  @override
  void didUpdateWidget(covariant DynamicFormScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.leadId != widget.leadId) {
      setState(() {
        _leadId = widget.leadId;
        _prefilledLeadId = null;
        _answers.clear();
        _step = 0;
        _success = false;
        _error = null;
      });
    }
  }

  @override
  void dispose() {
    _freshName.dispose();
    _freshMobile.dispose();
    _freshCity.dispose();
    super.dispose();
  }

  List<List<FormFieldModel>> _steps(List<FormFieldModel> schema) {
    final steps = <List<FormFieldModel>>[];
    var cur = <FormFieldModel>[];
    for (final f in schema) {
      if (f.isStepBreak) {
        if (cur.isNotEmpty) steps.add(cur);
        cur = [];
      } else {
        cur.add(f);
      }
    }
    if (cur.isNotEmpty) steps.add(cur);
    if (steps.isEmpty) steps.add([]);
    return steps;
  }

  void _setFieldValue(FormFieldModel field, dynamic value) {
    _answers[field.fieldId] = value;
    if (!field.isChoice) return;
    final selected = value is List
        ? value.map((e) => '$e').toSet()
        : {if (value != null && '$value'.isNotEmpty) '$value'};
    for (final rule in field.optionRules) {
      final kind = '${rule['capture'] ?? ''}';
      if (kind != 'date' && kind != 'datetime') continue;
      final option = '${rule['option']}';
      if (selected.contains(option)) continue;
      _answers.remove(optionCaptureKey(field.fieldId, option));
    }
  }

  String? _validateStep(List<FormFieldModel> fields, {required bool isIdentityStep, required bool freshDirect}) {
    if (isIdentityStep && _leadId == null && freshDirect) {
      final name = _freshName.text.trim();
      final mobDigits = _freshMobile.text.replaceAll(RegExp(r'\D'), '');
      if (name.isEmpty) return 'Merchant name is required';
      if (mobDigits.length < 10) return 'Enter a valid 10-digit mobile number';
    }
    for (final f in fields) {
      final raw = _answers[f.fieldId];
      final empty = raw == null ||
          (raw is String && raw.trim().isEmpty) ||
          (raw is List && raw.isEmpty) ||
          (f.type == 'checkbox' && raw != true && f.required);
      if (f.required && empty) {
        return '${f.label} is required';
      }
      if (!empty && (f.type == 'number' || f.type == 'currency')) {
        final num? parsed = raw is num ? raw : num.tryParse('$raw'.trim());
        if (parsed == null) return '${f.label} must be a valid number';
        if (f.min != null && parsed < f.min!) return '${f.label} must be at least ${f.min}';
        if (f.max != null && parsed > f.max!) return '${f.label} must be at most ${f.max}';
      }
      if (!empty && f.type == 'email' && !RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch('$raw'.trim())) {
        return '${f.label} must be a valid email address';
      }
      if (!empty && f.type == 'phone' && '$raw'.replaceAll(RegExp(r'\D'), '').length < 10) {
        return '${f.label} must have at least 10 digits';
      }
    }
    return _missingCapture(fields);
  }

  String? _missingCapture(List<FormFieldModel> fields) {
    for (final field in fields) {
      if (!field.isChoice) continue;
      final value = _answers[field.fieldId];
      final selected = value is List
          ? value.map((e) => '$e').toSet()
          : {if (value != null && '$value'.isNotEmpty) '$value'};
      for (final rule in field.optionRules) {
        final kind = '${rule['capture'] ?? ''}';
        if (kind != 'date' && kind != 'datetime') continue;
        final option = '${rule['option']}';
        if (!selected.contains(option)) continue;
        if (rule['capture_required'] == false) continue;
        final raw = _answers[optionCaptureKey(field.fieldId, option)];
        if (raw == null || '$raw'.trim().isEmpty) {
          final label = '${rule['capture_label'] ?? ''}'.trim();
          return '${label.isEmpty ? 'Date for $option' : label} is required';
        }
      }
    }
    return null;
  }

  Set<String> _visibleIds(List<FormFieldModel> schema) {
    final revealed = <String>{};
    for (final f in schema) {
      if (!f.isChoice) continue;
      final val = _answers[f.fieldId];
      final selected = val is List ? val.cast<String>() : [if (val != null) '$val'];
      for (final rule in f.optionRules) {
        final opt = '${rule['option']}';
        if (selected.contains(opt)) {
          final ids = rule['show_field_ids'];
          if (ids is List) {
            for (final id in ids) {
              revealed.add('$id');
            }
          }
        }
      }
    }
    final conditional = <String>{};
    for (final f in schema) {
      for (final rule in f.optionRules) {
        final ids = rule['show_field_ids'];
        if (ids is List) {
          for (final id in ids) {
            conditional.add('$id');
          }
        }
      }
    }
    return {
      for (final f in schema)
        if (!conditional.contains(f.fieldId) || revealed.contains(f.fieldId)) f.fieldId,
    };
  }

  bool _shouldEndEarly(List<FormFieldModel> stepFields) {
    for (final f in stepFields) {
      if (!f.isChoice) continue;
      final val = _answers[f.fieldId];
      final selected = val is List ? val.cast<String>() : [if (val != null) '$val'];
      for (final rule in f.optionRules) {
        if (rule['end_form'] == true && selected.contains('${rule['option']}')) {
          return true;
        }
      }
    }
    return false;
  }

  Future<void> _uploadFile(FormFieldModel field) async {
    ImageSource? source;
    if (field.liveCameraOnly) {
      // Strictly camera-only when configured in Form Builder
      source = ImageSource.camera;
    } else {
      source = await showModalBottomSheet<ImageSource>(
        context: context,
        builder: (ctx) => SafeArea(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ListTile(
                leading: const Icon(Icons.photo_camera_rounded),
                title: const Text('Live Camera Photo (with GPS stamp)'),
                onTap: () => Navigator.pop(ctx, ImageSource.camera),
              ),
              ListTile(
                leading: const Icon(Icons.photo_library_rounded),
                title: const Text('Gallery'),
                onTap: () => Navigator.pop(ctx, ImageSource.gallery),
              ),
            ],
          ),
        ),
      );
    }
    if (source == null) return;
    final picker = ImagePicker();
    final file = await picker.pickImage(
      source: source,
      imageQuality: 85,
      maxWidth: 1600,
      maxHeight: 1600,
    );
    if (file == null) return;

    setState(() {
      _error = null;
      _uploading = true;
    });
    try {
      final isCamera = source == ImageSource.camera || field.liveCameraOnly;
      GeoPointResult? gps;
      if (isCamera) {
        gps = await LocationService.capture(forceFresh: true);
        if (gps != null) {
          _lastPhotoLocation = gps;
        }
      }
      final api = ref.read(apiClientProvider);
      final mapData = <String, dynamic>{
        'field_id': field.fieldId,
        'file': await MultipartFile.fromFile(file.path, filename: file.name),
        if (isCamera) 'capture_mode': 'camera',
        if (gps != null) 'latitude': gps.latitude,
        if (gps != null) 'longitude': gps.longitude,
        if (gps?.accuracy != null) 'location_accuracy': gps!.accuracy,
        if (gps?.capturedAt != null) 'captured_at': gps!.capturedAt,
      };
      if (_leadId != null) {
        final form = FormData.fromMap(mapData);
        final res = await api.raw.post('/api/leads/$_leadId/upload-form-file/', data: form);
        final body = res.data as Map;
        final url = body['url'] as String?;
        final serverLoc = GeoPointResult.fromJson(body['location']) ?? gps;
        if (serverLoc != null) {
          LocationService.remember(serverLoc);
          _lastPhotoLocation = serverLoc;
          _photoLocations[field.fieldId] = serverLoc;
        }
        if (url != null) setState(() => _answers[field.fieldId] = url);
      } else {
        // Upload cleanly BEFORE creating the lead so abandoned forms leave zero orphan leads
        final projectId = ref.read(activeProjectProvider);
        if (projectId == null) throw Exception('Select an active project first');
        mapData['project'] = projectId;
        final form = FormData.fromMap(mapData);
        final res = await api.raw.post('/api/leads/upload-temp-file/', data: form);
        final body = res.data as Map;
        final url = body['url'] as String?;
        final serverLoc = GeoPointResult.fromJson(body['location']) ?? gps;
        if (serverLoc != null) {
          LocationService.remember(serverLoc);
          _lastPhotoLocation = serverLoc;
          _photoLocations[field.fieldId] = serverLoc;
        }
        if (url != null) setState(() => _answers[field.fieldId] = url);
      }
    } catch (e) {
      setState(() => _error = ref.read(apiClientProvider).errorMessage(e));
    } finally {
      if (mounted) setState(() => _uploading = false);
    }
  }

  Future<bool?> _confirmDuplicate(int count) {
    return showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Possible duplicate'),
        content: Text('Mobile already has $count lead(s) in this project. Create another anyway?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Continue')),
        ],
      ),
    );
  }

  Future<void> _submit(CustomFormModel form) async {
    setState(() {
      _submitting = true;
      _error = null;
    });
    try {
      final api = ref.read(apiClientProvider);
      // Pin form fill location on India Map by default for all submissions
      final loc = await LocationService.capture() ?? _lastPhotoLocation;
      if (_leadId != null) {
        // Update existing lead form submission in 1 call
        await api.post('/api/leads/$_leadId/form_submission/', data: {
          'answers': _answers,
          'remarks': '',
          if (loc != null) 'location': loc.toJson(),
        });
      } else {
        // Fresh Direct: create Lead + FormSubmission + FormSubmissionHistory + VerificationWork in 1 atomic API call!
        if (!_freshDirectOn()) {
          throw Exception('Fresh Direct is off for this project. Open an existing lead to fill the form.');
        }
        final projectId = ref.read(activeProjectProvider) ?? form.project;
        final payload = <String, dynamic>{
          'project': projectId,
          'merchant_name': _freshName.text.trim(),
          'merchant_mobile': _freshMobile.text.trim(),
          if (_freshCity.text.trim().isNotEmpty) 'city': _freshCity.text.trim(),
          if (_productId != null) 'product': _productId,
          'notes': 'Fresh direct onboarding (mobile)',
          'fresh_direct': true,
          'answers': _answers,
          if (loc != null) 'location': loc.toJson(),
        };
        try {
          await api.post('/api/leads/', data: payload);
        } on DioException catch (e) {
          if (e.response?.statusCode == 409 && e.response?.data is Map) {
            final leadsList = (e.response?.data as Map)['leads'] as List?;
            final count = leadsList?.length ?? 1;
            if (!mounted) return;
            final proceed = await _confirmDuplicate(count);
            if (proceed != true) {
              setState(() => _error = 'Duplicate cancelled');
              return;
            }
            payload['force'] = true;
            await api.post('/api/leads/', data: payload);
          } else {
            rethrow;
          }
        }
      }

      setState(() => _success = true);
      if (_leadId != null) {
        ref.invalidate(leadWorkspaceProvider(_leadId!));
        ref.invalidate(leadDetailProvider(_leadId!));
      }
      ref.invalidate(leadsProvider);
      ref.invalidate(dashboardProvider);
      ref.invalidate(mobileWorkspaceProvider);
    } catch (e) {
      setState(() => _error = apiError(e));
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  bool _freshDirectOn() {
    final projectId = ref.read(activeProjectProvider);
    final projects = ref.read(projectsProvider).valueOrNull ??
        ref.read(mobileWorkspaceProvider).valueOrNull?.projects ??
        const <ProjectItem>[];
    return projects.any((p) => p.id == projectId && p.freshDirectEnabled);
  }

  String apiError(Object e) => ref.read(apiClientProvider).errorMessage(e);

  @override
  Widget build(BuildContext context) {
    ref.watch(projectsProvider);
    final asyncForm = ref.watch(formSyncProvider);

    // Automatically prefill existing answers when opened for a lead
    LeadWorkspace? existingWs;
    if (_leadId != null) {
      final wsAsync = ref.watch(leadWorkspaceProvider(_leadId!));
      existingWs = wsAsync.valueOrNull;
      if (existingWs != null && _prefilledLeadId != _leadId) {
        final prefill = existingWs.lead.customData;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted) return;
          setState(() {
            _prefilledLeadId = _leadId;
            if (prefill.isNotEmpty) {
              _answers.addAll(prefill);
            }
          });
        });
      }
    }

    if (_success) {
      return Scaffold(
        body: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const LottieBox(url: LottieBox.success, height: 160, repeat: false),
              const Text('Submitted', style: TextStyle(fontSize: 28, fontWeight: FontWeight.w800, color: AppColors.ocean)),
              const SizedBox(height: 8),
              const Text('Saved cleanly · submission logged & verification notified'),
              const SizedBox(height: 20),
              FilledButton(
                onPressed: () => setState(() {
                  _success = false;
                  _answers.clear();
                  _prefilledLeadId = null;
                  _leadId = widget.leadId;
                  _step = 0;
                  _freshName.clear();
                  _freshMobile.clear();
                  _freshCity.clear();
                  _productId = null;
                }),
                child: const Text('Submit another'),
              ),
            ],
          ),
        ),
      );
    }

    final products = ref.watch(productsProvider);

    return Scaffold(
      appBar: AppBar(
        title: const Text('Step-by-Step Form', style: TextStyle(fontWeight: FontWeight.w800, color: AppColors.ocean)),
        actions: [
          IconButton(
            tooltip: 'Refresh form schema',
            onPressed: () => ref.read(formSyncProvider.notifier).refresh(force: true),
            icon: const Icon(Icons.sync_rounded),
          ),
        ],
      ),
      body: asyncForm.when(
        loading: () => const Center(child: CircularProgressIndicator()),
        error: (e, _) => Center(child: Text('$e')),
        data: (form) {
          if (form == null || !form.isActive) {
            return const Center(child: Text('No active form for this project'));
          }
          final schema = form.fillSchema;
          final steps = _steps(schema);
          final visible = _visibleIds(schema);
          final clampedStep = _step.clamp(0, steps.length - 1);
          final stepFields = steps[clampedStep].where((f) => visible.contains(f.fieldId)).toList();
          final endEarly = _shouldEndEarly(stepFields);
          final isLast = endEarly || clampedStep >= steps.length - 1;
          final freshDirect = _freshDirectOn();
          final canProceed = _leadId != null || freshDirect;

          return ListView(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
            children: [
              Text(
                form.title,
                style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w800, color: AppColors.ocean),
              ),
              Text(
                'Step ${clampedStep + 1} of ${steps.length}${form.updatedAt.length >= 16 ? ' · Synced ${form.updatedAt.substring(0, 16)}' : ''}',
                style: TextStyle(fontSize: 12, color: AppColors.ink.withValues(alpha: 0.5)),
              ),
              const SizedBox(height: 8),
              ClipRRect(
                borderRadius: BorderRadius.circular(6),
                child: LinearProgressIndicator(
                  value: (clampedStep + 1) / steps.length,
                  minHeight: 6,
                  backgroundColor: AppColors.mist,
                  color: AppColors.ocean,
                ),
              ),
              if (_leadId == null && freshDirect && clampedStep == 0) ...[
                const SizedBox(height: 14),
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Text('Step 1 · Merchant Details', style: TextStyle(fontWeight: FontWeight.w800)),
                        const SizedBox(height: 8),
                        TextField(controller: _freshName, decoration: const InputDecoration(labelText: 'Merchant name *')),
                        const SizedBox(height: 8),
                        TextField(
                          controller: _freshMobile,
                          keyboardType: TextInputType.phone,
                          decoration: const InputDecoration(labelText: 'Mobile *'),
                        ),
                        const SizedBox(height: 8),
                        TextField(controller: _freshCity, decoration: const InputDecoration(labelText: 'City')),
                        const SizedBox(height: 8),
                        products.when(
                          data: (list) => DropdownButtonFormField<int>(
                            key: ValueKey('fresh-product-$_productId'),
                            initialValue: _productId != null && list.any((p) => p.id == _productId) ? _productId : null,
                            items: list.map((p) => DropdownMenuItem(value: p.id, child: Text(p.name))).toList(),
                            onChanged: (v) => setState(() => _productId = v),
                            decoration: const InputDecoration(labelText: 'Product'),
                          ),
                          loading: () => const LinearProgressIndicator(),
                          error: (e, st) => const SizedBox.shrink(),
                        ),
                      ],
                    ),
                  ),
                ),
              ] else if (_leadId != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Chip(
                    avatar: const Icon(Icons.badge_outlined, size: 16),
                    label: Text(
                      existingWs != null ? 'Lead #$_leadId · ${existingWs.lead.merchantName}' : 'Lead #$_leadId',
                    ),
                    backgroundColor: AppColors.mist,
                  ),
                )
              else if (!freshDirect)
                const Padding(
                  padding: EdgeInsets.only(top: 12),
                  child: Text(
                    'Fresh Direct is off for this project. Open a lead from Leads tab, then fill this form.',
                    style: TextStyle(fontWeight: FontWeight.w600),
                  ),
                ),
              if (steps.length > 1) ...[
                const SizedBox(height: 12),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: List.generate(
                    steps.length,
                    (i) => ChoiceChip(
                      label: Text('Step ${i + 1}'),
                      selected: clampedStep == i,
                      onSelected: (v) {
                        if (v && i <= clampedStep) {
                          setState(() {
                            _error = null;
                            _step = i;
                          });
                        }
                      },
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 12),
              ...stepFields.map((f) => _FieldTile(
                    key: ValueKey('field-${_leadId ?? 'new'}-${_prefilledLeadId ?? 0}-${f.fieldId}'),
                    field: f,
                    value: _answers[f.fieldId],
                    answers: _answers,
                    uploading: _uploading,
                    photoLocation: _photoLocations[f.fieldId],
                    onChanged: (v) => setState(() => _setFieldValue(f, v)),
                    onCapture: (key, captured) => setState(() => _answers[key] = captured),
                    onUpload: () => _uploadFile(f),
                  )),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: AppColors.coral.withValues(alpha: 0.1),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(_error!, style: const TextStyle(color: AppColors.coral, fontWeight: FontWeight.w600)),
                ),
              ],
              const SizedBox(height: 16),
              Row(
                children: [
                  if (clampedStep > 0)
                    OutlinedButton(
                      onPressed: _submitting ? null : () => setState(() {
                        _error = null;
                        _step = clampedStep - 1;
                      }),
                      child: const Text('Back'),
                    ),
                  const Spacer(),
                  if (!isLast)
                    FilledButton(
                      onPressed: (!canProceed || _uploading)
                          ? null
                          : () {
                              final gap = _validateStep(
                                stepFields,
                                isIdentityStep: clampedStep == 0,
                                freshDirect: freshDirect,
                              );
                              if (gap != null) {
                                setState(() => _error = gap);
                                return;
                              }
                              setState(() {
                                _error = null;
                                _step = clampedStep + 1;
                              });
                            },
                      child: const Text('Next Step'),
                    )
                  else
                    FilledButton(
                      onPressed: (_submitting || !canProceed || _uploading)
                          ? null
                          : () {
                              final gap = _validateStep(
                                stepFields,
                                isIdentityStep: clampedStep == 0,
                                freshDirect: freshDirect,
                              );
                              if (gap != null) {
                                setState(() => _error = gap);
                                return;
                              }
                              _submit(form);
                            },
                      style: FilledButton.styleFrom(backgroundColor: AppColors.coral),
                      child: Text(_submitting ? 'Submitting…' : 'Submit & Complete'),
                    ),
                ],
              ),
            ],
          );
        },
      ),
    );
  }
}

const optionCaptureMark = '__date__';

String optionCaptureKey(String fieldId, String option) => '$fieldId$optionCaptureMark$option';

String _pad2(int n) => n.toString().padLeft(2, '0');

class _FieldTile extends StatelessWidget {
  const _FieldTile({
    super.key,
    required this.field,
    required this.value,
    required this.answers,
    required this.uploading,
    this.photoLocation,
    required this.onChanged,
    required this.onCapture,
    required this.onUpload,
  });

  final FormFieldModel field;
  final dynamic value;
  final Map<String, dynamic> answers;
  final bool uploading;
  final GeoPointResult? photoLocation;
  final ValueChanged<dynamic> onChanged;
  final void Function(String key, String value) onCapture;
  final VoidCallback onUpload;

  bool _isImagePath(String raw) {
    final clean = raw.split('?').first.toLowerCase();
    return clean.endsWith('.jpg') ||
        clean.endsWith('.jpeg') ||
        clean.endsWith('.png') ||
        clean.endsWith('.webp') ||
        clean.endsWith('.heic');
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${field.label}${field.required ? ' *' : ''}',
            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
          ),
          if (field.helpText != null && field.helpText!.isNotEmpty)
            Text(field.helpText!, style: TextStyle(fontSize: 11, color: AppColors.ink.withValues(alpha: 0.45))),
          const SizedBox(height: 6),
          if (field.isFile)
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (field.liveCameraOnly)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 6),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                      decoration: BoxDecoration(
                        color: AppColors.ocean.withValues(alpha: 0.1),
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: const Text(
                        'Live Camera Only · Auto GPS + Details Stamp',
                        style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: AppColors.ocean),
                      ),
                    ),
                  ),
                OutlinedButton.icon(
                  onPressed: uploading ? null : onUpload,
                  icon: Icon(field.liveCameraOnly ? Icons.photo_camera_rounded : Icons.upload_file_rounded),
                  label: Text(
                    uploading
                        ? 'Capturing GPS & uploading…'
                        : (value is String && '$value'.isNotEmpty
                            ? (field.liveCameraOnly ? 'Captured · retake photo' : 'Uploaded · change')
                            : (field.liveCameraOnly ? 'Take Live Photo' : 'Upload file')),
                  ),
                ),
                if (value is String && '$value'.isNotEmpty && _isImagePath('$value')) ...[
                  const SizedBox(height: 8),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(10),
                    child: Image.network(
                      resolveCrmFileUrl('$value'),
                      height: 150,
                      width: double.infinity,
                      fit: BoxFit.cover,
                      errorBuilder: (ctx, err, st) => const SizedBox.shrink(),
                    ),
                  ),
                ],
                if (photoLocation != null) ...[
                  const SizedBox(height: 4),
                  Text(
                    'GPS: ${photoLocation!.latitude.toStringAsFixed(5)}, ${photoLocation!.longitude.toStringAsFixed(5)}'
                    '${photoLocation!.address.isNotEmpty ? ' · ${photoLocation!.address}' : ''}',
                    style: TextStyle(fontSize: 11, color: AppColors.ink.withValues(alpha: 0.6)),
                  ),
                ],
              ],
            )
          else if (field.type == 'checkbox')
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(field.placeholder ?? 'Yes'),
              value: value == true,
              onChanged: onChanged,
            )
          else if (field.type == 'date' || field.type == 'time' || field.type == 'datetime')
            OutlinedButton.icon(
              onPressed: () => _pickFieldDateTime(context),
              icon: Icon(field.type == 'time' ? Icons.schedule_rounded : Icons.calendar_today_rounded),
              label: Text(
                value is String && '$value'.isNotEmpty ? '$value'.replaceFirst('T', ' ') : 'Select ${field.type}',
              ),
            )
          else if (field.type == 'textarea')
            TextFormField(
              initialValue: value?.toString() ?? '',
              maxLines: 3,
              decoration: InputDecoration(hintText: field.placeholder),
              onChanged: onChanged,
            )
          else if (field.type == 'dropdown' || field.type == 'radio')
            DropdownButtonFormField<String>(
              key: ValueKey('${field.fieldId}-$value'),
              initialValue: value is String && field.options.contains(value) ? value as String : null,
              items: field.options.map((o) => DropdownMenuItem(value: o, child: Text(o))).toList(),
              onChanged: onChanged,
              decoration: InputDecoration(hintText: field.placeholder ?? 'Select'),
            )
          else if (field.type == 'multiselect')
            Wrap(
              spacing: 6,
              children: field.options.map((o) {
                final selected = value is List && (value as List).contains(o);
                return FilterChip(
                  label: Text(o),
                  selected: selected,
                  onSelected: (v) {
                    final cur = List<String>.from(value is List ? value as List : []);
                    if (v) {
                      cur.add(o);
                    } else {
                      cur.remove(o);
                    }
                    onChanged(cur);
                  },
                );
              }).toList(),
            )
          else
            TextFormField(
              initialValue: value?.toString() ?? '',
              keyboardType: field.type == 'number' || field.type == 'currency' || field.type == 'phone'
                  ? TextInputType.number
                  : field.type == 'email'
                      ? TextInputType.emailAddress
                      : field.type == 'url'
                          ? TextInputType.url
                          : TextInputType.text,
              decoration: InputDecoration(
                hintText: field.placeholder,
                prefixText: field.type == 'currency' ? '₹ ' : null,
              ),
              onChanged: onChanged,
            ),
          ..._capturePickers(context),
        ],
      ),
    );
  }

  Future<void> _pickFieldDateTime(BuildContext context) async {
    final now = DateTime.now();
    if (field.type == 'time') {
      final time = await showTimePicker(context: context, initialTime: TimeOfDay.fromDateTime(now));
      if (time == null) return;
      onChanged('${_pad2(time.hour)}:${_pad2(time.minute)}');
      return;
    }
    final date = await showDatePicker(
      context: context,
      initialDate: now,
      firstDate: DateTime(now.year - 5),
      lastDate: DateTime(now.year + 5),
    );
    if (date == null || !context.mounted) return;
    if (field.type == 'datetime') {
      final time = await showTimePicker(context: context, initialTime: TimeOfDay.fromDateTime(now));
      if (time == null) return;
      onChanged('${date.year}-${_pad2(date.month)}-${_pad2(date.day)}T${_pad2(time.hour)}:${_pad2(time.minute)}');
      return;
    }
    onChanged('${date.year}-${_pad2(date.month)}-${_pad2(date.day)}');
  }

  List<Widget> _capturePickers(BuildContext context) {
    if (!field.isChoice) return const [];
    final selected = value is List
        ? value.map((e) => '$e').toSet()
        : {if (value != null && '$value'.isNotEmpty) '$value'};
    final tiles = <Widget>[];
    for (final rule in field.optionRules) {
      final kind = '${rule['capture'] ?? ''}';
      if (kind != 'date' && kind != 'datetime') continue;
      final option = '${rule['option']}';
      if (!selected.contains(option)) continue;
      final key = optionCaptureKey(field.fieldId, option);
      final label = '${rule['capture_label'] ?? ''}'.trim().isEmpty ? 'Choose date' : '${rule['capture_label']}'.trim();
      final required = rule['capture_required'] != false;
      final current = answers[key]?.toString() ?? '';
      tiles.add(
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: OutlinedButton.icon(
            onPressed: () => _pickCapture(context, key, kind),
            icon: const Icon(Icons.calendar_month_rounded),
            label: Text(
              current.isEmpty ? '$label${required ? ' *' : ''}' : current.replaceFirst('T', ' '),
              style: const TextStyle(fontWeight: FontWeight.w700),
            ),
          ),
        ),
      );
    }
    return tiles;
  }

  Future<void> _pickCapture(BuildContext context, String key, String kind) async {
    final now = DateTime.now();
    final date = await showDatePicker(
      context: context,
      initialDate: now,
      firstDate: DateTime(now.year - 2),
      lastDate: DateTime(now.year + 5),
    );
    if (date == null || !context.mounted) return;
    if (kind == 'datetime') {
      final time = await showTimePicker(context: context, initialTime: TimeOfDay.fromDateTime(now));
      if (time == null) return;
      onCapture(
        key,
        '${date.year}-${_pad2(date.month)}-${_pad2(date.day)}T${_pad2(time.hour)}:${_pad2(time.minute)}',
      );
      return;
    }
    onCapture(key, '${date.year}-${_pad2(date.month)}-${_pad2(date.day)}');
  }
}

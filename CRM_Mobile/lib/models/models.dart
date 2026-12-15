import '../core/config/app_config.dart';
import '../core/location/location_service.dart';

String resolveCrmFileUrl(String raw) {
  final s = raw.trim();
  if (s.isEmpty) return '';
  if (s.startsWith('http://') || s.startsWith('https://')) return s;
  final base = AppConfig.apiBase.endsWith('/')
      ? AppConfig.apiBase.substring(0, AppConfig.apiBase.length - 1)
      : AppConfig.apiBase;
  return s.startsWith('/') ? '$base$s' : '$base/$s';
}

class CrmUser {
  CrmUser({
    required this.id,
    required this.username,
    required this.role,
    this.firstName = '',
    this.lastName = '',
    this.allowedPages = const [],
    this.crmProMobileAccess = true,
    this.crmProMobileReason,
    this.organizationName,
    this.canEditLeads = true,
  });

  final int id;
  final String username;
  final String role;
  final String firstName;
  final String lastName;
  final List<String> allowedPages;
  final bool crmProMobileAccess;
  final String? crmProMobileReason;
  final String? organizationName;
  final bool canEditLeads;

  String get displayName {
    final n = '$firstName $lastName'.trim();
    return n.isEmpty ? username : n;
  }

  static const fieldRoles = {'BDM', 'TL', 'Manager', 'Ops', 'Admin', 'SuperAdmin'};

  bool get isFieldStaff => fieldRoles.contains(role);
  bool get isLeader => role == 'Manager' || role == 'TL' || role == 'Admin' || role == 'SuperAdmin';
  bool get canUseApp => isFieldStaff && crmProMobileAccess;

  bool canPage(String key) {
    if (role == 'Admin' || role == 'SuperAdmin') return true;
    if (allowedPages.isEmpty) return true;
    return allowedPages.contains(key);
  }

  factory CrmUser.fromJson(Map<String, dynamic> j) => CrmUser(
        id: j['id'] as int,
        username: j['username'] as String? ?? '',
        role: j['role'] as String? ?? 'BDM',
        firstName: j['first_name'] as String? ?? '',
        lastName: j['last_name'] as String? ?? '',
        allowedPages: (j['allowed_pages'] as List?)?.map((e) => '$e').toList() ?? const [],
        crmProMobileAccess: j['crm_pro_mobile_access'] as bool? ?? true,
        crmProMobileReason: j['crm_pro_mobile_reason'] as String?,
        organizationName: j['organization_name'] as String? ??
            (j['organization_detail'] is Map ? j['organization_detail']['name'] as String? : null),
        canEditLeads: j['can_edit_leads'] as bool? ?? true,
      );
}

class ProjectItem {
  ProjectItem({
    required this.id,
    required this.name,
    this.color = '#0B3D4A',
    this.isActive = true,
    this.crmProMobileEnabled = false,
    this.freshDirectEnabled = false,
  });

  final int id;
  final String name;
  final String color;
  final bool isActive;
  final bool crmProMobileEnabled;
  final bool freshDirectEnabled;

  factory ProjectItem.fromJson(Map<String, dynamic> j) => ProjectItem(
        id: j['id'] as int,
        name: j['name'] as String? ?? 'Project',
        color: j['color'] as String? ?? '#0B3D4A',
        isActive: j['is_active'] as bool? ?? true,
        crmProMobileEnabled: j['crm_pro_mobile_enabled'] as bool? ?? false,
        freshDirectEnabled: j['fresh_direct_enabled'] as bool? ?? false,
      );
}

class FormFieldModel {
  FormFieldModel({
    required this.fieldId,
    required this.label,
    required this.type,
    this.required = false,
    this.options = const [],
    this.optionRules = const [],
    this.placeholder,
    this.helpText,
    this.min,
    this.max,
    this.fileAccept,
    this.maxFileMb,
    this.liveCameraOnly = false,
    this.metricRole,
  });

  final String fieldId;
  final String label;
  final String type;
  final bool required;
  final List<String> options;
  final List<Map<String, dynamic>> optionRules;
  final String? placeholder;
  final String? helpText;
  final num? min;
  final num? max;
  final String? fileAccept;
  final num? maxFileMb;
  final bool liveCameraOnly;
  final String? metricRole;

  bool get isStepBreak => type == 'step_break';
  bool get isFile => type == 'file';
  bool get isChoice => type == 'dropdown' || type == 'radio' || type == 'multiselect';

  factory FormFieldModel.fromJson(Map<String, dynamic> j) => FormFieldModel(
        fieldId: j['field_id'] as String? ?? '',
        label: j['label'] as String? ?? 'Field',
        type: j['type'] as String? ?? 'text',
        required: j['required'] as bool? ?? false,
        options: (j['options'] as List?)?.map((e) => '$e').toList() ?? const [],
        optionRules: (j['option_rules'] as List?)
                ?.whereType<Map>()
                .map((e) => Map<String, dynamic>.from(e))
                .toList() ??
            const [],
        placeholder: j['placeholder'] as String?,
        helpText: j['help_text'] as String?,
        min: j['min'] as num?,
        max: j['max'] as num?,
        fileAccept: j['file_accept'] as String?,
        maxFileMb: j['max_file_mb'] as num?,
        liveCameraOnly: j['live_camera_only'] as bool? ?? false,
        metricRole: j['metric_role'] as String?,
      );
}

class CustomFormModel {
  CustomFormModel({
    required this.id,
    required this.project,
    required this.title,
    required this.schema,
    required this.updatedAt,
    this.isActive = true,
    this.enableCollection = false,
    this.projectName = '',
  });

  final int id;
  final int project;
  final String title;
  final List<FormFieldModel> schema;
  final String updatedAt;
  final bool isActive;
  final bool enableCollection;
  final String projectName;

  /// Fields ready for BDM fill (collection gated + no step_break for flat list helpers)
  List<FormFieldModel> get fillSchema {
    return schema.where((f) {
      if (f.metricRole == 'collection' && !enableCollection) return false;
      return true;
    }).toList();
  }

  factory CustomFormModel.fromJson(Map<String, dynamic> j) => CustomFormModel(
        id: j['id'] as int? ?? 0,
        project: j['project'] as int? ?? 0,
        title: j['title'] as String? ?? 'Form',
        schema: (j['schema'] as List?)
                ?.whereType<Map>()
                .map((e) => FormFieldModel.fromJson(Map<String, dynamic>.from(e)))
                .toList() ??
            const [],
        updatedAt: j['updated_at'] as String? ?? '',
        isActive: j['is_active'] as bool? ?? true,
        enableCollection: j['enable_collection'] as bool? ?? false,
        projectName: j['project_name'] as String? ?? '',
      );
}

class FormSubmissionHistoryItem {
  FormSubmissionHistoryItem({
    required this.id,
    required this.action,
    this.actionDisplay = '',
    this.submittedByName,
    this.submittedAt = '',
    this.answerCount = 0,
  });

  final int id;
  final String action;
  final String actionDisplay;
  final String? submittedByName;
  final String submittedAt;
  final int answerCount;

  factory FormSubmissionHistoryItem.fromJson(Map<String, dynamic> j) => FormSubmissionHistoryItem(
        id: j['id'] as int? ?? 0,
        action: j['action'] as String? ?? 'submitted',
        actionDisplay: j['action_display'] as String? ?? j['action'] as String? ?? 'Submitted',
        submittedByName: j['submitted_by_name'] as String?,
        submittedAt: j['submitted_at'] as String? ?? '',
        answerCount: (j['answer_count'] as num?)?.toInt() ?? 0,
      );
}

class LeadItem {
  LeadItem({
    required this.id,
    required this.merchantName,
    this.merchantMobile = '',
    this.merchantCity = '',
    this.merchantEmail = '',
    this.brandName = '',
    this.status = '',
    this.statusDisplay = '',
    this.product,
    this.productName,
    this.bdmName,
    this.followUpDate,
    this.notes = '',
    this.customData = const {},
    this.project,
    this.projectName,
    this.submittedByName,
    this.submittedAt,
    this.firstSubmittedByName,
    this.firstSubmittedAt,
    this.lastUpdatedByName,
    this.submissionCount = 0,
    this.submissionHistory = const [],
    this.submissionLocation,
  });

  final int id;
  final String merchantName;
  final String merchantMobile;
  final String merchantCity;
  final String merchantEmail;
  final String brandName;
  final String status;
  final String statusDisplay;
  final int? product;
  final String? productName;
  final String? bdmName;
  final String? followUpDate;
  final String notes;
  final Map<String, dynamic> customData;
  final int? project;
  final String? projectName;
  final String? submittedByName;
  final String? submittedAt;
  final String? firstSubmittedByName;
  final String? firstSubmittedAt;
  final String? lastUpdatedByName;
  final int submissionCount;
  final List<FormSubmissionHistoryItem> submissionHistory;
  final GeoPointResult? submissionLocation;

  static const statusOptions = <MapEntry<String, String>>[
    MapEntry('interested', 'Interested'),
    MapEntry('follow_up', 'Follow Up'),
    MapEntry('callback', 'Callback'),
    MapEntry('order_confirmed', 'Order Confirmed'),
    MapEntry('not_interested', 'Not Interested'),
  ];

  factory LeadItem.fromJson(Map<String, dynamic> j) => LeadItem(
        id: j['id'] as int,
        merchantName: j['merchant_name'] as String? ?? 'Merchant',
        merchantMobile: j['merchant_mobile'] as String? ?? '',
        merchantCity: j['merchant_city'] as String? ?? '',
        merchantEmail: j['merchant_email'] as String? ?? '',
        brandName: j['brand_name'] as String? ?? '',
        status: j['status'] as String? ?? '',
        statusDisplay: j['status_display'] as String? ?? j['status'] as String? ?? '',
        product: j['product'] as int?,
        productName: j['product_name'] as String?,
        bdmName: j['bdm_name'] as String?,
        followUpDate: j['follow_up_date'] as String?,
        notes: j['notes'] as String? ?? '',
        customData: Map<String, dynamic>.from(j['custom_data'] as Map? ?? {}),
        project: j['project'] as int?,
        projectName: j['project_name'] as String?,
        submittedByName: j['submitted_by_name'] as String?,
        submittedAt: j['submitted_at'] as String?,
        firstSubmittedByName: j['first_submitted_by_name'] as String?,
        firstSubmittedAt: j['first_submitted_at'] as String?,
        lastUpdatedByName: j['last_updated_by_name'] as String?,
        submissionCount: (j['submission_count'] as num?)?.toInt() ?? 0,
        submissionHistory: (j['submission_history'] as List?)
                ?.whereType<Map>()
                .map((e) => FormSubmissionHistoryItem.fromJson(Map<String, dynamic>.from(e)))
                .toList() ??
            const [],
        submissionLocation: GeoPointResult.fromJson(j['submission_location']),
      );
}

class ProductItem {
  ProductItem({required this.id, required this.name, this.project});

  final int id;
  final String name;
  final int? project;

  factory ProductItem.fromJson(Map<String, dynamic> j) => ProductItem(
        id: j['id'] as int,
        name: j['name'] as String? ?? 'Product',
        project: j['project'] as int?,
      );
}

class VisitItem {
  VisitItem({
    required this.id,
    required this.lead,
    required this.leadName,
    this.merchantCity = '',
    this.scheduledDate = '',
    this.status = 'scheduled',
    this.visitType = '',
    this.remarks = '',
    this.projectName = '',
  });

  final int id;
  final int lead;
  final String leadName;
  final String merchantCity;
  final String scheduledDate;
  final String status;
  final String visitType;
  final String remarks;
  final String projectName;

  bool get isScheduled => status == 'scheduled';

  factory VisitItem.fromJson(Map<String, dynamic> j) => VisitItem(
        id: j['id'] as int,
        lead: j['lead'] as int? ?? 0,
        leadName: j['lead_name'] as String? ?? 'Lead',
        merchantCity: j['merchant_city'] as String? ?? '',
        scheduledDate: j['scheduled_date'] as String? ?? '',
        status: j['status'] as String? ?? 'scheduled',
        visitType: j['visit_type'] as String? ?? '',
        remarks: j['remarks'] as String? ?? '',
        projectName: j['project_name'] as String? ?? '',
      );
}

class NotificationItem {
  NotificationItem({
    required this.id,
    required this.message,
    this.isRead = false,
    this.link,
    this.createdAt = '',
  });

  final int id;
  final String message;
  final bool isRead;
  final String? link;
  final String createdAt;

  factory NotificationItem.fromJson(Map<String, dynamic> j) => NotificationItem(
        id: j['id'] as int,
        message: j['message'] as String? ?? '',
        isRead: j['is_read'] as bool? ?? false,
        link: j['link'] as String?,
        createdAt: j['created_at'] as String? ?? '',
      );
}

class FollowUpsHub {
  FollowUpsHub({
    required this.overdue,
    required this.dueToday,
    required this.upcoming,
    required this.counts,
  });

  final List<LeadItem> overdue;
  final List<LeadItem> dueToday;
  final List<LeadItem> upcoming;
  final Map<String, int> counts;

  factory FollowUpsHub.fromJson(Map<String, dynamic> j) {
    List<LeadItem> parse(String key) => (j[key] as List?)
            ?.whereType<Map>()
            .map((e) => LeadItem.fromJson(Map<String, dynamic>.from(e)))
            .toList() ??
        [];
    final c = Map<String, dynamic>.from(j['counts'] as Map? ?? {});
    return FollowUpsHub(
      overdue: parse('overdue'),
      dueToday: parse('due_today'),
      upcoming: parse('upcoming'),
      counts: {
        'overdue': (c['overdue'] as num?)?.toInt() ?? 0,
        'due_today': (c['due_today'] as num?)?.toInt() ?? 0,
        'upcoming': (c['upcoming'] as num?)?.toInt() ?? 0,
      },
    );
  }
}

class ActivityEvent {
  ActivityEvent({
    required this.id,
    required this.title,
    this.detail = '',
    this.actor = '',
    this.at = '',
  });

  final String id;
  final String title;
  final String detail;
  final String actor;
  final String at;

  factory ActivityEvent.fromJson(Map<String, dynamic> j) => ActivityEvent(
        id: '${j['id']}',
        title: j['title'] as String? ?? 'Event',
        detail: j['detail'] as String? ?? '',
        actor: j['actor'] as String? ?? '',
        at: j['at'] as String? ?? '',
      );
}

class DashboardData {
  DashboardData({
    required this.totalLeads,
    required this.ordersConfirmed,
    required this.followUpsDueToday,
    required this.conversionRate,
    this.projectForm,
    this.upcomingVisits = const [],
  });

  final int totalLeads;
  final int ordersConfirmed;
  final int followUpsDueToday;
  final double conversionRate;
  final CustomFormModel? projectForm;
  final List<Map<String, dynamic>> upcomingVisits;

  factory DashboardData.fromJson(Map<String, dynamic> j) {
    CustomFormModel? form;
    if (j['project_form'] is Map) {
      form = CustomFormModel.fromJson(Map<String, dynamic>.from(j['project_form'] as Map));
    }
    return DashboardData(
      totalLeads: j['total_leads'] as int? ?? 0,
      ordersConfirmed: j['orders_confirmed'] as int? ?? 0,
      followUpsDueToday: j['follow_ups_due_today'] as int? ?? 0,
      conversionRate: (j['conversion_rate'] as num?)?.toDouble() ?? 0,
      projectForm: form,
      upcomingVisits: (j['upcoming_visits'] as List?)
              ?.whereType<Map>()
              .map((e) => Map<String, dynamic>.from(e))
              .toList() ??
          const [],
    );
  }
}

class LeadWorkspace {
  LeadWorkspace({
    required this.lead,
    this.customForm,
    this.submissionHistory = const [],
    this.activity = const [],
    this.products = const [],
    this.verificationStatus,
    this.verificationStatusDisplay,
    this.assignedToName,
  });

  final LeadItem lead;
  final CustomFormModel? customForm;
  final List<FormSubmissionHistoryItem> submissionHistory;
  final List<ActivityEvent> activity;
  final List<ProductItem> products;
  final String? verificationStatus;
  final String? verificationStatusDisplay;
  final String? assignedToName;

  factory LeadWorkspace.fromJson(Map<String, dynamic> j) {
    final vw = j['verification_work'] is Map ? Map<String, dynamic>.from(j['verification_work'] as Map) : null;
    return LeadWorkspace(
      lead: LeadItem.fromJson(Map<String, dynamic>.from(j['lead'] as Map)),
      customForm: j['custom_form'] is Map
          ? CustomFormModel.fromJson(Map<String, dynamic>.from(j['custom_form'] as Map))
          : null,
      submissionHistory: (j['submission_history'] as List?)
              ?.whereType<Map>()
              .map((e) => FormSubmissionHistoryItem.fromJson(Map<String, dynamic>.from(e)))
              .toList() ??
          const [],
      activity: (j['activity'] as List?)
              ?.whereType<Map>()
              .map((e) => ActivityEvent.fromJson(Map<String, dynamic>.from(e)))
              .toList() ??
          const [],
      products: (j['products'] as List?)
              ?.whereType<Map>()
              .map((e) => ProductItem.fromJson(Map<String, dynamic>.from(e)))
              .toList() ??
          const [],
      verificationStatus: vw?['status'] as String?,
      verificationStatusDisplay: vw?['status_display'] as String?,
      assignedToName: vw?['assigned_to_name'] as String?,
    );
  }
}

class TeamOption {
  TeamOption({
    required this.id,
    required this.name,
    this.project,
    this.members = const [],
  });

  final int id;
  final String name;
  final int? project;
  final List<int> members;

  factory TeamOption.fromJson(Map<String, dynamic> j) => TeamOption(
        id: j['id'] as int,
        name: j['name'] as String? ?? 'Team',
        project: j['project'] as int?,
        members: (j['members'] as List?)?.map((e) => (e as num).toInt()).toList() ?? const [],
      );
}

class BdmOption {
  BdmOption({
    required this.id,
    required this.name,
    this.username = '',
    this.role = '',
  });

  final int id;
  final String name;
  final String username;
  final String role;

  factory BdmOption.fromJson(Map<String, dynamic> j) => BdmOption(
        id: j['id'] as int,
        name: j['name'] as String? ?? j['username'] as String? ?? 'User',
        username: j['username'] as String? ?? '',
        role: j['role'] as String? ?? '',
      );
}

class CrmFilterState {
  const CrmFilterState({
    this.q = '',
    this.status = '',
    this.teamId,
    this.bdmId,
    this.range = '',
    this.dateFrom = '',
    this.dateTo = '',
    this.dateField = 'submitted',
    this.overdueOnly = false,
  });

  final String q;
  final String status;
  final int? teamId;
  final int? bdmId;
  final String range;
  final String dateFrom;
  final String dateTo;
  final String dateField;
  final bool overdueOnly;

  bool get hasAny =>
      q.isNotEmpty ||
      status.isNotEmpty ||
      teamId != null ||
      bdmId != null ||
      range.isNotEmpty ||
      dateFrom.isNotEmpty ||
      dateTo.isNotEmpty ||
      overdueOnly;

  CrmFilterState copyWith({
    String? q,
    String? status,
    int? teamId,
    bool clearTeam = false,
    int? bdmId,
    bool clearBdm = false,
    String? range,
    String? dateFrom,
    String? dateTo,
    String? dateField,
    bool? overdueOnly,
  }) {
    return CrmFilterState(
      q: q ?? this.q,
      status: status ?? this.status,
      teamId: clearTeam ? null : (teamId ?? this.teamId),
      bdmId: clearBdm ? null : (bdmId ?? this.bdmId),
      range: range ?? this.range,
      dateFrom: dateFrom ?? this.dateFrom,
      dateTo: dateTo ?? this.dateTo,
      dateField: dateField ?? this.dateField,
      overdueOnly: overdueOnly ?? this.overdueOnly,
    );
  }

  Map<String, dynamic> toQuery({int? projectId}) {
    final map = <String, dynamic>{};
    if (projectId != null) map['project'] = projectId;
    if (q.trim().isNotEmpty) map['q'] = q.trim();
    if (status.isNotEmpty) map['status'] = status;
    if (teamId != null) map['team'] = teamId;
    if (bdmId != null) map['bdm'] = bdmId;
    if (overdueOnly) map['overdue'] = '1';
    if (range.isNotEmpty) map['range'] = range;
    if (dateFrom.isNotEmpty) map['from'] = dateFrom;
    if (dateTo.isNotEmpty) map['to'] = dateTo;
    if (range.isNotEmpty || dateFrom.isNotEmpty || dateTo.isNotEmpty) {
      map['date_field'] = dateField;
    }
    return map;
  }
}

class MobileWorkspaceData {
  MobileWorkspaceData({
    required this.projects,
    this.activeProjectId,
    required this.dashboard,
    this.customForm,
    this.products = const [],
    this.teams = const [],
    this.bdms = const [],
    this.leads = const [],
    this.unreadNotifications = 0,
  });

  final List<ProjectItem> projects;
  final int? activeProjectId;
  final DashboardData dashboard;
  final CustomFormModel? customForm;
  final List<ProductItem> products;
  final List<TeamOption> teams;
  final List<BdmOption> bdms;
  final List<LeadItem> leads;
  final int unreadNotifications;

  factory MobileWorkspaceData.fromJson(Map<String, dynamic> j) => MobileWorkspaceData(
        projects: (j['projects'] as List?)
                ?.whereType<Map>()
                .map((e) => ProjectItem.fromJson(Map<String, dynamic>.from(e)))
                .toList() ??
            const [],
        activeProjectId: j['active_project_id'] as int?,
        dashboard: DashboardData.fromJson(Map<String, dynamic>.from(j['dashboard'] as Map? ?? {})),
        customForm: j['custom_form'] is Map
            ? CustomFormModel.fromJson(Map<String, dynamic>.from(j['custom_form'] as Map))
            : null,
        products: (j['products'] as List?)
                ?.whereType<Map>()
                .map((e) => ProductItem.fromJson(Map<String, dynamic>.from(e)))
                .toList() ??
            const [],
        teams: (j['teams'] as List?)
                ?.whereType<Map>()
                .map((e) => TeamOption.fromJson(Map<String, dynamic>.from(e)))
                .toList() ??
            const [],
        bdms: (j['bdms'] as List?)
                ?.whereType<Map>()
                .map((e) => BdmOption.fromJson(Map<String, dynamic>.from(e)))
                .toList() ??
            const [],
        leads: (j['leads'] as List?)
                ?.whereType<Map>()
                .map((e) => LeadItem.fromJson(Map<String, dynamic>.from(e)))
                .toList() ??
            const [],
        unreadNotifications: (j['unread_notifications'] as num?)?.toInt() ?? 0,
      );
}

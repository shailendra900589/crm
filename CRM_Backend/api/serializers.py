from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework import serializers

from .form_sync import lead_product_name, resolved_answers
from .models import (
    AuditLog,
    BulkUploadJob,
    CustomForm,
    FormSubmission,
    FormSubmissionHistory,
    Lead,
    LeadDocument,
    LeadVisit,
    Merchant,
    Notification,
    Organization,
    OrganizationDocument,
    Product,
    Project,
    SalesTarget,
    SubscriptionPackage,
    Team,
    VerificationWork,
)
from .permissions import get_descendant_ids

User = get_user_model()


class ProjectSerializer(serializers.ModelSerializer):
    lead_count = serializers.IntegerField(read_only=True, required=False)
    product_count = serializers.SerializerMethodField()
    organization_name = serializers.CharField(source="organization.name", read_only=True, allow_null=True)

    class Meta:
        model = Project
        fields = [
            "id",
            "organization",
            "organization_name",
            "name",
            "slug",
            "description",
            "color",
            "is_active",
            "crm_pro_mobile_enabled",
            "fresh_direct_enabled",
            "lead_count",
            "product_count",
            "created_at",
        ]
        read_only_fields = ["slug", "created_at"]

    def get_product_count(self, obj):
        return getattr(obj, "product_count", None) or obj.products.filter(is_active=True).count()


class ProductSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source="project.name", read_only=True)
    lead_count = serializers.IntegerField(read_only=True, required=False)

    class Meta:
        model = Product
        fields = ["id", "project", "project_name", "name", "slug", "description", "is_active", "lead_count", "created_at"]
        read_only_fields = ["slug", "created_at"]


class UserSerializer(serializers.ModelSerializer):
    reports_to_name = serializers.SerializerMethodField()
    assigned_project_ids = serializers.PrimaryKeyRelatedField(
        source="assigned_projects", many=True, read_only=True
    )
    organization_name = serializers.CharField(source="organization.name", read_only=True, allow_null=True)
    organization_role_id = serializers.PrimaryKeyRelatedField(
        source="organization_role", read_only=True, allow_null=True
    )
    organization_role_name = serializers.CharField(
        source="organization_role.name", read_only=True, allow_null=True
    )

    class Meta:
        model = User
        fields = [
            "id", "username", "first_name", "last_name", "email", "role",
            "mobile_number", "reports_to", "reports_to_name", "is_active_user",
            "assigned_project_ids", "crm_pro_mobile_enabled",
            "organization", "organization_name", "hrms_user_id", "can_edit_leads",
            "organization_role_id", "organization_role_name",
        ]

    def get_reports_to_name(self, obj):
        if not obj.reports_to_id:
            return None
        return obj.reports_to.get_full_name() or obj.reports_to.username


def _enforce_team_scope(actor, attrs, instance=None):
    """Field users managing their own team: limit roles and reporting line to their own chain."""
    from .models import OrganizationRole
    from .permissions import is_company_admin, team_assignable_roles

    if is_company_admin(actor):
        return attrs
    allowed = team_assignable_roles(actor)
    if not allowed:
        raise serializers.ValidationError({"detail": "You do not have permission to manage team members."})

    role = attrs.get("role", instance.role if instance else User.Role.BDM)
    org_role_id = attrs.get("organization_role")
    if org_role_id:
        org_role = OrganizationRole.objects.filter(
            id=org_role_id, organization_id=actor.organization_id, is_active=True
        ).first()
        if org_role:
            role = org_role.base_role
    if role not in allowed:
        raise serializers.ValidationError({"role": f"You can only assign these roles: {', '.join(allowed)}."})

    chain = {actor.id} | get_descendant_ids(actor)
    if instance is None:
        attrs["reports_to"] = attrs.get("reports_to") or actor
    elif "reports_to" in attrs and attrs["reports_to"] is None:
        raise serializers.ValidationError({"reports_to": "Team members must report to you or someone in your team."})
    reports_to = attrs.get("reports_to")
    if reports_to is not None and reports_to.id not in chain:
        raise serializers.ValidationError({"reports_to": "Team members must report to you or someone in your team."})

    # Platform links and mobile overrides stay with the company Admin.
    for field in ("hrms_user_id", "crm_pro_mobile_enabled", "organization"):
        attrs.pop(field, None)
    return attrs


def _check_reporting_cycle(instance, reports_to):
    if reports_to is None:
        return
    if reports_to.id == instance.id or reports_to.id in get_descendant_ids(instance):
        raise serializers.ValidationError(
            {"reports_to": "A user cannot report to themselves or to someone in their own team."}
        )


class UserCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=6)
    assigned_projects = serializers.PrimaryKeyRelatedField(
        queryset=Project.objects.all(), many=True, required=False
    )
    organization_role = serializers.IntegerField(required=False, allow_null=True)

    class Meta:
        model = User
        fields = [
            "username", "password", "first_name", "last_name", "email", "role",
            "mobile_number", "reports_to", "assigned_projects", "organization",
            "can_edit_leads", "hrms_user_id", "organization_role",
        ]

    def validate_role(self, value):
        actor = self.context["request"].user
        if value == User.Role.SUPERADMIN:
            raise serializers.ValidationError("Super Admin cannot be created from Users.")
        if actor.role != User.Role.ADMIN and value == User.Role.ADMIN:
            raise serializers.ValidationError("Cannot create Admin users.")
        return value

    def validate_username(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("Username is required.")
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("This username is already taken.")
        return value

    def validate_email(self, value):
        return (value or "").strip()

    def validate_mobile_number(self, value):
        value = (value or "").strip()
        if len(value) > 15:
            raise serializers.ValidationError("Mobile must be 15 characters or fewer.")
        return value

    def validate(self, attrs):
        from django.core.exceptions import ValidationError
        from django.core.validators import validate_email

        email = (attrs.get("email") or "").strip()
        username = (attrs.get("username") or "").strip()
        if not email and username:
            try:
                validate_email(username)
            except ValidationError:
                pass
            else:
                email = username
        attrs["email"] = email
        return _enforce_team_scope(self.context["request"].user, attrs)

    def create(self, validated_data):
        from .models import OrganizationRole
        from .permissions import user_can_access_project

        projects = validated_data.pop("assigned_projects", [])
        password = validated_data.pop("password")
        org_role_id = validated_data.pop("organization_role", None)
        actor = self.context["request"].user
        validated_data.pop("organization", None)
        if getattr(actor, "organization_id", None):
            validated_data["organization"] = actor.organization

        if org_role_id and actor.organization_id:
            org_role = OrganizationRole.objects.filter(
                id=org_role_id, organization_id=actor.organization_id, is_active=True
            ).first()
            if not org_role:
                raise serializers.ValidationError({"organization_role": "Invalid role for this company."})
            if validated_data.get("role") != User.Role.ADMIN:
                validated_data["role"] = org_role.base_role
            validated_data["organization_role"] = org_role
        elif validated_data.get("role") in (
            User.Role.MANAGER,
            User.Role.TL,
            User.Role.BDM,
            User.Role.OPS,
        ) and actor.organization_id:
            org_role = OrganizationRole.objects.filter(
                organization_id=actor.organization_id,
                base_role=validated_data["role"],
                is_system=True,
                is_active=True,
            ).first()
            if org_role:
                validated_data["organization_role"] = org_role

        from django.db import IntegrityError

        safe_projects = [p for p in projects if user_can_access_project(actor, p.id)]
        user = User(**validated_data)
        user.set_password(password)
        try:
            user.save()
        except IntegrityError as exc:
            raise serializers.ValidationError(
                {"username": "Could not create user. Username may already exist."}
            ) from exc
        if safe_projects:
            user.assigned_projects.set(safe_projects)
        return user


class UserUpdateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, min_length=6)
    assigned_projects = serializers.PrimaryKeyRelatedField(
        queryset=Project.objects.all(), many=True, required=False
    )
    organization_role = serializers.IntegerField(required=False, allow_null=True)

    class Meta:
        model = User
        fields = [
            "first_name", "last_name", "email", "role", "mobile_number",
            "reports_to", "is_active_user", "password", "assigned_projects",
            "crm_pro_mobile_enabled", "organization", "can_edit_leads", "hrms_user_id",
            "organization_role",
        ]

    def validate_role(self, value):
        if value == User.Role.SUPERADMIN:
            raise serializers.ValidationError("Cannot assign Super Admin role.")
        actor = self.context["request"].user
        if actor.role != User.Role.ADMIN and value == User.Role.ADMIN:
            raise serializers.ValidationError("Cannot assign Admin role.")
        instance = getattr(self, "instance", None)
        if (
            instance
            and instance.role == User.Role.ADMIN
            and value != User.Role.ADMIN
            and getattr(actor, "role", None) != User.Role.SUPERADMIN
        ):
            raise serializers.ValidationError("Only Super Admin can demote an Admin.")
        return value

    def validate_is_active_user(self, value):
        actor = self.context["request"].user
        instance = getattr(self, "instance", None)
        if (
            instance
            and instance.role == User.Role.ADMIN
            and value is False
            and getattr(actor, "role", None) != User.Role.SUPERADMIN
        ):
            raise serializers.ValidationError(
                "Only Super Admin can deactivate a company Admin account."
            )
        return value

    def validate(self, attrs):
        attrs = _enforce_team_scope(self.context["request"].user, attrs, instance=self.instance)
        if self.instance is not None and "reports_to" in attrs:
            _check_reporting_cycle(self.instance, attrs["reports_to"])
        return attrs

    def update(self, instance, validated_data):
        from .models import OrganizationRole
        from .permissions import user_can_access_project

        if instance.role == User.Role.SUPERADMIN:
            raise serializers.ValidationError("Super Admin accounts cannot be edited here.")
        password = validated_data.pop("password", None)
        projects = validated_data.pop("assigned_projects", None)
        org_role_id = validated_data.pop("organization_role", serializers.empty)
        validated_data.pop("organization", None)
        actor = self.context["request"].user
        if instance.role == User.Role.ADMIN and getattr(actor, "role", None) != User.Role.SUPERADMIN:
            validated_data.pop("is_active_user", None)
            validated_data["role"] = User.Role.ADMIN

        if org_role_id is not serializers.empty and actor.organization_id:
            if org_role_id is None:
                validated_data["organization_role"] = None
            else:
                org_role = OrganizationRole.objects.filter(
                    id=org_role_id, organization_id=actor.organization_id, is_active=True
                ).first()
                if not org_role:
                    raise serializers.ValidationError(
                        {"organization_role": "Invalid role for this company."}
                    )
                validated_data["organization_role"] = org_role
                if instance.role != User.Role.ADMIN and validated_data.get("role", instance.role) != User.Role.ADMIN:
                    validated_data["role"] = org_role.base_role

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
        if "is_active_user" in validated_data:
            instance.is_active = bool(instance.is_active_user)
        instance.save()
        if projects is not None:
            safe_projects = [p for p in projects if user_can_access_project(actor, p.id)]
            instance.assigned_projects.set(safe_projects)
        return instance


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "message", "is_read", "link", "created_at"]


class MerchantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Merchant
        fields = "__all__"


class LeadDocumentSerializer(serializers.ModelSerializer):
    gst_file_url = serializers.SerializerMethodField()
    pan_file_url = serializers.SerializerMethodField()
    cheque_file_url = serializers.SerializerMethodField()
    verified_by_name = serializers.SerializerMethodField()

    class Meta:
        model = LeadDocument
        fields = [
            "id", "gst_file", "pan_file", "cheque_file",
            "gst_file_url", "pan_file_url", "cheque_file_url",
            "verification_status", "verified_by", "verified_by_name", "uploaded_at",
        ]
        read_only_fields = ["verified_by", "uploaded_at"]

    def _file_url(self, obj, field):
        f = getattr(obj, field, None)
        if not f:
            return None
        try:
            url = f.url
        except Exception:
            return None
        if url.startswith("http"):
            return url
        request = self.context.get("request")
        if request:
            return request.build_absolute_uri(url)
        return url

    def get_gst_file_url(self, obj):
        return self._file_url(obj, "gst_file")

    def get_pan_file_url(self, obj):
        return self._file_url(obj, "pan_file")

    def get_cheque_file_url(self, obj):
        return self._file_url(obj, "cheque_file")

    def get_verified_by_name(self, obj):
        if not obj.verified_by_id:
            return None
        return obj.verified_by.get_full_name() or obj.verified_by.username


def serialize_submission_location(sub):
    if not sub or sub.latitude is None or sub.longitude is None:
        return None
    from django.utils import timezone

    cap_at = getattr(sub, "location_captured_at", None) or getattr(sub, "submitted_at", None)
    return {
        "latitude": float(sub.latitude),
        "longitude": float(sub.longitude),
        "accuracy": getattr(sub, "location_accuracy", None),
        "address": getattr(sub, "location_address", "") or "",
        "city": getattr(sub, "location_city", "") or "",
        "state": getattr(sub, "location_state", "") or "",
        "source": getattr(sub, "location_source", "") or "gps",
        "captured_at": timezone.localtime(cap_at).isoformat() if cap_at else None,
    }


class FormSubmissionHistorySerializer(serializers.ModelSerializer):
    submitted_by_name = serializers.SerializerMethodField()
    action_display = serializers.CharField(source="get_action_display", read_only=True)
    answer_count = serializers.SerializerMethodField()

    class Meta:
        model = FormSubmissionHistory
        fields = [
            "id",
            "action",
            "action_display",
            "submitted_by",
            "submitted_by_name",
            "submitted_at",
            "answer_count",
            "meta",
        ]

    def get_submitted_by_name(self, obj):
        u = getattr(obj, "submitted_by", None)
        return (u.get_full_name() or "").strip() or u.username if u else None

    def get_answer_count(self, obj):
        answers = obj.answers or {}
        return sum(1 for v in answers.values() if v not in (None, "", [], {}))

    def get_submission_location(self, obj):
        return serialize_submission_location(obj)


class LeadSerializer(serializers.ModelSerializer):
    custom_data = serializers.SerializerMethodField()

    def get_custom_data(self, obj):
        sub = self._latest_sub(obj)
        return resolved_answers(obj, sub) if sub else obj.custom_data

    merchant_name = serializers.CharField(source="merchant.name", read_only=True)
    merchant_mobile = serializers.CharField(source="merchant.mobile", read_only=True)
    merchant_email = serializers.EmailField(source="merchant.email", read_only=True)
    brand_name = serializers.CharField(source="merchant.brand_name", read_only=True)
    merchant_city = serializers.CharField(source="merchant.city", read_only=True)
    project_name = serializers.CharField(source="project.name", read_only=True)
    product_name = serializers.SerializerMethodField()
    bdm_name = serializers.SerializerMethodField()
    documents = LeadDocumentSerializer(many=True, read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    submitted_by = serializers.SerializerMethodField()
    submitted_by_name = serializers.SerializerMethodField()
    submitted_at = serializers.SerializerMethodField()
    first_submitted_by = serializers.SerializerMethodField()
    first_submitted_by_name = serializers.SerializerMethodField()
    first_submitted_at = serializers.SerializerMethodField()
    last_updated_by = serializers.SerializerMethodField()
    last_updated_by_name = serializers.SerializerMethodField()
    submission_count = serializers.SerializerMethodField()
    submission_history = serializers.SerializerMethodField()
    submission_location = serializers.SerializerMethodField()

    class Meta:
        model = Lead
        fields = [
            "id", "project", "project_name", "product", "product_name", "merchant", "merchant_name", "merchant_mobile",
            "merchant_email", "brand_name", "merchant_city", "bdm", "bdm_name",
            "status", "status_display", "follow_up_date", "notes", "custom_data",
            "submitted_by", "submitted_by_name", "submitted_at",
            "first_submitted_by", "first_submitted_by_name", "first_submitted_at",
            "last_updated_by", "last_updated_by_name", "submission_count", "submission_history",
            "submission_location",
            "documents", "created_at", "updated_at",
        ]

    def _user_label(self, user):
        if not user:
            return None
        return (user.get_full_name() or "").strip() or user.username

    def _latest_sub(self, obj):
        subs = list(obj.form_submissions.all())
        if not subs:
            return None
        return max(subs, key=lambda s: (s.submitted_at.timestamp() if s.submitted_at else 0, s.id))

    def get_bdm_name(self, obj):
        return self._user_label(obj.bdm)

    def get_product_name(self, obj):
        return lead_product_name(obj, self._latest_sub(obj))

    def get_submitted_by(self, obj):
        sub = self._latest_sub(obj)
        return sub.submitted_by_id if sub else None

    def get_submitted_by_name(self, obj):
        sub = self._latest_sub(obj)
        return self._user_label(sub.submitted_by) if sub and sub.submitted_by_id else None

    def get_submitted_at(self, obj):
        sub = self._latest_sub(obj)
        if not sub or not sub.submitted_at:
            return None
        from django.utils import timezone

        return timezone.localtime(sub.submitted_at).isoformat()

    def get_first_submitted_by(self, obj):
        sub = self._latest_sub(obj)
        if not sub:
            return None
        return sub.first_submitted_by_id or sub.submitted_by_id

    def get_first_submitted_by_name(self, obj):
        sub = self._latest_sub(obj)
        if not sub:
            return None
        u = getattr(sub, "first_submitted_by", None) or getattr(sub, "submitted_by", None)
        return self._user_label(u)

    def get_first_submitted_at(self, obj):
        sub = self._latest_sub(obj)
        if not sub:
            return None
        dt = sub.first_submitted_at or sub.submitted_at
        if not dt:
            return None
        from django.utils import timezone

        return timezone.localtime(dt).isoformat()

    def get_last_updated_by(self, obj):
        sub = self._latest_sub(obj)
        return sub.last_updated_by_id if sub else None

    def get_last_updated_by_name(self, obj):
        sub = self._latest_sub(obj)
        if not sub:
            return None
        u = getattr(sub, "last_updated_by", None) or getattr(sub, "submitted_by", None)
        return self._user_label(u)

    def get_submission_count(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "submission_history" in obj._prefetched_objects_cache:
            return sum(event.submission_id is not None for event in obj._prefetched_objects_cache["submission_history"])
        if self.context.get("include_history"):
            return obj.submission_history.filter(submission__isnull=False).count()
        return 1 if self._latest_sub(obj) else 0

    def get_submission_history(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "submission_history" in obj._prefetched_objects_cache:
            events = [event for event in obj._prefetched_objects_cache["submission_history"] if event.submission_id is not None][:20]
            return FormSubmissionHistorySerializer(events, many=True).data
        if self.context.get("include_history"):
            events = list(obj.submission_history.filter(submission__isnull=False).select_related("submitted_by")[:20])
            return FormSubmissionHistorySerializer(events, many=True).data
        return []

    def get_submission_location(self, obj):
        return serialize_submission_location(self._latest_sub(obj))


class LeadWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Lead
        fields = ["id", "project", "merchant", "bdm", "status", "follow_up_date", "notes"]


class LeadCreateSerializer(serializers.Serializer):
    project = serializers.PrimaryKeyRelatedField(queryset=Project.objects.all())
    merchant_name = serializers.CharField(max_length=200)
    merchant_mobile = serializers.CharField(max_length=15)
    merchant_email = serializers.EmailField(required=False, allow_blank=True, default="")
    brand_name = serializers.CharField(required=False, allow_blank=True, default="")
    city = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")
    merchant_city = serializers.CharField(required=False, allow_blank=True, allow_null=True, default="")
    product = serializers.PrimaryKeyRelatedField(queryset=Product.objects.all(), required=False, allow_null=True)
    status = serializers.ChoiceField(choices=Lead.Status.choices, default=Lead.Status.INTERESTED)
    follow_up_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    bdm = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active_user=True),
        required=False,
        allow_null=True,
    )
    force = serializers.BooleanField(required=False, default=False, write_only=True)
    fresh_direct = serializers.BooleanField(required=False, default=False, write_only=True)
    answers = serializers.DictField(required=False, default=None, allow_null=True, write_only=True)
    custom_data = serializers.DictField(required=False, default=None, allow_null=True, write_only=True)
    remarks = serializers.CharField(required=False, allow_blank=True, default="", write_only=True)
    visit_id = serializers.IntegerField(required=False, allow_null=True, write_only=True)
    location = serializers.DictField(required=False, default=None, allow_null=True, write_only=True)
    latitude = serializers.FloatField(required=False, allow_null=True, write_only=True)
    longitude = serializers.FloatField(required=False, allow_null=True, write_only=True)
    location_accuracy = serializers.FloatField(required=False, allow_null=True, write_only=True)
    location_address = serializers.CharField(required=False, allow_blank=True, default="", write_only=True)
    location_city = serializers.CharField(required=False, allow_blank=True, default="", write_only=True)
    location_state = serializers.CharField(required=False, allow_blank=True, default="", write_only=True)
    location_source = serializers.CharField(required=False, allow_blank=True, default="", write_only=True)

    def validate_project(self, project):
        from .permissions import user_can_access_project

        user = self.context["request"].user
        if not user_can_access_project(user, project.id):
            raise serializers.ValidationError("You do not have access to this project.")
        return project

    def validate_bdm(self, bdm):
        if bdm is None:
            return None
        from .permissions import users_for_user

        actor = self.context["request"].user
        if bdm.role == User.Role.BDM or actor.id == bdm.id:
            if actor.organization_id and bdm.organization_id != actor.organization_id:
                raise serializers.ValidationError("Assignee belongs to another company.")
            return bdm
        if not users_for_user(actor).filter(id=bdm.id).exists():
            raise serializers.ValidationError("Cannot assign lead to this user.")
        return bdm

    def validate(self, attrs):
        product = attrs.get("product")
        project = attrs.get("project")
        if product and project and product.project_id != project.id:
            raise serializers.ValidationError({"product": "Product must belong to the selected project."})
        if attrs.get("fresh_direct") and project and not getattr(project, "fresh_direct_enabled", False):
            raise serializers.ValidationError(
                "Fresh Direct is turned off for this project. Open an existing lead instead."
            )
        # Validate inline form answers atomically if sent
        raw_answers = attrs.get("answers")
        if raw_answers is None:
            raw_answers = attrs.get("custom_data")
        if isinstance(raw_answers, dict) and raw_answers:
            form = getattr(project, "custom_form", None)
            if form is None:
                form = CustomForm.objects.filter(project=project, is_active=True).first()
            if form and form.is_active:
                from .permissions import effective_form_schema, validate_form_answers

                schema = effective_form_schema(form)
                errors = validate_form_answers(schema, raw_answers)
                if errors:
                    raise serializers.ValidationError({"answers": errors})
        return attrs

    def create(self, validated_data):
        validated_data.pop("force", None)
        validated_data.pop("fresh_direct", None)
        raw_answers = validated_data.pop("answers", None)
        raw_custom = validated_data.pop("custom_data", None)
        answers = raw_answers if raw_answers is not None else raw_custom
        remarks = (validated_data.pop("remarks", "") or "").strip()
        visit_id = validated_data.pop("visit_id", None)
        loc_payload = {
            "location": validated_data.pop("location", None),
            "latitude": validated_data.pop("latitude", None),
            "longitude": validated_data.pop("longitude", None),
            "location_accuracy": validated_data.pop("location_accuracy", None),
            "location_address": validated_data.pop("location_address", ""),
            "location_city": validated_data.pop("location_city", ""),
            "location_state": validated_data.pop("location_state", ""),
            "location_source": validated_data.pop("location_source", ""),
        }
        city_val = (validated_data.pop("city", "") or validated_data.pop("merchant_city", "") or "").strip()

        user = self.context["request"].user
        project = validated_data["project"]
        bdm = validated_data.pop("bdm", None) or user
        if user.role == User.Role.BDM:
            bdm = user

        mobile = validated_data["merchant_mobile"].strip()
        with transaction.atomic():
            merchant, created = Merchant.objects.get_or_create(
                project=project,
                mobile=mobile,
                defaults={
                    "name": validated_data["merchant_name"].strip(),
                    "email": validated_data.get("merchant_email", ""),
                    "brand_name": validated_data.get("brand_name", ""),
                    "city": city_val,
                },
            )
            if not created:
                # Only enrich blank fields; never overwrite existing merchant metadata for duplicate leads.
                m_updates = []
                if not merchant.email and validated_data.get("merchant_email"):
                    merchant.email = validated_data["merchant_email"]
                    m_updates.append("email")
                if not merchant.brand_name and validated_data.get("brand_name"):
                    merchant.brand_name = validated_data["brand_name"]
                    m_updates.append("brand_name")
                if not merchant.city and city_val:
                    merchant.city = city_val
                    m_updates.append("city")
                if m_updates:
                    merchant.save(update_fields=m_updates)

            notes_val = validated_data.get("notes", "") or ""
            if remarks:
                notes_val = f"{notes_val}\nForm remarks: {remarks}".strip() if notes_val else f"Form remarks: {remarks}"

            lead = Lead.objects.create(
                project=project,
                product=validated_data.get("product"),
                merchant=merchant,
                bdm=bdm,
                status=validated_data.get("status", Lead.Status.INTERESTED),
                follow_up_date=validated_data.get("follow_up_date"),
                notes=notes_val,
            )

            if isinstance(answers, dict) and answers:
                form = getattr(project, "custom_form", None)
                if form is None:
                    form = CustomForm.objects.filter(project=project, is_active=True).first()
                if form and form.is_active:
                    if not form.enable_collection:
                        for f in form.schema or []:
                            if f.get("metric_role") == "collection" and f.get("field_id"):
                                answers.pop(f["field_id"], None)
                    from .form_sync import sync_lead_form_data
                    from .geo import extract_location_payload, resolve_location_details

                    loc = resolve_location_details(extract_location_payload(loc_payload))
                    if not city_val and loc.get("city") and not merchant.city:
                        merchant.city = loc["city"][:100]
                        merchant.save(update_fields=["city"])

                    sync_lead_form_data(
                        lead,
                        answers,
                        actor=user,
                        form=form,
                        action=FormSubmissionHistory.Action.SUBMITTED,
                        meta={"source": "lead_create"},
                        location=loc or None,
                    )
                    if visit_id:
                        from django.utils import timezone as dj_tz

                        visit = LeadVisit.objects.filter(id=visit_id, lead=lead).first()
                        if visit:
                            visit.status = LeadVisit.Status.COMPLETED
                            visit.completed_at = dj_tz.now()
                            visit.save(update_fields=["status", "completed_at"])
        return lead


class LeadUpdateSerializer(serializers.ModelSerializer):
    merchant_name = serializers.CharField(required=False)
    merchant_mobile = serializers.CharField(required=False)
    merchant_email = serializers.EmailField(required=False, allow_blank=True)
    brand_name = serializers.CharField(required=False, allow_blank=True)
    city = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    merchant_city = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    class Meta:
        model = Lead
        fields = [
            "status", "follow_up_date", "notes", "custom_data", "product",
            "merchant_name", "merchant_mobile", "merchant_email", "brand_name", "city", "merchant_city",
        ]

    def validate_product(self, product):
        if product and self.instance and product.project_id != self.instance.project_id:
            raise serializers.ValidationError("Product must belong to the lead's project.")
        return product

    def update(self, instance, validated_data):
        if "merchant_city" in validated_data and "city" not in validated_data:
            validated_data["city"] = validated_data.pop("merchant_city")
        else:
            validated_data.pop("merchant_city", None)
        if validated_data.get("city") is None and "city" in validated_data:
            validated_data["city"] = ""

        merchant_map = {
            "merchant_name": "name",
            "merchant_mobile": "mobile",
            "merchant_email": "email",
            "brand_name": "brand_name",
            "city": "city",
        }
        merchant_updates = {}
        for key, field in merchant_map.items():
            if key in validated_data:
                merchant_updates[field] = validated_data.pop(key)

        if merchant_updates:
            if "mobile" in merchant_updates:
                new_mob = str(merchant_updates["mobile"]).strip()
                merchant_updates["mobile"] = new_mob
                clash = Merchant.objects.filter(
                    project_id=instance.project_id,
                    mobile=new_mob,
                ).exclude(id=instance.merchant_id).first()
                if clash:
                    raise serializers.ValidationError(
                        {"merchant_mobile": "Another merchant in this project already uses this mobile."}
                    )
            for field, val in merchant_updates.items():
                setattr(instance.merchant, field, val)
            try:
                instance.merchant.save()
            except IntegrityError:
                raise serializers.ValidationError({"merchant_mobile": "Duplicate merchant mobile in project."})

        custom_changed = "custom_data" in validated_data
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if custom_changed:
            from .form_sync import sync_lead_form_data

            req = self.context.get("request")
            actor = getattr(req, "user", None) if req else None
            sync_lead_form_data(
                instance,
                instance.custom_data or {},
                actor=actor,
                bump_submitted_at=False,
                preserve_submitter=True,
                action=FormSubmissionHistory.Action.UPDATED,
                meta={"source": "lead_update"},
            )
        return instance


class TeamSerializer(serializers.ModelSerializer):
    member_names = serializers.SerializerMethodField()
    member_details = serializers.SerializerMethodField()
    project_name = serializers.CharField(source="project.name", read_only=True)
    manager_name = serializers.SerializerMethodField()
    members = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(is_active_user=True),
        many=True,
        required=False,
    )

    class Meta:
        model = Team
        fields = [
            "id", "name", "project", "project_name", "manager", "manager_name",
            "members", "member_names", "member_details", "created_at",
        ]

    def get_member_names(self, obj):
        return [u.get_full_name() or u.username for u in obj.members.all()]

    def get_member_details(self, obj):
        return [
            {
                "id": u.id,
                "name": u.get_full_name() or u.username,
                "role": u.role,
                "username": u.username,
            }
            for u in obj.members.all()
        ]

    def get_manager_name(self, obj):
        return obj.manager.get_full_name() or obj.manager.username

    def validate_manager(self, manager):
        if manager.role not in (User.Role.MANAGER, User.Role.TL, User.Role.ADMIN):
            raise serializers.ValidationError("Team manager must be a Manager, TL, or Admin.")
        return manager

    def validate(self, data):
        request = self.context.get("request")
        if not request:
            return data
        actor = request.user
        manager = data.get("manager") or (self.instance.manager if self.instance else None)
        members = data.get("members")
        if members is None and self.instance:
            return data

        member_list = list(members or [])
        if actor.role == User.Role.ADMIN:
            return data

        if actor.role in (User.Role.MANAGER, User.Role.TL):
            if self.instance and self.instance.manager_id != actor.id:
                raise serializers.ValidationError("You can only edit teams you manage.")
            if manager and manager.id != actor.id:
                raise serializers.ValidationError("You cannot assign teams to another manager.")
            allowed = get_descendant_ids(actor) | {actor.id}
            for member in member_list:
                if member.id not in allowed:
                    raise serializers.ValidationError(
                        f"{member.get_full_name() or member.username} is not in your reporting hierarchy."
                    )
        return data


class CustomFormSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source="project.name", read_only=True)

    class Meta:
        model = CustomForm
        fields = [
            "id",
            "project",
            "project_name",
            "title",
            "schema",
            "is_active",
            "enable_collection",
            "updated_at",
        ]


class FormSubmissionSerializer(serializers.ModelSerializer):
    answers = serializers.SerializerMethodField()

    def get_answers(self, obj):
        return resolved_answers(obj.lead, obj)

    lead_name = serializers.CharField(source="lead.merchant.name", read_only=True)
    submitted_by_name = serializers.SerializerMethodField()
    first_submitted_by_name = serializers.SerializerMethodField()
    last_updated_by_name = serializers.SerializerMethodField()
    first_submitted_at = serializers.SerializerMethodField()
    submitted_at = serializers.SerializerMethodField()
    project_name = serializers.CharField(source="custom_form.project.name", read_only=True)
    answer_preview = serializers.SerializerMethodField()
    answer_count = serializers.SerializerMethodField()
    submission_location = serializers.SerializerMethodField()

    class Meta:
        model = FormSubmission
        fields = [
            "id", "custom_form", "lead", "lead_name", "project_name",
            "submitted_by", "submitted_by_name", "submitted_at",
            "first_submitted_by", "first_submitted_by_name", "first_submitted_at",
            "last_updated_by", "last_updated_by_name",
            "answers", "answer_preview", "answer_count", "submission_location",
        ]
        read_only_fields = ["submitted_by", "submitted_at", "first_submitted_by", "first_submitted_at", "last_updated_by"]

    def _uname(self, user):
        return (user.get_full_name() or "").strip() or user.username if user else None

    def get_submitted_by_name(self, obj):
        return self._uname(obj.submitted_by)

    def get_first_submitted_by_name(self, obj):
        return self._uname(getattr(obj, "first_submitted_by", None) or getattr(obj, "submitted_by", None))

    def get_last_updated_by_name(self, obj):
        return self._uname(getattr(obj, "last_updated_by", None) or getattr(obj, "submitted_by", None))

    def get_submitted_at(self, obj):
        if not obj.submitted_at:
            return None
        from django.utils import timezone

        return timezone.localtime(obj.submitted_at).isoformat()

    def get_first_submitted_at(self, obj):
        dt = obj.first_submitted_at or obj.submitted_at
        if not dt:
            return None
        from django.utils import timezone

        return timezone.localtime(dt).isoformat()

    def get_answer_preview(self, obj):
        from .form_sync import answer_preview

        schema = []
        try:
            schema = obj.custom_form.schema or []
        except Exception:
            schema = []
        return answer_preview(self.get_answers(obj), schema)

    def get_answer_count(self, obj):
        answers = self.get_answers(obj)
        return sum(1 for v in answers.values() if v not in (None, "", [], {}))

    def get_submission_location(self, obj):
        return serialize_submission_location(obj)


class LeadVisitSerializer(serializers.ModelSerializer):
    lead_name = serializers.CharField(source="lead.merchant.name", read_only=True)
    merchant_city = serializers.CharField(source="lead.merchant.city", read_only=True)
    assigned_to_name = serializers.SerializerMethodField()
    assigned_by_name = serializers.SerializerMethodField()
    project_name = serializers.CharField(source="lead.project.name", read_only=True)
    bdm_name = serializers.SerializerMethodField()

    class Meta:
        model = LeadVisit
        fields = [
            "id", "lead", "lead_name", "merchant_city", "project_name", "bdm_name",
            "assigned_to", "assigned_to_name", "assigned_by", "assigned_by_name",
            "scheduled_date", "status", "visit_type", "remarks", "completed_at", "created_at",
        ]
        read_only_fields = ["assigned_by", "completed_at", "created_at"]

    def get_assigned_to_name(self, obj):
        return obj.assigned_to.get_full_name() or obj.assigned_to.username

    def get_assigned_by_name(self, obj):
        if not obj.assigned_by_id:
            return None
        return obj.assigned_by.get_full_name() or obj.assigned_by.username

    def get_bdm_name(self, obj):
        return obj.lead.bdm.get_full_name() or obj.lead.bdm.username


class BulkUploadJobSerializer(serializers.ModelSerializer):
    class Meta:
        model = BulkUploadJob
        fields = ["id", "project", "status", "total_rows", "success_rows", "error_log", "created_at"]


class AuditLogSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            "id", "actor", "actor_name", "action", "entity_type", "entity_id",
            "message", "meta", "created_at",
        ]

    def get_actor_name(self, obj):
        if not obj.actor_id:
            return "System"
        return obj.actor.get_full_name() or obj.actor.username


class SalesTargetSerializer(serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    project_name = serializers.CharField(source="project.name", read_only=True, allow_null=True)
    created_by_name = serializers.SerializerMethodField()
    actual_confirmed = serializers.IntegerField(read_only=True, required=False)
    actual_leads = serializers.IntegerField(read_only=True, required=False)
    confirmed_pct = serializers.FloatField(read_only=True, required=False)
    leads_pct = serializers.FloatField(read_only=True, required=False)

    class Meta:
        model = SalesTarget
        validators = []  # Monthly upsert is serialized on the user row.
        fields = [
            "id", "user", "user_name", "project", "project_name",
            "year", "month", "target_confirmed", "target_leads",
            "created_by", "created_by_name", "created_at", "updated_at",
            "actual_confirmed", "actual_leads", "confirmed_pct", "leads_pct",
        ]
        read_only_fields = ["created_by", "created_at", "updated_at"]

    def get_user_name(self, obj):
        return obj.user.get_full_name() or obj.user.username

    def get_created_by_name(self, obj):
        if not obj.created_by_id:
            return None
        return obj.created_by.get_full_name() or obj.created_by.username

    def validate_year(self, value):
        if not 1 <= value <= 9999:
            raise serializers.ValidationError("Invalid year.")
        return value

    def validate_month(self, value):
        if value < 1 or value > 12:
            raise serializers.ValidationError("Month must be 1–12.")
        return value


class SubscriptionPackageSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionPackage
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "price",
            "currency",
            "trial_days",
            "module_keys",
            "is_active",
            "is_default",
            "sort_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def validate_module_keys(self, value):
        from .entitlements import sanitize_modules

        return sanitize_modules(value or [])

    def create(self, validated_data):
        from django.utils.text import slugify

        from .entitlements import sanitize_modules

        if not validated_data.get("slug"):
            base = slugify(validated_data.get("name") or "package")[:40] or "package"
            slug = base
            n = 1
            while SubscriptionPackage.objects.filter(slug=slug).exists():
                n += 1
                slug = f"{base}-{n}"
            validated_data["slug"] = slug
        validated_data["module_keys"] = sanitize_modules(validated_data.get("module_keys"))
        if validated_data.get("is_default"):
            SubscriptionPackage.objects.filter(is_default=True).update(is_default=False)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        from .entitlements import sanitize_modules

        if "module_keys" in validated_data:
            validated_data["module_keys"] = sanitize_modules(validated_data.get("module_keys"))
        if validated_data.get("is_default"):
            SubscriptionPackage.objects.filter(is_default=True).exclude(pk=instance.pk).update(is_default=False)
        return super().update(instance, validated_data)


class OrganizationDocumentSerializer(serializers.ModelSerializer):
    doc_type_display = serializers.CharField(source="get_doc_type_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    file_url = serializers.SerializerMethodField()
    verified_by_name = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationDocument
        fields = [
            "id",
            "organization",
            "doc_type",
            "doc_type_display",
            "label",
            "file",
            "file_url",
            "status",
            "status_display",
            "notes",
            "uploaded_by",
            "verified_by",
            "verified_by_name",
            "verified_at",
            "created_at",
        ]
        read_only_fields = ["organization", "uploaded_by", "verified_by", "verified_at", "created_at"]

    def get_file_url(self, obj):
        try:
            return obj.file.url if obj.file else None
        except Exception:
            return None

    def get_verified_by_name(self, obj):
        if not obj.verified_by_id:
            return None
        u = obj.verified_by
        return u.get_full_name() or u.username


class OrganizationSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    approved_by_name = serializers.SerializerMethodField()
    user_count = serializers.SerializerMethodField()
    project_count = serializers.SerializerMethodField()
    document_count = serializers.SerializerMethodField()
    access_allowed = serializers.BooleanField(source="is_access_allowed", read_only=True)
    package_name = serializers.CharField(source="package.name", read_only=True, allow_null=True)
    package_price = serializers.DecimalField(
        source="package.price", max_digits=12, decimal_places=2, read_only=True, allow_null=True
    )
    payment_status_display = serializers.CharField(source="get_payment_status_display", read_only=True)
    docs_verification_status_display = serializers.CharField(
        source="get_docs_verification_status_display", read_only=True
    )
    docs_verified_by_name = serializers.SerializerMethodField()
    documents = OrganizationDocumentSerializer(many=True, read_only=True)

    class Meta:
        model = Organization
        fields = [
            "id",
            "name",
            "slug",
            "email",
            "phone",
            "city",
            "status",
            "status_display",
            "plan_label",
            "trial_ends_at",
            "payment_notes",
            "package",
            "package_name",
            "package_price",
            "enabled_modules",
            "payment_status",
            "payment_status_display",
            "amount_paid",
            "paid_at",
            "package_assigned_at",
            "docs_verification_status",
            "docs_verification_status_display",
            "docs_verified_at",
            "docs_verified_by_name",
            "docs_rejection_reason",
            "documents",
            "document_count",
            "hrms_connected",
            "hrms_company_id",
            "hrms_api_base_url",
            "admin_name",
            "is_public",
            "created_at",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "user_count",
            "project_count",
            "access_allowed",
        ]
        read_only_fields = [
            "slug",
            "created_at",
            "approved_by",
            "approved_at",
            "paid_at",
            "package_assigned_at",
            "docs_verified_at",
        ]

    def get_approved_by_name(self, obj):
        if not obj.approved_by_id:
            return None
        return obj.approved_by.get_full_name() or obj.approved_by.username

    def get_docs_verified_by_name(self, obj):
        if not obj.docs_verified_by_id:
            return None
        return obj.docs_verified_by.get_full_name() or obj.docs_verified_by.username

    def get_user_count(self, obj):
        return obj.users.filter(is_active_user=True).count()

    def get_project_count(self, obj):
        return obj.projects.filter(is_active=True).count()

    def get_document_count(self, obj):
        return obj.documents.count()


class OrganizationWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = [
            "name",
            "email",
            "phone",
            "city",
            "status",
            "plan_label",
            "trial_ends_at",
            "payment_notes",
            "hrms_connected",
            "hrms_company_id",
            "hrms_api_base_url",
            "admin_name",
            "is_public",
        ]

    def create(self, validated_data):
        from django.utils.text import slugify

        from .entitlements import apply_package_to_org, get_default_package, sanitize_modules

        name = validated_data.get("name") or "Company"
        base = slugify(name)[:40] or "company"
        slug = base
        n = 1
        while Organization.objects.filter(slug=slug).exists():
            n += 1
            slug = f"{base}-{n}"
        validated_data["slug"] = slug
        org = super().create(validated_data)
        pkg = get_default_package()
        if pkg:
            apply_package_to_org(org, pkg)
            if org.status == Organization.Status.TRIAL and not org.trial_ends_at:
                from datetime import timedelta

                from django.utils import timezone

                org.trial_ends_at = timezone.now() + timedelta(days=max(1, pkg.trial_days or 15))
            org.save()
        elif not org.enabled_modules:
            org.enabled_modules = sanitize_modules([])
            org.save(update_fields=["enabled_modules"])
        return org


class VerificationWorkSerializer(serializers.ModelSerializer):
    merchant_profile_fields = serializers.SerializerMethodField()
    lead_name = serializers.CharField(source="lead.merchant.name", read_only=True)
    project_name = serializers.CharField(source="lead.project.name", read_only=True)
    bdm_name = serializers.SerializerMethodField()
    submitted_by_name = serializers.SerializerMethodField()
    submitted_at = serializers.SerializerMethodField()
    first_submitted_by_name = serializers.SerializerMethodField()
    first_submitted_at = serializers.SerializerMethodField()
    last_updated_by_name = serializers.SerializerMethodField()
    assigned_to_name = serializers.SerializerMethodField()
    assigned_by_name = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    document_status = serializers.CharField(source="document.verification_status", read_only=True, allow_null=True)
    merchant_city = serializers.CharField(source="lead.merchant.city", read_only=True)
    answers = serializers.SerializerMethodField()
    answer_preview = serializers.SerializerMethodField()
    form_schema = serializers.SerializerMethodField()
    submission_location = serializers.SerializerMethodField()

    class Meta:
        model = VerificationWork
        fields = [
            "id",
            "organization",
            "lead",
            "lead_name",
            "project_name",
            "bdm_name",
            "submitted_by_name",
            "submitted_at",
            "first_submitted_by_name",
            "first_submitted_at",
            "last_updated_by_name",
            "merchant_city",
            "form_submission",
            "document",
            "document_status",
            "title",
            "status",
            "status_display",
            "priority",
            "assigned_to",
            "assigned_to_name",
            "assigned_by",
            "assigned_by_name",
            "due_date",
            "assign_notes",
            "completion_notes",
            "allow_edit",
            "merchant_profile_fields",
            "answers",
            "answer_preview",
            "form_schema",
            "submission_location",
            "completed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["organization", "assigned_by", "completed_at", "created_at", "updated_at"]

    def _resolved_answers(self, obj):
        if not obj.lead_id:
            return {}
        if not hasattr(obj, "_answer_submission"):
            obj._answer_submission = obj.form_submission if obj.form_submission_id else max(
                obj.lead.form_submissions.all(), key=lambda row: (row.submitted_at, row.pk), default=None
            )
        return resolved_answers(obj.lead, obj._answer_submission)

    def get_merchant_profile_fields(self, obj):
        self._resolved_answers(obj)
        return getattr(getattr(obj, "_answer_submission", None), "_merchant_profile_fields", [])

    def _schema(self, obj):
        form = getattr(getattr(obj.lead, "project", None), "custom_form", None)
        return (form.schema if form else None) or []

    def get_answers(self, obj):
        return self._resolved_answers(obj)

    def get_answer_preview(self, obj):
        from .form_sync import answer_preview

        return answer_preview(self._resolved_answers(obj), self._schema(obj))

    def get_form_schema(self, obj):
        """Compact schema for verification desk display/edit."""
        out = []
        for f in self._schema(obj):
            if not f.get("field_id"):
                continue
            out.append(
                {
                    "field_id": f.get("field_id"),
                    "label": f.get("label") or f.get("field_id"),
                    "type": f.get("type") or "text",
                    "required": bool(f.get("required")),
                    "live_camera_only": bool(f.get("live_camera_only")),
                }
            )
        return out

    def _user_label(self, user):
        if not user:
            return None
        return (user.get_full_name() or "").strip() or user.username

    def get_bdm_name(self, obj):
        lead = getattr(obj, "lead", None)
        return self._user_label(getattr(lead, "bdm", None)) if lead else None

    def _submission_obj(self, obj):
        if obj.form_submission_id and getattr(obj, "form_submission", None):
            return obj.form_submission
        if obj.lead_id:
            subs = list(obj.lead.form_submissions.all())
            if subs:
                return max(subs, key=lambda s: (s.submitted_at.timestamp() if s.submitted_at else 0, s.id))
        return None

    def get_submitted_by_name(self, obj):
        submission = self._submission_obj(obj)
        submitter = getattr(submission, "submitted_by", None) if submission else None
        return self._user_label(submitter) or self.get_bdm_name(obj)

    def get_submitted_at(self, obj):
        submission = self._submission_obj(obj)
        dt = getattr(submission, "submitted_at", None) if submission else None
        if not dt:
            return None
        from django.utils import timezone

        return timezone.localtime(dt).isoformat()

    def get_first_submitted_by_name(self, obj):
        submission = self._submission_obj(obj)
        if not submission:
            return self.get_bdm_name(obj)
        u = getattr(submission, "first_submitted_by", None) or getattr(submission, "submitted_by", None)
        return self._user_label(u) or self.get_bdm_name(obj)

    def get_first_submitted_at(self, obj):
        submission = self._submission_obj(obj)
        if not submission:
            return None
        dt = getattr(submission, "first_submitted_at", None) or getattr(submission, "submitted_at", None)
        if not dt:
            return None
        from django.utils import timezone

        return timezone.localtime(dt).isoformat()

    def get_last_updated_by_name(self, obj):
        submission = self._submission_obj(obj)
        if not submission:
            return None
        u = getattr(submission, "last_updated_by", None) or getattr(submission, "submitted_by", None)
        return self._user_label(u)

    def get_submission_location(self, obj):
        return serialize_submission_location(self._submission_obj(obj))

    def get_assigned_to_name(self, obj):
        if not obj.assigned_to_id:
            return None
        return obj.assigned_to.get_full_name() or obj.assigned_to.username

    def get_assigned_by_name(self, obj):
        if not obj.assigned_by_id:
            return None
        return obj.assigned_by.get_full_name() or obj.assigned_by.username

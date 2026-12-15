"""CRM login helpers — platform Super Admin + JWT token obtain."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

if TYPE_CHECKING:
    from .models import User as UserModel

User = get_user_model()

# Canonical platform Super Admin (override password via env PLATFORM_SUPERADMIN_PASSWORD in production)
PLATFORM_SUPERADMIN_USERNAME = os.getenv("PLATFORM_SUPERADMIN_USERNAME", "Rahul")
PLATFORM_SUPERADMIN_EMAIL = os.getenv("PLATFORM_SUPERADMIN_EMAIL", "rahul@crm.local")


def ensure_platform_superadmin() -> UserModel | None:
    """
    Create platform Super Admin on initial setup if no active Super Admin exists yet.
    When an existing password is already set, only update via explicit PLATFORM_SUPERADMIN_PASSWORD env.
    """
    user = User.objects.filter(username__iexact=PLATFORM_SUPERADMIN_USERNAME).first()
    env_pass = os.getenv("PLATFORM_SUPERADMIN_PASSWORD", "")
    if not user:
        if User.objects.filter(role=User.Role.SUPERADMIN, is_active_user=True).exists():
            return User.objects.filter(role=User.Role.SUPERADMIN, is_active_user=True).first()
        init_pw = env_pass or "India@1432"
        user = User.objects.create_user(
            username=PLATFORM_SUPERADMIN_USERNAME,
            email=PLATFORM_SUPERADMIN_EMAIL,
            password=init_pw,
            first_name=PLATFORM_SUPERADMIN_USERNAME,
            role=User.Role.SUPERADMIN,
            is_staff=True,
            is_superuser=True,
            is_active=True,
            is_active_user=True,
        )
        user.organization = None
        user.save(update_fields=["organization"])
        return User.objects.get(pk=user.pk)

    update_fields = []
    if user.role != User.Role.SUPERADMIN:
        user.role = User.Role.SUPERADMIN
        update_fields.append("role")
    if user.organization_id is not None:
        user.organization = None
        update_fields.append("organization")
    if not user.is_active:
        user.is_active = True
        update_fields.append("is_active")
    if not user.is_active_user:
        user.is_active_user = True
        update_fields.append("is_active_user")
    if not user.is_staff:
        user.is_staff = True
        update_fields.append("is_staff")
    if not user.is_superuser:
        user.is_superuser = True
        update_fields.append("is_superuser")
    if env_pass and not user.check_password(env_pass):
        user.set_password(env_pass)
        update_fields.append("password")
    if update_fields:
        user.save(update_fields=list(dict.fromkeys(update_fields)))
    return User.objects.get(pk=user.pk)


class CRMTokenObtainPairSerializer(TokenObtainPairSerializer):
    """
    Direct password check + token issue + unified user payload (single login API call).
    Enforces active user and organization access checks across ALL roles.
    """

    def validate(self, attrs):
        try:
            ensure_platform_superadmin()
        except Exception:
            pass

        raw_username = (attrs.get(self.username_field) or "").strip()
        password = attrs.get("password") or ""
        if not raw_username or not password:
            raise AuthenticationFailed(
                "No active account found with the given credentials",
                code="no_active_account",
            )

        user = User.objects.filter(username__iexact=raw_username).first()
        if user is None and "@" in raw_username:
            user = User.objects.filter(email__iexact=raw_username).order_by("id").first()
        if user is None or not user.check_password(password):
            raise AuthenticationFailed(
                "No active account found with the given credentials",
                code="no_active_account",
            )

        if not user.is_active or not getattr(user, "is_active_user", True):
            raise AuthenticationFailed(
                "This account is deactivated. Contact your Admin.",
                code="user_inactive",
            )

        if user.role != User.Role.SUPERADMIN:
            org = getattr(user, "organization", None)
            if org is not None:
                if org.status == "rejected":
                    raise AuthenticationFailed(
                        "Company registration was rejected.",
                        code="org_rejected",
                    )
                if org.status == "suspended":
                    raise AuthenticationFailed(
                        "Company account is suspended. Contact platform administrator.",
                        code="org_suspended",
                    )
                if org.status == "pending":
                    raise AuthenticationFailed(
                        "Company registration is awaiting Super Admin corporate document verification and approval.",
                        code="org_pending",
                    )
                if getattr(org, "docs_verification_status", "verified") != "verified":
                    raise AuthenticationFailed(
                        "Corporate documents are not verified yet. Please wait for Super Admin review.",
                        code="org_docs_pending",
                    )
                if org.status == "trial" and org.trial_ends_at and org.trial_ends_at < timezone.now():
                    raise AuthenticationFailed(
                        "Company trial has expired. Please contact your administrator to renew.",
                        code="org_trial_expired",
                    )

        refresh = RefreshToken.for_user(user)
        self.user = user
        from .permissions import build_me_payload

        return {
            "refresh": str(refresh),
            "access": str(refresh.access_token),
            "role": user.role,
            "username": user.username,
            "user": build_me_payload(user),
        }


class CRMTokenObtainPairView(TokenObtainPairView):
    serializer_class = CRMTokenObtainPairSerializer

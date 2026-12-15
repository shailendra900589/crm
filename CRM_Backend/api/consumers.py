import json
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.contrib.auth import get_user_model
from rest_framework_simplejwt.tokens import AccessToken


class DashboardConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.group = None
        self.scope_name = self.scope["url_route"]["kwargs"].get("scope", "admin")
        qs = parse_qs(self.scope.get("query_string", b"").decode())
        token = (qs.get("token") or [""])[0].strip()
        if not token:
            await self.close(code=4001)
            return

        try:
            access = AccessToken(token)
            user_id = access.get("user_id")
        except Exception:
            await self.close(code=4001)
            return

        auth_info = await self._authorize_user(user_id, self.scope_name)
        if not auth_info:
            await self.close(code=4003)
            return

        org_id = auth_info["org_id"]
        if self.scope_name.startswith("project_"):
            self.group = f"dashboard_{self.scope_name}"
        else:
            self.group = f"org_{org_id or 0}_dashboard_{self.scope_name}"

        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        if getattr(self, "group", None):
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def dashboard_update(self, event):
        await self.send(text_data=json.dumps(event))

    @database_sync_to_async
    def _authorize_user(self, user_id, scope_name: str):
        from .permissions import is_admin, is_superadmin, user_can_access_project

        User = get_user_model()
        user = User.objects.select_related("organization").filter(
            id=user_id, is_active=True, is_active_user=True
        ).first()
        if not user:
            return None

        if not is_superadmin(user) and user.organization_id and not user.organization.is_access_allowed():
            return None

        if scope_name == "admin" and not is_admin(user):
            return None

        if scope_name.startswith("project_"):
            try:
                pid = int(scope_name.split("_", 1)[1])
            except (ValueError, IndexError):
                return None
            if not user_can_access_project(user, pid):
                return None

        return {"id": user.id, "org_id": 0 if is_superadmin(user) else user.organization_id}

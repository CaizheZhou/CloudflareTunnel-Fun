"""业务服务集合，统一挂载到 AppContext.services。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .auth_service import AuthService
from .installer_service import InstallerService
from .named_tunnel_service import NamedTunnelService
from .quick_tunnel_service import QuickTunnelService
from .tunnel_manager_service import TunnelManagerService
from .update_service import UpdateService

if TYPE_CHECKING:
    from .context import AppContext


class ServiceBundle:
    def __init__(self, ctx: "AppContext") -> None:
        self.installer = InstallerService(ctx)
        self.auth = AuthService(ctx)
        self.quick = QuickTunnelService(ctx)
        self.named = NamedTunnelService(ctx)
        self.manager = TunnelManagerService(ctx)
        self.update = UpdateService(ctx)

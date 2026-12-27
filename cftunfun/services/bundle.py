"""业务服务集合，统一挂载到 AppContext.services。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .account_transfer import AccountTransferService
from .auth_service import AuthService
from .connectivity_service import ConnectivityService
from .demo_server import DemoServer
from .installer_service import InstallerService
from .named_tunnel_service import NamedTunnelService
from .quick_tunnel_service import QuickTunnelService
from .token_check_service import TokenCheckService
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
        # API Token 权限实测（卡在 Zone:Read 上时不再误报其它权限）
        self.token_check = TokenCheckService(ctx)
        # 本地测试 Web 服务：给用户一个可直接穿透的演示页面（纯标准库）
        self.demo = DemoServer()
        # 启动连通性检测：DNS / Cloudflare / 隧道边缘 / 更新通道
        self.connectivity = ConnectivityService(ctx)
        # 账号数据一键导出 / 导入（跨电脑搬运同一份配置）
        self.transfer = AccountTransferService(ctx)

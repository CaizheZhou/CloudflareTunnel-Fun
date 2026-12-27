"""cloudflared 输出中的错误模式识别（零 UI 依赖）。

cloudflared 失败时退出码几乎总是 1，只有看日志才能区分原因。例如
`quick tunnel provisioning failed with status 429` 是 Cloudflare 侧限流，
与本地端口毫无关系；旧实现一律提示「请确认端口有服务监听」，属于误诊。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# (正则, 简短标题, 详细说明与建议)
_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"provisioning failed with status\s*429|status\s*429", re.I),
        "Cloudflare 限流（429）",
        "Cloudflare 对无账号的 trycloudflare.com 快速隧道有频率限制，同一网络/IP 短时间内"
        "创建过多隧道会被拒绝。这不是本地端口的问题。\n"
        "建议：等待几分钟到一小时后再试；或改用「命名隧道」——"
        "登录 Cloudflare 账号后创建的隧道不受此限制，且可长期稳定使用。",
    ),
    (
        re.compile(r"provisioning failed with status\s*5\d\d|status\s*5\d\d", re.I),
        "Cloudflare 服务端错误（5xx）",
        "Cloudflare 侧临时故障。建议稍后重试；若持续出现请查看 "
        "https://www.cloudflarestatus.com/",
    ),
    (
        re.compile(r"failed to request quick tunnel|no more connections|"
                   r"error creating tunnel|tunnel create failed", re.I),
        "快速隧道创建失败",
        "Cloudflare 拒绝了创建请求。常见原因是网络限制或临时服务异常，建议稍后重试，"
        "或改用需要账号的命名隧道。",
    ),
    (
        re.compile(r"context deadline exceeded|i/o timeout|connection timed out|"
                   r"dial tcp .* i/o timeout", re.I),
        "连接 Cloudflare 边缘节点超时",
        "本地到 Cloudflare 边缘的网络不通或被拦截。建议检查代理/VPN/防火墙设置；"
        "程序已默认使用 IPv4 与 HTTP/2，如仍失败可尝试关闭代理后重试。",
    ),
    (
        re.compile(r"tls handshake|tls: |certificate", re.I),
        "TLS 握手失败",
        "到 Cloudflare 边缘的加密连接建立失败，通常由中间人代理、企业防火墙或系统证书异常引起。"
        "建议暂时关闭 HTTPS 拦截类软件后重试。",
    ),
    (
        re.compile(r"failed to serve tunnel connection|connection refused|"
                   r"unable to connect to origin", re.I),
        "无法连接本地源站",
        "cloudflared 已连上 Cloudflare，但访问本地服务失败。"
        "请确认本地端口上的服务确实在监听，且监听地址不是仅绑定到其它网卡。",
    ),
    (
        re.compile(r"unauthorized|invalid tunnel credentials|"
                   r"cert\.pem|please login|not logged in", re.I),
        "授权凭据无效",
        "命名隧道需要有效的 cert.pem 或 API Token。请到「账号与凭据」页重新执行登录授权。",
    ),
    (
        re.compile(r"address already in use|bind: ", re.I),
        "端口被占用",
        "本地端口已被其它进程占用，请换一个端口。",
    ),
    (
        re.compile(r"permission denied|access is denied", re.I),
        "权限不足",
        "cloudflared 缺少执行或写入权限。若安装为系统服务，请以管理员身份运行相关命令。",
    ),
]

_PORT_HINT = re.compile(
    r"dial tcp 127\.0\.0\.1:(\d+)|dial tcp \[::1\]:(\d+)|connectex:.*?:(\d+)", re.I
)


@dataclass
class FailureDiagnosis:
    """一次失败的诊断结果。"""

    title: str
    detail: str
    raw: str = ""

    @property
    def summary(self) -> str:
        return f"{self.title}"


def diagnose(output: str, *, port: int | None = None) -> FailureDiagnosis | None:
    """从 cloudflared 输出中识别失败原因；无法识别时返回 None。

    只做模式匹配，不猜测：没有命中任何已知模式就不给出结论，交由调用方
    提供通用提示。
    """
    text = output or ""
    for pattern, title, detail in _PATTERNS:
        match = pattern.search(text)
        if match:
            # 提取 cloudflared 自己报的原文行，便于用户排查
            line = _line_containing(text, match.group(0)) or match.group(0)
            return FailureDiagnosis(title=title, detail=detail, raw=line.strip())

    if port is not None and _PORT_HINT.search(text):
        return FailureDiagnosis(
            title="无法连接本地源站",
            detail=(
                f"cloudflared 尝试访问本地 {port} 端口失败。请确认该端口上的服务正在监听"
                f"（可用「检测端口」按钮验证），且服务绑定的是 localhost 而不是仅某个外部网卡。"
            ),
            raw=text.strip().splitlines()[-1] if text.strip() else "",
        )
    return None


def _line_containing(text: str, needle: str) -> str:
    for line in text.splitlines():
        if needle in line:
            # 去掉时间戳与级别前缀，只留消息体
            return re.sub(r"^\S+Z?\s+(INF|WRN|ERR|DBG)\s+", "", line).strip()
    return needle

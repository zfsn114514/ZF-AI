"""网络相关的公共判定（被各 HTTP 客户端共用）。

为什么需要「本地地址绕过代理」
----------------------------
Windows 上常见的代理工具（Clash / v2ray 等）会写入**系统代理设置**，
而 ``httpx`` 的 ``trust_env=True`` 会读取这些设置（Windows 下经由
``urllib.request.getproxies()`` 读取注册表），于是**所有** HTTP 请求——
包括访问本机 ``127.0.0.1:11434``（Ollama）、``127.0.0.1:8000``
（LM Studio）或局域网内自建服务的请求——都被绕到代理上。

后果是本地模型完全不可用（代理无法访问本机端口，常表现为 502 网关错误）。
因此：**本地与内网地址一律直连**，其余地址才尊重代理设置。
"""
from __future__ import annotations

import ipaddress
import ssl
import threading
from urllib.parse import urlsplit

__all__ = ["is_local_host", "should_bypass_proxy", "cached_ssl_context"]

#: 明确视作「本机」的域名
_LOCAL_HOSTNAMES = frozenset(
    {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
)


def is_local_host(host: str | None) -> bool:
    """判断主机是否属于本机 / 内网（应直连，不走代理）。"""
    if not host:
        return False
    hostname = host.strip().strip("[]").lower()
    if not hostname:
        return False
    if hostname in _LOCAL_HOSTNAMES:
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        # 不是 IP：交给调用方按域名处理（未知域名默认走代理）
        return False
    return (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_unspecified
    )


def should_bypass_proxy(url: str) -> bool:
    """该 URL 是否应绕过系统代理设置。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if not parts.scheme:
        return False
    host = parts.hostname
    if host is None:
        return False
    return is_local_host(host)


# ---------------------------------------------------------------------------
# SSL 上下文缓存
# ---------------------------------------------------------------------------
# httpx 每次新建 Client 都会现建一个 SSL 上下文，在 Windows 上要加载系统证书
# 库，实测约 1.8 秒——对「点一次探活」这种操作是灾难性的延迟。
# 上下文本身是线程安全且可复用的，缓存一份即可。

_ssl_context: ssl.SSLContext | None = None
_ssl_lock = threading.Lock()


def cached_ssl_context() -> ssl.SSLContext:
    """返回进程内共享的默认 SSL 上下文（只创建一次）。"""
    global _ssl_context
    if _ssl_context is None:
        with _ssl_lock:
            if _ssl_context is None:
                _ssl_context = ssl.create_default_context()
    return _ssl_context

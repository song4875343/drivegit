"""网络代理辅助：让 foldrive 使用的 httplib2/google-api-python-client 复用系统代理。

httplib2 默认不会读取 HTTP_PROXY / HTTPS_PROXY 环境变量，也不会读取 Windows 系统代理，
在需要代理访问 Google API 的网络环境下会一直卡在直连。这里统一探测环境变量和 Windows
注册表代理设置，并构造带代理的 Drive 服务实例。
"""

from __future__ import annotations

import os
from typing import NamedTuple
from urllib.parse import urlparse


class ProxyConfig(NamedTuple):
    kind: str
    host: str
    port: int
    username: str | None = None
    password: str | None = None

    @property
    def url(self) -> str:
        scheme = "socks5" if self.kind == "socks5" else "http"
        auth = ""
        if self.username:
            auth = f"{self.username}:{self.password or ''}@"
        return f"{scheme}://{auth}{self.host}:{self.port}"


def _parse_proxy(raw: str, default_kind: str = "http") -> ProxyConfig | None:
    value = (raw or "").strip()
    if not value:
        return None
    if "://" not in value:
        value = f"{default_kind}://{value}"
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    if scheme in ("socks", "socks5", "socks5h"):
        kind = "socks5"
    elif scheme in ("http", "https"):
        kind = "http"
    else:
        return None
    if not parsed.hostname or not parsed.port:
        return None
    username = parsed.username
    password = parsed.password
    if username is not None:
        from urllib.parse import unquote

        username = unquote(username)
        password = unquote(password) if password is not None else None
    return ProxyConfig(kind=kind, host=parsed.hostname, port=int(parsed.port), username=username, password=password)


def _windows_system_proxy() -> ProxyConfig | None:
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            try:
                enabled = int(winreg.QueryValueEx(key, "ProxyEnable")[0])
            except OSError:
                enabled = 0
            if not enabled:
                return None
            try:
                server = str(winreg.QueryValueEx(key, "ProxyServer")[0])
            except OSError:
                return None
    except OSError:
        return None

    for part in server.split(";"):
        entry = part.strip()
        if not entry:
            continue
        if "=" in entry:
            scheme, address = entry.split("=", 1)
            if scheme.strip().lower() in ("https", "http"):
                proxy = _parse_proxy(address.strip())
                if proxy:
                    return proxy
        else:
            proxy = _parse_proxy(entry)
            if proxy:
                return proxy
    return None


def detect_proxy() -> ProxyConfig | None:
    """按环境变量优先、Windows 系统代理兜底的顺序探测可用代理。"""
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name)
        if value:
            proxy = _parse_proxy(value)
            if proxy:
                return proxy
    return _windows_system_proxy()


def build_httplib2_proxy_info():
    proxy = detect_proxy()
    if proxy is None:
        return None
    import httplib2

    proxy_type = 2 if proxy.kind == "socks5" else 3
    return httplib2.ProxyInfo(
        proxy_type,
        proxy.host,
        proxy.port,
        proxy_user=proxy.username,
        proxy_pass=proxy.password,
    )


def build_drive_service(credentials, timeout: int = 30):
    """构造走系统代理的 Google Drive v3 客户端。"""
    import httplib2
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build

    http = httplib2.Http(timeout=timeout, proxy_info=build_httplib2_proxy_info())
    authorized_http = AuthorizedHttp(credentials, http=http)
    return build("drive", "v3", http=authorized_http, cache_discovery=False)


def install_proxy_support() -> None:
    """替换 foldrive.auth.get_service，使界面与后台 tick 的 Drive 请求都经过代理。"""
    from foldrive import auth

    existing = getattr(auth.get_service, "_foldrive_ui_proxy_aware", False)
    if existing:
        return

    proxy = detect_proxy()
    if proxy is not None:
        proxy_url = proxy.url
        os.environ.setdefault("HTTPS_PROXY", proxy_url)
        os.environ.setdefault("HTTP_PROXY", proxy_url)

    def get_service():
        credentials = auth.get_credentials()
        if credentials is None:
            raise SystemExit("Not logged in. Run: foldrive login")
        return build_drive_service(credentials)

    setattr(get_service, "_foldrive_ui_proxy_aware", True)
    auth.get_service = get_service

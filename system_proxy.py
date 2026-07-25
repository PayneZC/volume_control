"""Windows 系统代理开关（注册表 + InternetSetOption 通知）。

对齐 Clash Verge Rev（sysproxy-rs）：
- ProxyServer 写为 host:port（不要 http=/https= 分段，Electron/Cursor 更兼容）
- 先清 PAC / AutoDetect 再写手动代理
- bypass 使用 Verge 默认列表
"""

from __future__ import annotations

import ctypes
import subprocess
import winreg
from dataclasses import dataclass


INTERNET_SETTINGS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
INTERNET_OPTION_SETTINGS_CHANGED = 39
INTERNET_OPTION_REFRESH = 37

# 与 Clash Verge DEFAULT_BYPASS 一致
DEFAULT_PROXY_OVERRIDE = (
    "localhost;127.*;192.168.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;"
    "172.20.*;172.21.*;172.22.*;172.23.*;172.24.*;172.25.*;172.26.*;"
    "172.27.*;172.28.*;172.29.*;172.30.*;172.31.*;<local>"
)


@dataclass
class _ProxySnapshot:
    """保存启用代理前的系统设置，便于退出时恢复。"""

    proxy_enable: int
    proxy_server: str
    proxy_override: str
    auto_config_url: str
    auto_detect: int
    # WinHTTP 原始输出，用于退出时 reset / 还原
    winhttp_show: str


class SystemProxy:
    def __init__(self):
        self._snapshot: _ProxySnapshot | None = None
        # 记录我们启用时写入的目标，便于校验 OS 实际状态是否被其它软件改写。
        self._expected_server: str = ""

    def _read_dword(self, key, name: str, default: int = 0) -> int:
        try:
            value, _ = winreg.QueryValueEx(key, name)
            return int(value)
        except OSError:
            return default

    def _read_string(self, key, name: str, default: str = "") -> str:
        try:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value)
        except OSError:
            return default

    def _delete_value(self, key, name: str) -> None:
        try:
            winreg.DeleteValue(key, name)
        except OSError:
            pass

    def _notify_proxy_change(self) -> None:
        # 通知 WinINet 刷新，使新代理设置立即生效
        internet_set_option = ctypes.windll.Wininet.InternetSetOptionW
        internet_set_option(0, INTERNET_OPTION_SETTINGS_CHANGED, 0, 0)
        internet_set_option(0, INTERNET_OPTION_REFRESH, 0, 0)

    def _open_settings_key(self, write: bool = False):
        access = winreg.KEY_READ | (winreg.KEY_WRITE if write else 0)
        return winreg.OpenKey(winreg.HKEY_CURRENT_USER, INTERNET_SETTINGS_KEY, 0, access)

    def _run_netsh(self, args: list[str], timeout: float = 8.0) -> tuple[bool, str]:
        """执行 netsh；失败不抛异常（部分环境需管理员权限）。"""
        try:
            completed = subprocess.run(
                ["netsh", *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = (completed.stdout or "") + (completed.stderr or "")
            return completed.returncode == 0, out.strip()
        except Exception as exc:
            return False, str(exc)

    def _read_winhttp_proxy(self) -> str:
        ok, out = self._run_netsh(["winhttp", "show", "proxy"])
        return out if ok else ""

    def _apply_winhttp_proxy(self, host: str, port: int) -> None:
        """
        同步 WinHTTP 代理。Cursor / 部分 Electron 服务走 WinHTTP，
        仅改 WinINet（IE）时会出现「浏览器正常、IDE 连不上」。
        """
        bypass = "localhost;127.*;<local>"
        self._run_netsh([
            "winhttp",
            "set",
            "proxy",
            f"proxy-server={host}:{port}",
            f"bypass-list={bypass}",
        ])

    def _restore_winhttp_proxy(self, snapshot: _ProxySnapshot | None) -> None:
        """退出或关闭时复位 WinHTTP（无快照则 reset）。"""
        # 统一 reset，避免残留错误端口；原机若自定义过 WinHTTP，关闭代理后应直连
        self._run_netsh(["winhttp", "reset", "proxy"])

    def is_enabled(self) -> bool:
        try:
            with self._open_settings_key(write=False) as key:
                return self._read_dword(key, "ProxyEnable", 0) == 1
        except OSError:
            return False

    def current_server(self) -> str:
        """读取当前系统代理服务器字符串。"""
        try:
            with self._open_settings_key(write=False) as key:
                return self._read_string(key, "ProxyServer", "")
        except OSError:
            return ""

    def _format_proxy_server(self, host: str, port: int) -> str:
        """对齐 Clash Verge：统一写 host:port，供 HTTP/HTTPS/SOCKS 共用。"""
        return f"{host}:{int(port)}"

    def matches_expected(self, host: str = "127.0.0.1", port: int = 7897) -> bool:
        """核对操作系统代理是否仍指向本工具（不信任内存布尔值）。"""
        if not self.is_enabled():
            return False
        server = self.current_server().strip().lower()
        endpoint = f"{host}:{port}".lower()
        # 兼容 host:port 与历史 http=host:port;https=... 写法
        return endpoint in server

    def enable(self, host: str = "127.0.0.1", port: int = 7897) -> bool:
        """开启系统代理并指向本地混合端口；同时清掉 PAC，避免与手动代理冲突。"""
        server = self._format_proxy_server(host, port)
        try:
            with self._open_settings_key(write=True) as key:
                if self._snapshot is None:
                    self._snapshot = _ProxySnapshot(
                        proxy_enable=self._read_dword(key, "ProxyEnable", 0),
                        proxy_server=self._read_string(key, "ProxyServer", ""),
                        proxy_override=self._read_string(key, "ProxyOverride", "<local>"),
                        auto_config_url=self._read_string(key, "AutoConfigURL", ""),
                        auto_detect=self._read_dword(key, "AutoDetect", 0),
                        winhttp_show=self._read_winhttp_proxy(),
                    )
                # 对齐 Verge：启用全局代理前先清空 PAC / 自动检测
                self._delete_value(key, "AutoConfigURL")
                winreg.SetValueEx(key, "AutoDetect", 0, winreg.REG_DWORD, 0)
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, server)
                winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, DEFAULT_PROXY_OVERRIDE)
            self._expected_server = server
            self._notify_proxy_change()
            # WinHTTP 与 WinINet 双写，提升 Cursor 等应用兼容性
            self._apply_winhttp_proxy(host, port)
            return True
        except OSError:
            return False

    def disable(self) -> bool:
        """关闭系统代理；若曾备份则恢复原始设置。"""
        snapshot = self._snapshot
        try:
            with self._open_settings_key(write=True) as key:
                if self._snapshot is not None:
                    winreg.SetValueEx(
                        key, "ProxyEnable", 0, winreg.REG_DWORD, self._snapshot.proxy_enable
                    )
                    winreg.SetValueEx(
                        key, "ProxyServer", 0, winreg.REG_SZ, self._snapshot.proxy_server
                    )
                    winreg.SetValueEx(
                        key, "ProxyOverride", 0, winreg.REG_SZ, self._snapshot.proxy_override
                    )
                    if self._snapshot.auto_config_url:
                        winreg.SetValueEx(
                            key, "AutoConfigURL", 0, winreg.REG_SZ, self._snapshot.auto_config_url
                        )
                    else:
                        self._delete_value(key, "AutoConfigURL")
                    winreg.SetValueEx(
                        key, "AutoDetect", 0, winreg.REG_DWORD, self._snapshot.auto_detect
                    )
                    self._snapshot = None
                else:
                    # 无快照时仅关闭开关，避免误清空用户原有 ProxyServer 配置。
                    winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            self._expected_server = ""
            self._notify_proxy_change()
            self._restore_winhttp_proxy(snapshot)
            return True
        except OSError:
            return False

    def restore(self) -> None:
        """退出程序时仅在有快照时恢复用户原有代理配置。"""
        # 无快照说明本进程从未改写过系统代理，切勿调用 disable 以免干扰用户设置。
        if self._snapshot is not None:
            self.disable()

    def force_release(self) -> None:
        """
        退出时强制释放本工具写入的代理设置。
        即使内部开关状态不同步，也尽量恢复用户原配置或关闭本机代理。
        """
        try:
            if self._snapshot is not None:
                self.disable()
                return
            if self._expected_server:
                with self._open_settings_key(write=True) as key:
                    winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
                self._expected_server = ""
                self._notify_proxy_change()
                self._restore_winhttp_proxy(None)
                return
            # 兜底：系统代理仍指向 127.0.0.1 且由本工具开启过守卫时
            if self.is_enabled():
                server = self.current_server().lower()
                if "127.0.0.1" in server or "localhost" in server:
                    with self._open_settings_key(write=True) as key:
                        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
                    self._notify_proxy_change()
                    self._restore_winhttp_proxy(None)
        except OSError:
            pass

    def reapply_if_needed(self, host: str = "127.0.0.1", port: int = 7897) -> bool:
        """系统代理被其它软件篡改时重新写入（轻量守卫）。"""
        if not self._expected_server:
            return False
        if self.matches_expected(host, port):
            return True
        return self.enable(host=host, port=port)

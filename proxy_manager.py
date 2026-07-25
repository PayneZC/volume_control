"""
Mihomo (Clash Meta) 代理管理：订阅拉取、内核启停、节点切换。

参考 Clash Verge Rev 的架构要点：
- 测速 URL / 延迟分级
- 切换节点后关闭旧连接
- 最后写入优先的切换队列
- 内核看门狗与订阅缓存
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import yaml
from PySide6.QtCore import QObject, QTimer, Signal

import proxy_config_loader as config_loader
from system_proxy import SystemProxy

# 运行时配置（打包后内嵌于 exe，不依赖外部文件）
cfg = config_loader.cfg

MIHOMO_MIN_BYTES = 5 * 1024 * 1024
# Mihomo GEOIP/GEOSITE 规则依赖的数据文件
GEODATA_FILES = ("geoip.metadb", "geosite.dat")
GEODATA_MIN_BYTES = 64 * 1024

# 内核看门狗间隔（毫秒）
WATCHDOG_INTERVAL_MS = 4000
# 系统代理守卫间隔：拉长到 30s，避免与 Clash Verge 等客户端互相抢写导致网络抖动
PROXY_GUARD_INTERVAL_MS = 30000
# 订阅缓存文件名（仅本地缓存，界面不暴露订阅）
SUBSCRIPTION_CACHE_NAME = "subscription-cache.yaml"
# 端口被占用时自动探测的候选数量
PORT_FALLBACK_TRIES = 30
# 占位/提示节点关键词（写入运行时配置前从代理组中剔除）
PLACEHOLDER_MARKERS = ("更新订阅", "报错", "请更新", "过期", "官网", "流量耗尽", "套餐")


@dataclass
class ProxyGroup:
    """可切换的代理组。"""

    name: str
    now: str
    nodes: list[str]


class NodeHealth:
    """节点可用性状态（用于悬浮条警示与卡片配色）。"""

    UNKNOWN = "unknown"
    TESTING = "testing"
    OK = "ok"
    SLOW = "slow"
    TIMEOUT = "timeout"
    UNSELECTED = "unselected"
    META = "meta"


# 延迟阈值（毫秒），接近 Clash Verge 的体感分级
LATENCY_OK_MS = 300
LATENCY_SLOW_MS = 1500
# 批量测速的默认并发上限，平衡速度与 API 稳定性。
LATENCY_BATCH_CONCURRENCY = 8
# 不参与延迟测试的元节点
META_NODE_NAMES = frozenset({
    "DIRECT", "REJECT", "GLOBAL", "自动选择", "故障转移", "负载均衡", "COMPATIBLE",
})


class ProxyManager(QObject):
    """代理生命周期与 API 封装。"""

    status_changed = Signal(str)
    proxies_updated = Signal()
    error_occurred = Signal(str)
    latency_updated = Signal(str, int, str)
    node_health_changed = Signal()
    # 系统代理开关完成（异步 enable/disable 后回调 UI）
    proxy_toggled = Signal(bool)
    # 长耗时操作的进度文案（供面板即时提示）
    operation_progress = Signal(str)

    MODE_LABELS = {
        "rule": "规则",
        "global": "全局",
        "direct": "直连",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._process: subprocess.Popen | None = None
        self._log_handle = None  # Mihomo stdout/stderr 文件句柄，避免泄漏
        self._system_proxy = SystemProxy()
        self._enabled = False
        self._ready = False
        self._status_text = "未配置"
        self._current_mode = "rule"
        self._groups: list[ProxyGroup] = []
        self._active_group = ""
        self._active_node = ""
        self._work_dir = self._resolve_work_dir()
        self._mihomo_path = self._resolve_mihomo_runtime_path()
        self._config_path = self._work_dir / "runtime-config.yaml"
        self._log_path = self._work_dir / "mihomo.log"
        self._init_log_path = self._work_dir / "init.log"
        self._cache_path = self._work_dir / SUBSCRIPTION_CACHE_NAME
        self._node_latency: dict[str, int] = {}
        self._node_health: dict[str, str] = {}
        self._active_health = NodeHealth.UNKNOWN
        # 保护延迟与健康状态字典，避免并发测速时出现竞态。
        self._node_state_lock = threading.RLock()
        # 节点切换：最后写入优先队列（对齐 Clash Verge use-proxy-selection）
        self._select_lock = threading.Lock()
        self._select_busy = False
        self._pending_select: tuple[str, str] | None = None
        # 系统代理开关忙标记，防止连点造成竞态
        self._toggle_lock = threading.Lock()
        self._toggle_busy = False
        self._pending_enable: bool | None = None
        # 看门狗：内核异常退出后自动拉起
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(WATCHDOG_INTERVAL_MS)
        self._watchdog.timeout.connect(self._on_watchdog_tick)
        self._proxy_guard = QTimer(self)
        self._proxy_guard.setInterval(PROXY_GUARD_INTERVAL_MS)
        self._proxy_guard.timeout.connect(self._on_proxy_guard_tick)
        self._restarting = False
        self._shutting_down = False
        # 实际生效端口（可能因冲突自动偏移），启用系统代理必须用这对端口
        self._mixed_port = int(getattr(cfg, "MIXED_PORT", 7897))
        self._controller_port = int(getattr(cfg, "CONTROLLER_PORT", 9097))
        # 自动组测速预热，避免 URLTest/Fallback 初期指向订阅占位节点导致断网
        self._warmup_lock = threading.Lock()
        self._warmup_running = False
        self._initial_warmup_done = False
        self._shutdown_done = False

    @property
    def mixed_port(self) -> int:
        return self._mixed_port

    @property
    def controller_port(self) -> int:
        return self._controller_port

    @property
    def active_node_health(self) -> str:
        return self._active_health

    def is_testable_node(self, node_name: str) -> bool:
        """判断节点是否可进行延迟测试。"""
        if not node_name:
            return False
        upper = node_name.upper()
        if upper in META_NODE_NAMES or node_name in META_NODE_NAMES:
            return False
        return True

    def get_node_latency_text(self, node_name: str) -> str:
        """获取节点延迟展示文本。"""
        with self._node_state_lock:
            health = self._node_health.get(node_name, NodeHealth.UNKNOWN)
            if health == NodeHealth.TESTING:
                return "测试中…"
            if health == NodeHealth.TIMEOUT:
                return "超时"
            if health in (NodeHealth.META, NodeHealth.UNSELECTED):
                return "-"
            delay = self._node_latency.get(node_name)
            if delay is None:
                return "未测试"
            return f"{delay} ms"

    def get_node_latency_ms(self, node_name: str) -> int | None:
        """返回节点延迟毫秒数；未知/超时返回 None。"""
        with self._node_state_lock:
            health = self._node_health.get(node_name, NodeHealth.UNKNOWN)
            if health in (NodeHealth.TIMEOUT, NodeHealth.TESTING, NodeHealth.META):
                return None
            return self._node_latency.get(node_name)

    def get_node_health(self, node_name: str) -> str:
        with self._node_state_lock:
            return self._node_health.get(node_name, NodeHealth.UNKNOWN)

    def _classify_latency(self, delay_ms: int) -> str:
        # delay <=0 视为超时（Mihomo 约定 delay=0 为 timeout）
        if delay_ms <= 0:
            return NodeHealth.TIMEOUT
        if delay_ms <= LATENCY_OK_MS:
            return NodeHealth.OK
        if delay_ms <= LATENCY_SLOW_MS:
            return NodeHealth.SLOW
        return NodeHealth.TIMEOUT

    def _delay_test_url(self) -> str:
        return getattr(cfg, "DELAY_TEST_URL", "http://cp.cloudflare.com/generate_204")

    def _delay_timeout_ms(self) -> int:
        return int(getattr(cfg, "DELAY_TEST_TIMEOUT_MS", 5000))

    def _update_active_health(self) -> None:
        node = self._active_node
        with self._node_state_lock:
            if not node:
                self._active_health = NodeHealth.UNSELECTED
            elif not self.is_testable_node(node):
                self._active_health = NodeHealth.META
            else:
                self._active_health = self._node_health.get(node, NodeHealth.UNKNOWN)
        self.node_health_changed.emit()

    def test_node_latency_async(self, node_name: str) -> None:
        """后台测试单个节点延迟。"""

        def worker():
            if not self.is_testable_node(node_name) or not self.is_core_running:
                return
            self._test_node_latency_sync(node_name)
            self.node_health_changed.emit()

        threading.Thread(target=worker, daemon=True).start()

    def test_nodes_batch_async(self, node_names: list[str]) -> None:
        """后台并发测试多个节点延迟，提升批量测速效率。"""

        def worker():
            # 先过滤，避免提交无效任务。
            testable_nodes = [n for n in node_names if self.is_testable_node(n)]
            if not testable_nodes or not self.is_core_running:
                return
            max_workers = min(LATENCY_BATCH_CONCURRENCY, len(testable_nodes))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [executor.submit(self._test_node_latency_sync, name) for name in testable_nodes]
                for future in as_completed(futures):
                    # 显式消费完成状态，确保异常不会被静默忽略。
                    try:
                        future.result()
                    except Exception:
                        pass
            self.node_health_changed.emit()

        threading.Thread(target=worker, daemon=True).start()

    def test_active_node_async(self) -> None:
        """测试当前选用节点的延迟。"""
        if self._active_node and self.is_testable_node(self._active_node):
            self.test_node_latency_async(self._active_node)

    def _test_node_latency_sync(self, node_name: str) -> str:
        with self._node_state_lock:
            self._node_health[node_name] = NodeHealth.TESTING
        self.latency_updated.emit(node_name, -2, NodeHealth.TESTING)
        timeout_ms = self._delay_timeout_ms()
        try:
            encoded = urllib.parse.quote(node_name, safe="")
            test_url = urllib.parse.quote(self._delay_test_url(), safe="")
            # HTTP 超时略大于测速超时，避免底层 socket 先断开
            result = self._api_request(
                "GET",
                f"/proxies/{encoded}/delay?timeout={timeout_ms}&url={test_url}",
                timeout=timeout_ms / 1000.0 + 4.0,
            )
            delay = result.get("delay") if isinstance(result, dict) else None
            if delay is None:
                health = NodeHealth.TIMEOUT
                with self._node_state_lock:
                    self._node_latency.pop(node_name, None)
                delay_value = -1
            else:
                delay_value = int(delay)
                with self._node_state_lock:
                    self._node_latency[node_name] = delay_value
                health = self._classify_latency(delay_value)
            with self._node_state_lock:
                self._node_health[node_name] = health
        except Exception:
            health = NodeHealth.TIMEOUT
            with self._node_state_lock:
                self._node_health[node_name] = health
                self._node_latency.pop(node_name, None)
            delay_value = -1

        with self._node_state_lock:
            if node_name == self._active_node:
                self._active_health = health
        self.latency_updated.emit(node_name, delay_value, health)
        return health

    @property
    def is_ready(self) -> bool:
        return self._ready

    @property
    def is_configured(self) -> bool:
        return bool(cfg.SUBSCRIPTION_URL.strip())

    @property
    def is_core_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def is_proxy_enabled(self) -> bool:
        return self._enabled

    @property
    def status_text(self) -> str:
        return self._status_text

    @property
    def current_mode(self) -> str:
        return self._current_mode

    @property
    def groups(self) -> list[ProxyGroup]:
        return list(self._groups)

    @property
    def active_group(self) -> str:
        return self._active_group

    @property
    def active_node(self) -> str:
        return self._active_node

    def _resolve_work_dir(self) -> Path:
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        path = Path(base) / "VolumeControl" / "proxy"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _write_init_log(self, message: str) -> None:
        """记录初始化过程，便于在其他电脑上排查订阅/内核问题。"""
        try:
            with open(self._init_log_path, "a", encoding="utf-8") as f:
                f.write(message.rstrip() + "\n")
        except Exception:
            pass

    def _ssl_context(self) -> ssl.SSLContext:
        """打包后使用 certifi 证书链，避免 HTTPS 请求失败。"""
        try:
            import certifi

            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            return ssl.create_default_context()

    def _http_get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 60.0,
        retries: int = 3,
    ) -> bytes:
        """带重试的 HTTP(S) GET，兼容打包环境。"""
        req_headers = {
            "User-Agent": "clash-verge/v1.0",
            "Accept": "*/*",
        }
        if headers:
            req_headers.update(headers)

        last_error: Exception | None = None
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=self._ssl_context())
        )
        for attempt in range(retries):
            try:
                request = urllib.request.Request(url, headers=req_headers, method="GET")
                with opener.open(request, timeout=timeout) as response:
                    return response.read()
            except Exception as exc:
                last_error = exc
                self._write_init_log(f"HTTP GET retry {attempt + 1}/{retries} failed: {url} -> {exc}")
                # 短暂退避，减轻瞬时网络抖动
                time.sleep(0.4 * (attempt + 1))
        raise RuntimeError(f"网络请求失败: {last_error}") from last_error

    def _set_status(self, text: str) -> None:
        self._status_text = text
        self.status_changed.emit(text)

    def _resolve_mihomo_runtime_path(self) -> Path:
        """Mihomo 始终放在可写工作目录，避免从 PyInstaller 临时目录运行失败。"""
        return self._work_dir / cfg.MIHOMO_EXE_NAME

    def reload_config(self) -> None:
        """重新加载内置代理配置（开发环境会重读源码文件）。"""
        global cfg
        cfg = config_loader.load_proxy_config(reload_embedded=True)
        self._mihomo_path = self._resolve_mihomo_runtime_path()
        self._ready = False
        self._groups = []
        self._active_group = ""
        self._active_node = ""

    def _pick_best_group(self, groups: list[ProxyGroup]) -> ProxyGroup | None:
        """跳过 GLOBAL 等元组，优先选择真实节点组。"""
        preferred = cfg.PREFERRED_SELECTOR_GROUP.strip()
        if preferred:
            found = next((g for g in groups if g.name == preferred), None)
            if found:
                return found

        skip_names = {"GLOBAL", "global", "PROXY", "Proxy", "REJECT"}
        # 优先选择节点数最多的非全局 Selector 组，更接近用户「主代理组」
        candidates = [g for g in groups if g.name not in skip_names and len(g.nodes) >= 1]
        if candidates:
            candidates.sort(key=lambda g: len(g.nodes), reverse=True)
            return candidates[0]
        return groups[0] if groups else None

    def _decode_subscription_text(self, raw: bytes) -> str:
        """解析 Clash 订阅文本（明文 YAML 或 Base64）。"""
        text = raw.decode("utf-8", errors="ignore").strip()
        if text.startswith("{") or text.startswith("proxies:"):
            return text

        # 尝试 Base64 解码（自动补齐 padding）
        compact = "".join(text.split())
        for padding in ("", "=", "==", "==="):
            try:
                decoded = base64.b64decode(compact + padding).decode("utf-8")
                if decoded.strip():
                    return decoded
            except Exception:
                continue
        return text

    def _api_base(self) -> str:
        return f"http://127.0.0.1:{self._controller_port}"

    @staticmethod
    def _is_port_free(port: int, host: str = "127.0.0.1") -> bool:
        """探测 TCP 端口是否可供本进程绑定。"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            return True
        except OSError:
            return False
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def _pick_free_port(self, preferred: int) -> int:
        """优先使用配置端口，被占用则向后寻找空闲端口。"""
        if self._is_port_free(preferred):
            return preferred
        for offset in range(1, PORT_FALLBACK_TRIES + 1):
            candidate = preferred + offset
            if candidate > 65535:
                break
            if self._is_port_free(candidate):
                self._write_init_log(f"port {preferred} busy, fallback to {candidate}")
                return candidate
        raise RuntimeError(f"无法找到可用端口（从 {preferred} 起已被占用）")

    def _resolve_runtime_ports(self) -> None:
        """
        分配 mixed / controller 端口：优先使用配置的默认端口（7897/9097）；
        仅当对应端口已被占用时，才向后寻找空闲端口，避免与其它代理客户端冲突时绑失败。
        """
        preferred_mixed = int(getattr(cfg, "MIXED_PORT", 7897))
        preferred_ctrl = int(getattr(cfg, "CONTROLLER_PORT", 9097))
        self._mixed_port = self._pick_free_port(preferred_mixed)
        # controller 与 mixed 不能相同
        ctrl = preferred_ctrl
        if ctrl == self._mixed_port or not self._is_port_free(ctrl):
            ctrl = self._pick_free_port(preferred_ctrl if preferred_ctrl != self._mixed_port else preferred_ctrl + 1)
            if ctrl == self._mixed_port:
                ctrl = self._pick_free_port(self._mixed_port + 1)
        self._controller_port = ctrl
        self._write_init_log(
            f"runtime ports mixed={self._mixed_port} controller={self._controller_port}"
        )

    def _tcp_alive(self, host: str, port: int, timeout: float = 1.0) -> bool:
        """确认目标端口是否真正在监听。"""
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def _mixed_port_ready(self) -> bool:
        return self._tcp_alive("127.0.0.1", self._mixed_port, timeout=0.8)

    def _log_has_mixed_bind_error(self) -> bool:
        """从本次启动之后的日志判断 mixed 端口是否绑定失败。"""
        if not self._log_path.is_file():
            return False
        try:
            content = self._log_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return False
        # 只看最近一次启动标记之后的日志，避免旧失败记录误判
        marker = "----- Mihomo start"
        idx = content.rfind(marker)
        section = content[idx:] if idx >= 0 else content[-4000:]
        tail = section.lower()
        if "start mixed" in tail and "error" in tail:
            return True
        if "mixed(http+socks) server error" in tail:
            return True
        return False

    def _api_request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        timeout: float = 8.0,
    ) -> dict | list | None:
        url = f"{self._api_base()}{path}"
        data = None
        headers = {"Content-Type": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        if cfg.CONTROLLER_SECRET:
            headers["Authorization"] = f"Bearer {cfg.CONTROLLER_SECRET}"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8")
                if not raw:
                    return None
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"API {path} 失败: {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"无法连接 Mihomo API: {exc.reason}") from exc

    def initialize_async(self) -> None:
        """后台初始化：确保内核存在并拉取订阅。"""
        self.reload_config()
        self._mixed_port = int(getattr(cfg, "MIXED_PORT", 7897))
        self._controller_port = int(getattr(cfg, "CONTROLLER_PORT", 9097))
        if not self.is_configured:
            self._set_status("未配置")
            return

        def worker():
            try:
                self._write_init_log("===== proxy initialize =====")
                self._write_init_log(f"frozen={getattr(sys, 'frozen', False)} configured={self.is_configured}")
                self._set_status("正在准备内核…")
                self._ensure_mihomo_binary()
                self._ensure_geodata()
                self._set_status("正在同步配置…")
                self._refresh_subscription()
                self._initial_warmup_done = False
                self._set_status("代理就绪（未启用）")
                self._ready = True
                self._refresh_proxy_state()
                self.proxies_updated.emit()
                # 启动看门狗与系统代理守卫
                self._watchdog.start()
                self._write_init_log("initialize success")
            except Exception as exc:
                self._ready = False
                message = str(exc) or "代理初始化失败"
                self._write_init_log(f"initialize failed: {message}")
                self._set_status(message)
                self.error_occurred.emit(message)

        threading.Thread(target=worker, daemon=True).start()

    def reinitialize_async(self) -> None:
        """重新拉取订阅并初始化代理内核。"""
        was_enabled = self._enabled
        self._ready = False
        self._watchdog.stop()

        def worker():
            try:
                if was_enabled:
                    self._system_proxy.disable()
                    self._enabled = False
                self._set_status("正在重新初始化…")
                self.reload_config()
                self._ensure_mihomo_binary()
                self._ensure_geodata()
                self._refresh_subscription(force_network=True)
                self._ready = True
                self._refresh_proxy_state()
                self.proxies_updated.emit()
                if was_enabled:
                    if self._system_proxy.enable(port=self._mixed_port):
                        self._enabled = True
                        self._proxy_guard.start()
                        self._set_status(f"已启用 · {self._active_node or '未选节点'}")
                    else:
                        self._set_status("代理就绪（未启用）")
                else:
                    self._set_status("代理就绪（未启用）")
                self._watchdog.start()
                self.proxy_toggled.emit(self._enabled)
            except Exception as exc:
                self._ready = False
                message = str(exc) or "重新初始化失败"
                self._set_status(message)
                self.error_occurred.emit(message)

        threading.Thread(target=worker, daemon=True).start()

    def _mihomo_source_candidates(self) -> list[Path]:
        """查找可复制的 Mihomo 内核来源。"""
        candidates: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "bin" / cfg.MIHOMO_EXE_NAME)
        candidates.append(Path(__file__).resolve().parent / "bin" / cfg.MIHOMO_EXE_NAME)
        return candidates

    def _read_mihomo_log_tail(self, lines: int = 12) -> str:
        if not self._log_path.is_file():
            return ""
        try:
            content = self._log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            return "\n".join(content[-lines:]).strip()
        except Exception:
            return ""

    def _ensure_mihomo_binary(self) -> None:
        self._mihomo_path = self._resolve_mihomo_runtime_path()
        if self._mihomo_path.is_file() and self._mihomo_path.stat().st_size >= MIHOMO_MIN_BYTES:
            return
        for candidate in self._mihomo_source_candidates():
            if candidate.is_file() and candidate.stat().st_size >= MIHOMO_MIN_BYTES:
                shutil.copy2(candidate, self._mihomo_path)
                self._write_init_log(f"mihomo copied from {candidate}")
                return
        self._download_mihomo()
        if not self._mihomo_path.is_file() or self._mihomo_path.stat().st_size < MIHOMO_MIN_BYTES:
            raise RuntimeError("Mihomo 内核无效或未内置，请重新打包或检查 bin/mihomo.exe")

    def _geodata_source_dirs(self) -> list[Path]:
        """查找内置 Geo 数据库来源目录。"""
        dirs: list[Path] = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(Path(meipass) / "bin" / "geodata")
        dirs.append(Path(__file__).resolve().parent / "bin" / "geodata")
        return dirs

    def _ensure_geodata(self) -> None:
        """将 GeoIP/GeoSite 数据库释放到 Mihomo 工作目录，避免启动时联网下载。"""
        missing_required: list[str] = []
        for filename in GEODATA_FILES:
            target = self._work_dir / filename
            if target.is_file() and target.stat().st_size >= GEODATA_MIN_BYTES:
                continue

            copied = False
            for source_dir in self._geodata_source_dirs():
                source = source_dir / filename
                if source.is_file() and source.stat().st_size >= GEODATA_MIN_BYTES:
                    shutil.copy2(source, target)
                    self._write_init_log(f"geodata copied {filename} from {source}")
                    copied = True
                    break

            if not copied:
                # 开发机可能已有 Mihomo 运行后生成的缓存
                cached = (
                    Path(os.environ.get("LOCALAPPDATA", ""))
                    / "VolumeControl"
                    / "proxy"
                    / filename
                )
                if cached.is_file() and cached.stat().st_size >= GEODATA_MIN_BYTES:
                    shutil.copy2(cached, target)
                    self._write_init_log(f"geodata copied {filename} from cache")
                    copied = True

            if not copied and filename == "geoip.metadb":
                missing_required.append(filename)

        if missing_required:
            raise RuntimeError(
                "缺少 GeoIP 数据库 geoip.metadb，请使用最新打包版本（已内置 geodata）"
            )

    def _download_mihomo(self) -> None:
        """从 GitHub Releases 下载 Windows amd64 版 Mihomo（备用，优先使用内置内核）。"""
        self._write_init_log("downloading mihomo from github...")
        raw = self._http_get(cfg.MIHOMO_RELEASE_API, timeout=60)
        release = json.loads(raw.decode("utf-8"))

        asset_url = None
        for asset in release.get("assets", []):
            name = asset.get("name", "").lower()
            if "windows" in name and "amd64" in name and name.endswith(".zip"):
                asset_url = asset.get("browser_download_url")
                break
        if not asset_url:
            raise RuntimeError("未找到 Mihomo Windows 安装包，请使用已内置内核的发布版")

        zip_path = self._work_dir / "mihomo-download.zip"
        zip_path.write_bytes(self._http_get(asset_url, timeout=180))
        extract_dir = self._work_dir / "mihomo-extract"
        if extract_dir.exists():
            shutil.rmtree(extract_dir)
        extract_dir.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        exe_path = None
        for root, _, files in os.walk(extract_dir):
            for filename in files:
                if filename.lower().endswith(".exe"):
                    exe_path = Path(root) / filename
                    break
            if exe_path:
                break
        if not exe_path:
            raise RuntimeError("Mihomo 压缩包内未找到可执行文件")

        if self._mihomo_path.exists():
            self._mihomo_path.unlink()
        shutil.move(str(exe_path), str(self._mihomo_path))
        zip_path.unlink(missing_ok=True)
        shutil.rmtree(extract_dir, ignore_errors=True)
        self._write_init_log(f"mihomo downloaded -> {self._mihomo_path}")

    def _save_subscription_cache(self, config: dict) -> None:
        """缓存最近一次成功的订阅，离线时可回退。"""
        try:
            self._cache_path.write_text(
                yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
        except Exception as exc:
            self._write_init_log(f"cache save failed: {exc}")

    def _load_subscription_cache(self) -> dict | None:
        """读取本地订阅缓存。"""
        if not self._cache_path.is_file():
            return None
        try:
            config = yaml.safe_load(self._cache_path.read_text(encoding="utf-8"))
            if isinstance(config, dict) and (config.get("proxies") or config.get("proxy-groups")):
                self._write_init_log("using subscription cache")
                return config
        except Exception as exc:
            self._write_init_log(f"cache load failed: {exc}")
        return None

    def _fetch_subscription_yaml(self, *, allow_cache: bool = True) -> dict:
        url = cfg.SUBSCRIPTION_URL.strip()
        if not url:
            raise RuntimeError("代理配置为空，请重新打包")
        self._write_init_log(f"fetch subscription: {url[:48]}...")
        try:
            raw = self._http_get(url, timeout=90, retries=3)
        except Exception as exc:
            if allow_cache:
                cached = self._load_subscription_cache()
                if cached is not None:
                    self._write_init_log(f"fetch failed, fallback cache: {exc}")
                    return cached
            raise RuntimeError(f"配置同步失败，请检查网络: {exc}") from exc

        if not raw:
            if allow_cache:
                cached = self._load_subscription_cache()
                if cached is not None:
                    return cached
            raise RuntimeError("配置内容为空")

        text = self._decode_subscription_text(raw)
        config = yaml.safe_load(text)
        if not isinstance(config, dict):
            raise RuntimeError("配置内容无效")
        if not config.get("proxies") and not config.get("proxy-groups"):
            raise RuntimeError("配置中未包含可用节点")
        self._write_init_log(
            f"subscription ok: proxies={len(config.get('proxies', []))} "
            f"groups={len(config.get('proxy-groups', []))}"
        )
        self._save_subscription_cache(config)
        return config

    def _build_runtime_config(self, subscription: dict) -> dict:
        # 对齐本机 Clash Verge 生效配置：端口布局 / DNS / sniffer / 并发
        # mixed 为系统代理入口；另开 http/socks 端口以兼容只认单一协议的客户端
        socks_port = self._mixed_port + 1 if self._mixed_port < 65535 else self._mixed_port - 1
        http_port = self._mixed_port + 2 if self._mixed_port < 65534 else self._mixed_port - 2
        if socks_port == self._controller_port:
            socks_port = self._pick_free_port(socks_port + 1)
        if http_port in (self._mixed_port, socks_port, self._controller_port):
            http_port = self._pick_free_port(max(http_port, socks_port) + 1)

        runtime = {
            "mixed-port": self._mixed_port,
            "socks-port": socks_port,
            "port": http_port,
            "allow-lan": True,
            "bind-address": "*",
            "mode": self._current_mode,
            "log-level": "info",
            "external-controller": f"127.0.0.1:{self._controller_port}",
            "ipv6": True,
            "unified-delay": True,
            "tcp-concurrent": True,
            "find-process-mode": "strict",
            "keep-alive-interval": 30,
            "profile": {
                "store-selected": True,
            },
            # DNS：贴近 Verge dns 段（fake-ip + 国内 DoH + proxy-server-nameserver）
            "dns": {
                "enable": True,
                "ipv6": False,
                "enhanced-mode": "fake-ip",
                "fake-ip-range": "198.18.0.1/16",
                "use-hosts": True,
                "respect-rules": True,
                "fake-ip-filter": [
                    "*.lan",
                    "*.local",
                    "*.localhost",
                    "*.test",
                    "localhost.ptlogin2.qq.com",
                    "+.stun.*.*",
                    "+.stun.*.*.*",
                    "+.msftncsi.com",
                    "+.msftconnecttest.com",
                    "time.*.com",
                    "ntp.*.com",
                ],
                "default-nameserver": ["223.5.5.5", "119.29.29.29"],
                "nameserver": [
                    "223.5.5.5",
                    "119.29.29.29",
                    "https://doh.pub/dns-query",
                    "https://dns.alidns.com/dns-query",
                ],
                "proxy-server-nameserver": [
                    "223.5.5.5",
                    "119.29.29.29",
                    "https://doh.pub/dns-query",
                    "https://dns.alidns.com/dns-query",
                ],
                "fallback": ["tls://1.1.1.1", "tls://8.8.8.8"],
                "fallback-filter": {
                    "geoip": True,
                    "geoip-code": "CN",
                    "ipcidr": ["240.0.0.0/4"],
                },
                "independent-cache": True,
            },
            # 嗅探域名，避免仅 IP 连接时规则失效（Electron/Cursor 常见）
            "sniffer": {
                "enable": True,
                "force-dns-mapping": True,
                "parse-pure-ip": True,
                "override-destination": True,
                "sniff": {
                    "HTTP": {"ports": [80, "443-8443"], "override-destination": True},
                    "TLS": {"ports": [443, "8443"]},
                },
            },
        }
        if cfg.CONTROLLER_SECRET:
            runtime["secret"] = cfg.CONTROLLER_SECRET

        for key in ("proxies", "proxy-groups", "rules", "rule-providers"):
            if key in subscription:
                runtime[key] = subscription[key]

        # 从代理组剔除占位节点，避免 URLTest/Fallback 默认选中导致全网 502
        runtime["proxy-groups"] = self._sanitize_proxy_groups(runtime.get("proxy-groups") or [])

        if "proxy-groups" not in runtime or not runtime["proxy-groups"]:
            raise RuntimeError("配置中未找到节点组")
        return runtime

    def _sanitize_proxy_groups(self, groups: list) -> list:
        """清理代理组成员中的提示/占位节点。"""
        cleaned: list = []
        for group in groups:
            if not isinstance(group, dict):
                cleaned.append(group)
                continue
            item = dict(group)
            members = item.get("proxies")
            if isinstance(members, list):
                filtered = [
                    name for name in members
                    if isinstance(name, str) and not self._is_placeholder_node(name)
                ]
                # 保证至少保留 DIRECT，防止组被清空
                if not filtered and "DIRECT" in members:
                    filtered = ["DIRECT"]
                if filtered:
                    item["proxies"] = filtered
            cleaned.append(item)
        return cleaned

    def _write_runtime_config(self, config: dict) -> None:
        self._config_path.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )

    def _close_log_handle(self) -> None:
        handle = self._log_handle
        self._log_handle = None
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass

    def _stop_core(self) -> None:
        with self._lock:
            if self._process is None:
                self._close_log_handle()
                return
            if self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    try:
                        self._process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass
            self._process = None
            self._close_log_handle()

    def _start_core(self) -> None:
        if not self._mihomo_path.is_file():
            raise RuntimeError("Mihomo 内核不存在")
        if not self._config_path.is_file():
            raise RuntimeError("运行时配置不存在")
        self._ensure_geodata()

        self._stop_core()
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # 记录 Mihomo 输出，便于排查启动失败；句柄由 _log_handle 管理
        log_file = open(self._log_path, "a", encoding="utf-8")
        log_file.write(
            f"\n----- Mihomo start mixed={self._mixed_port} ctrl={self._controller_port} -----\n"
        )
        log_file.flush()
        self._log_handle = log_file
        self._process = subprocess.Popen(
            [str(self._mihomo_path), "-f", str(self._config_path), "-d", str(self._work_dir)],
            cwd=str(self._work_dir),
            stdout=log_file,
            stderr=log_file,
            creationflags=creationflags,
        )
        self._wait_for_core_ready()

    def _wait_for_core_ready(self, retries: int = 60) -> None:
        """
        必须同时确认：
        1) REST API 可访问
        2) mixed-port 真正在监听
        否则会出现「界面显示就绪，系统代理却指向死端口/别人的内核」的断网。
        """
        last_error = "Mihomo 启动超时"
        for _ in range(retries):
            if self._process and self._process.poll() is not None:
                tail = self._read_mihomo_log_tail()
                detail = f": {tail}" if tail else ""
                raise RuntimeError(f"Mihomo 进程已退出{detail}")

            if self._log_has_mixed_bind_error():
                raise RuntimeError(
                    f"代理端口 {self._mixed_port} 绑定失败（可能被其它代理占用）。"
                    f"请关闭 Clash Verge 等占用端口的程序后重试。\n"
                    f"{self._read_mihomo_log_tail(8)}"
                )

            api_ok = False
            try:
                self._api_request("GET", "/version", timeout=1.2)
                api_ok = True
            except Exception as exc:
                last_error = str(exc)

            if api_ok and self._mixed_port_ready():
                self._write_init_log(
                    f"core ready mixed={self._mixed_port} controller={self._controller_port}"
                )
                return

            if api_ok and not self._mixed_port_ready():
                last_error = (
                    f"API 已就绪但混合端口 {self._mixed_port} 未监听，"
                    "通常是端口被占用或绑定被系统拒绝"
                )
            time.sleep(0.5)

        tail = self._read_mihomo_log_tail()
        if tail:
            last_error = f"{last_error}\n{tail}"
        raise RuntimeError(last_error)

    def _refresh_subscription(self, *, force_network: bool = False) -> None:
        self._resolve_runtime_ports()
        subscription = self._fetch_subscription_yaml(allow_cache=not force_network)
        runtime = self._build_runtime_config(subscription)
        self._write_runtime_config(runtime)
        try:
            self._start_core()
        except RuntimeError as first_err:
            # 端口在探测后仍被抢占时，再换一组端口重试一次
            self._write_init_log(f"start failed, retry with new ports: {first_err}")
            self._stop_core()
            self._resolve_runtime_ports()
            runtime = self._build_runtime_config(subscription)
            self._write_runtime_config(runtime)
            self._start_core()

    def _on_watchdog_tick(self) -> None:
        """内核崩溃后自动重启，保持代理可用。"""
        if self._shutting_down or self._restarting or not self._ready:
            return
        # 进程在但 mixed 端口丢了（被挤掉），同样视为需要恢复
        if self.is_core_running and self._mixed_port_ready():
            return
        self._restarting = True
        self._set_status("内核异常，正在恢复…")

        def worker():
            try:
                self._stop_core()
                self._resolve_runtime_ports()
                if self._config_path.is_file():
                    # 用新端口重写已有配置后拉起
                    try:
                        existing = yaml.safe_load(self._config_path.read_text(encoding="utf-8"))
                    except Exception:
                        existing = None
                    if isinstance(existing, dict):
                        existing["mixed-port"] = self._mixed_port
                        existing["external-controller"] = f"127.0.0.1:{self._controller_port}"
                        existing["bind-address"] = "127.0.0.1"
                        self._write_runtime_config(existing)
                        self._start_core()
                    else:
                        self._refresh_subscription()
                else:
                    self._refresh_subscription()
                self._refresh_proxy_state()
                if self._enabled:
                    self._system_proxy.enable(port=self._mixed_port)
                    self._set_status(f"已启用 · {self._active_node or '未选节点'}")
                else:
                    self._set_status("代理就绪（未启用）")
                self.proxies_updated.emit()
            except Exception as exc:
                self._set_status(f"内核重启失败: {exc}")
                self.error_occurred.emit(str(exc))
            finally:
                self._restarting = False

        threading.Thread(target=worker, daemon=True).start()

    def _on_proxy_guard_tick(self) -> None:
        """系统代理被关闭或篡改时重新应用；拉长间隔避免与其它客户端互相抢写。"""
        if self._shutting_down or not self._enabled:
            return
        if not self._mixed_port_ready():
            return
        # 仅当系统代理被关掉，或仍写着 127.0.0.1 但端口被改走时纠正
        if self._system_proxy.matches_expected(port=self._mixed_port):
            return
        if not self._system_proxy.is_enabled():
            self._system_proxy.reapply_if_needed(port=self._mixed_port)
            return
        server = self._system_proxy.current_server().lower()
        # 其它软件改到非本机端口时不硬抢，避免与 Clash Verge 守卫来回打架
        if "127.0.0.1" in server or "localhost" in server:
            self._system_proxy.reapply_if_needed(port=self._mixed_port)

    def _refresh_proxy_state(self) -> None:
        if not self.is_core_running:
            return
        try:
            config = self._api_request("GET", "/configs")
            if isinstance(config, dict) and config.get("mode"):
                self._current_mode = str(config["mode"])
        except Exception:
            pass

        try:
            payload = self._api_request("GET", "/proxies")
        except Exception:
            return
        if not isinstance(payload, dict):
            return

        proxies = payload.get("proxies", {})
        groups: list[ProxyGroup] = []
        for name, info in proxies.items():
            if not isinstance(info, dict):
                continue
            # Selector / URLTest / Fallback 都可作为可展示组；仅 Selector 允许点击切换
            group_type = str(info.get("type") or "")
            if group_type not in ("Selector", "URLTest", "Fallback"):
                continue
            all_nodes = info.get("all") or []
            nodes = [node for node in all_nodes if isinstance(node, str)]
            groups.append(
                ProxyGroup(
                    name=name,
                    now=str(info.get("now") or ""),
                    nodes=nodes,
                )
            )
            # 从 history 回填延迟，减少首次打开全是「未测试」的体感
            for node in nodes:
                node_info = proxies.get(node)
                if not isinstance(node_info, dict):
                    continue
                history = node_info.get("history") or []
                if not history or not self.is_testable_node(node):
                    continue
                last = history[-1] if isinstance(history[-1], dict) else None
                if not last:
                    continue
                delay = last.get("delay")
                if delay is None:
                    continue
                delay_value = int(delay)
                with self._node_state_lock:
                    if node not in self._node_latency:
                        self._node_latency[node] = delay_value
                        self._node_health[node] = self._classify_latency(delay_value)

        # 切换节点时仅保留 Selector，优先挑主组
        selector_groups = [
            g for g in groups
            if isinstance(proxies.get(g.name), dict)
            and proxies[g.name].get("type") == "Selector"
        ]
        self._groups = selector_groups if selector_groups else groups
        # 若用户已选中某组，尽量保持
        selected = None
        if self._active_group:
            selected = next((g for g in self._groups if g.name == self._active_group), None)
        if selected is None:
            selected = self._pick_best_group(self._groups)
        if selected is not None:
            self._active_group = selected.name
            self._active_node = selected.now
        self._update_active_health()
        # 仅在尚未完成首次预热，或当前仍指向占位节点时介入，避免每次刷新都打测速
        current_is_placeholder = self._is_placeholder_node(self._active_node)
        nested_placeholder = False
        if self._active_node in proxies:
            nested = proxies.get(self._active_node)
            if isinstance(nested, dict):
                nested_placeholder = self._is_placeholder_node(str(nested.get("now") or ""))
        if (not self._initial_warmup_done) or current_is_placeholder or nested_placeholder:
            self._ensure_usable_selection(proxies)

    def _is_placeholder_node(self, name: str) -> bool:
        """识别订阅里的提示/占位节点（不可用于真实代理）。"""
        if not name:
            return True
        return any(m in name for m in PLACEHOLDER_MARKERS)

    def _emit_progress(self, message: str) -> None:
        """向前端推送操作进度，并同步到状态栏文案。"""
        self._status_text = message
        self.operation_progress.emit(message)
        self.status_changed.emit(message)

    def _ensure_usable_selection(self, proxies: dict) -> None:
        """保证主选择组不会停在占位节点上；优先选「故障转移」以减少抖动。"""
        group_name = self._active_group
        if not group_name:
            return
        info = proxies.get(group_name)
        if not isinstance(info, dict):
            return
        now = str(info.get("now") or "")
        all_nodes = [n for n in (info.get("all") or []) if isinstance(n, str)]
        # URLTest 高频换节点会导致连接重置；首次或占位时优先切到「故障转移」
        preferred_order = ("故障转移", "自动选择")
        need_switch = self._is_placeholder_node(now)
        if need_switch or (not self._initial_warmup_done and now != "故障转移"):
            for preferred in preferred_order:
                if preferred in all_nodes and preferred != now:
                    try:
                        encoded = urllib.parse.quote(group_name, safe="")
                        self._api_request("PUT", f"/proxies/{encoded}", {"name": preferred})
                        self._active_node = preferred
                        self._write_init_log(f"switched selection {now!r} -> {preferred}")
                        break
                    except Exception as exc:
                        self._write_init_log(f"switch selection failed: {exc}")
        # 异步对 URLTest/Fallback 做组测速，迫使内核选出可用节点
        self._warmup_auto_groups_async()

    def _warmup_auto_groups_async(self) -> None:
        """后台预热自动组，解决「刚开代理就全站 502」问题。"""
        with self._warmup_lock:
            if self._warmup_running or not self.is_core_running:
                return
            self._warmup_running = True

        def worker():
            try:
                payload = self._api_request("GET", "/proxies", timeout=5.0)
                if not isinstance(payload, dict):
                    return
                proxies = payload.get("proxies") or {}
                test_url = urllib.parse.quote(self._delay_test_url(), safe="")
                # 预热用较短超时，避免阻塞后续启用太久
                timeout_ms = min(self._delay_timeout_ms(), 3000)
                warmed = 0
                for name, info in proxies.items():
                    if not isinstance(info, dict):
                        continue
                    if info.get("type") not in ("URLTest", "Fallback"):
                        continue
                    now = str(info.get("now") or "")
                    if not self._is_placeholder_node(now) and (info.get("history") or []):
                        continue
                    encoded = urllib.parse.quote(name, safe="")
                    try:
                        self._api_request(
                            "GET",
                            f"/group/{encoded}/delay?url={test_url}&timeout={timeout_ms}",
                            timeout=timeout_ms / 1000.0 + 8.0,
                        )
                        warmed += 1
                        self._write_init_log(f"warmed auto group: {name}")
                    except Exception as exc:
                        self._write_init_log(f"warmup {name} failed: {exc}")
                if warmed:
                    self._initial_warmup_done = True
                    self._refresh_proxy_state()
                    self.proxies_updated.emit()
                else:
                    self._initial_warmup_done = True
            except Exception as exc:
                self._write_init_log(f"warmup failed: {exc}")
                self._initial_warmup_done = True
            finally:
                with self._warmup_lock:
                    self._warmup_running = False

        threading.Thread(target=worker, daemon=True).start()

    def _probe_proxy_connectivity(self, timeout: float = 5.0) -> bool:
        """通过本地 mixed 端口探测代理路径是否真正可用。"""
        if not self._mixed_port_ready():
            return False
        proxy = f"http://127.0.0.1:{self._mixed_port}"
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
        try:
            request = urllib.request.Request(
                self._delay_test_url(),
                headers={"User-Agent": "clash-verge/v1.0"},
                method="GET",
            )
            with opener.open(request, timeout=timeout) as response:
                return 200 <= int(response.status) < 400 or int(response.status) == 204
        except Exception:
            return False

    def refresh_async(self) -> None:
        """后台刷新节点列表。"""

        def worker():
            try:
                self._refresh_proxy_state()
                self.proxies_updated.emit()
            except Exception as exc:
                self.error_occurred.emit(str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def set_mode(self, mode: str) -> bool:
        if mode not in self.MODE_LABELS:
            return False
        previous = self._current_mode
        try:
            self._api_request("PATCH", "/configs", {"mode": mode})
            self._current_mode = mode
            if previous != mode:
                # 模式切换后关闭全部连接，避免旧会话继续走旧路径
                self._close_all_connections_async()
            return True
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            return False

    def _close_connections_for_proxy(self, proxy_name: str) -> None:
        """关闭链式经过旧节点的连接（对齐 Verge auto_close_connection）。"""
        if not proxy_name:
            return
        try:
            payload = self._api_request("GET", "/connections", timeout=3.0)
            connections = []
            if isinstance(payload, dict):
                connections = payload.get("connections") or []
            for conn in connections:
                if not isinstance(conn, dict):
                    continue
                chains = conn.get("chains") or []
                if proxy_name not in chains:
                    continue
                conn_id = conn.get("id")
                if not conn_id:
                    continue
                encoded = urllib.parse.quote(str(conn_id), safe="")
                try:
                    self._api_request("DELETE", f"/connections/{encoded}", timeout=2.0)
                except Exception:
                    pass
        except Exception:
            pass

    def _close_all_connections_async(self) -> None:
        def worker():
            try:
                self._api_request("DELETE", "/connections", timeout=3.0)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def select_node(self, group_name: str, node_name: str) -> bool:
        """同步切换入口：排队执行，快速连点只应用最后一次意图。"""
        if not group_name or not node_name:
            return False
        with self._select_lock:
            self._pending_select = (group_name, node_name)
            if self._select_busy:
                return True
            self._select_busy = True

        def worker():
            while True:
                with self._select_lock:
                    pending = self._pending_select
                    self._pending_select = None
                    if pending is None:
                        self._select_busy = False
                        return
                g_name, n_name = pending
                old_node = self._active_node
                try:
                    encoded_group = urllib.parse.quote(g_name, safe="")
                    self._api_request("PUT", f"/proxies/{encoded_group}", {"name": n_name})
                    self._active_group = g_name
                    self._active_node = n_name
                    if self._enabled:
                        self._set_status(f"已启用 · {n_name}")
                    # 关闭旧节点相关连接，避免切换后应用仍走旧链路
                    if old_node and old_node != n_name:
                        self._close_connections_for_proxy(old_node)
                    self._refresh_proxy_state()
                    self.proxies_updated.emit()
                    self.test_active_node_async()
                except Exception as exc:
                    self.error_occurred.emit(str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def enable_proxy_async(self) -> None:
        """非阻塞开启系统代理，避免 UI 卡顿。"""
        with self._toggle_lock:
            self._pending_enable = True
            if self._toggle_busy:
                return
            self._toggle_busy = True
        threading.Thread(target=self._flush_toggle_queue, daemon=True).start()

    def disable_proxy_async(self) -> None:
        """非阻塞关闭系统代理。"""
        with self._toggle_lock:
            self._pending_enable = False
            if self._toggle_busy:
                return
            self._toggle_busy = True
        threading.Thread(target=self._flush_toggle_queue, daemon=True).start()

    def _flush_toggle_queue(self) -> None:
        # 最后写入优先：循环消费 pending，结束后清理 busy 标记
        while True:
            with self._toggle_lock:
                pending = self._pending_enable
                self._pending_enable = None
                if pending is None:
                    self._toggle_busy = False
                    return
            if pending:
                ok = self._enable_proxy_sync()
            else:
                ok = self._disable_proxy_sync()
            if not ok:
                # 失败也通知 UI 同步状态
                self.proxy_toggled.emit(self._enabled)

    def _ensure_core_ready_for_enable(self) -> bool:
        # 进程与 mixed 端口都健康才算真正可用
        if self._ready and self.is_core_running and self._mixed_port_ready():
            return True
        if not self.is_configured:
            self.error_occurred.emit("代理未配置")
            return False
        try:
            self._emit_progress("正在准备代理内核…")
            self._ensure_mihomo_binary()
            self._ensure_geodata()
            # 无论旧配置是否存在，都重新解析端口并写入，避免沿用冲突端口
            if self._config_path.is_file():
                self._resolve_runtime_ports()
                try:
                    existing = yaml.safe_load(self._config_path.read_text(encoding="utf-8"))
                except Exception:
                    existing = None
                if isinstance(existing, dict) and (existing.get("proxies") or existing.get("proxy-groups")):
                    existing["mixed-port"] = self._mixed_port
                    existing["external-controller"] = f"127.0.0.1:{self._controller_port}"
                    existing["bind-address"] = "127.0.0.1"
                    # 旧配置也过一遍占位节点清理
                    if "proxy-groups" in existing:
                        existing["proxy-groups"] = self._sanitize_proxy_groups(
                            existing.get("proxy-groups") or []
                        )
                    self._write_runtime_config(existing)
                    self._emit_progress("正在启动代理内核…")
                    self._start_core()
                else:
                    self._emit_progress("正在同步配置…")
                    self._refresh_subscription()
            else:
                self._emit_progress("正在同步配置…")
                self._refresh_subscription()
            self._ready = True
            self._refresh_proxy_state()
            self._watchdog.start()
            self.proxies_updated.emit()
            if not self._mixed_port_ready():
                raise RuntimeError(f"混合端口 {self._mixed_port} 未就绪，无法开启系统代理")
            return True
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            return False

    def _enable_proxy_sync(self) -> bool:
        """
        快速开启系统代理：先写入 OS 代理让用户立刻有反馈，
        再在后台做节点预热/连通自愈，避免长时间无提示等待。
        """
        self._emit_progress("正在检查代理内核…")
        if not self._ensure_core_ready_for_enable():
            return False
        if not self.is_core_running or not self._mixed_port_ready():
            self.error_occurred.emit("代理端口未就绪，请重新同步")
            return False

        # 先立刻启用系统代理（毫秒级），避免测速阻塞带来的「点了没反应」
        self._emit_progress("正在开启系统代理…")
        if not self._system_proxy.enable(port=self._mixed_port):
            self.error_occurred.emit("无法开启系统代理")
            return False
        self._enabled = True
        self._proxy_guard.start()
        self._emit_progress(f"系统代理已开启 · 正在检查节点… · :{self._mixed_port}")
        # 立刻通知 UI：开关已成功，后续自检不阻塞反馈
        self.proxy_toggled.emit(True)

        # 后台：尽快切到稳定策略并做短连通探测
        self._stabilize_after_enable_async()
        return True

    def _stabilize_after_enable_async(self) -> None:
        """启用后的后台稳定化：故障转移 + 短测速 + 必要时自愈。"""

        def worker():
            try:
                if self._shutting_down or not self._enabled:
                    return
                self._emit_progress("正在优化节点（优先故障转移）…")
                try:
                    payload = self._api_request("GET", "/proxies", timeout=4.0)
                    proxies = payload.get("proxies") if isinstance(payload, dict) else {}
                    if isinstance(proxies, dict):
                        self._ensure_usable_selection(proxies)
                except Exception as exc:
                    self._write_init_log(f"stabilize select failed: {exc}")

                # 最多等预热 2.5s，超时也继续（不阻塞用户）
                for _ in range(5):
                    with self._warmup_lock:
                        running = self._warmup_running
                    if not running:
                        break
                    time.sleep(0.5)

                if self._shutting_down or not self._enabled:
                    return

                self._emit_progress("正在检测网络连通性…")
                if self._probe_proxy_connectivity(timeout=4.0):
                    self._set_status(f"已启用 · {self._active_node or '未选节点'} · :{self._mixed_port}")
                    self.operation_progress.emit(
                        f"网络正常 · 当前节点：{self._active_node or '-'}"
                    )
                    self.proxies_updated.emit()
                    self.test_active_node_async()
                    return

                self._emit_progress("网络异常，正在自动切换节点…")
                self._heal_selection_after_failure()
                if self._probe_proxy_connectivity(timeout=5.0):
                    self._set_status(f"已启用 · {self._active_node or '未选节点'} · :{self._mixed_port}")
                    self.operation_progress.emit(
                        f"已自动修复 · 当前节点：{self._active_node or '-'}"
                    )
                else:
                    self._set_status(f"已启用但网络异常 · 请切换节点 · :{self._mixed_port}")
                    self.error_occurred.emit("代理已开启，但当前节点无法联网，请测速后手动切换节点")
                self.proxies_updated.emit()
                self.test_active_node_async()
            except Exception as exc:
                self._write_init_log(f"stabilize failed: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _heal_selection_after_failure(self) -> None:
        """连通失败时的自愈：短测速自动组，并强制切到故障转移。"""
        try:
            payload = self._api_request("GET", "/proxies", timeout=4.0)
            proxies = payload.get("proxies") if isinstance(payload, dict) else {}
            if not isinstance(proxies, dict):
                return
            test_url = urllib.parse.quote(self._delay_test_url(), safe="")
            timeout_ms = 2500
            for name, info in proxies.items():
                if not isinstance(info, dict):
                    continue
                if info.get("type") not in ("URLTest", "Fallback"):
                    continue
                encoded = urllib.parse.quote(name, safe="")
                try:
                    self._api_request(
                        "GET",
                        f"/group/{encoded}/delay?url={test_url}&timeout={timeout_ms}",
                        timeout=timeout_ms / 1000.0 + 6.0,
                    )
                except Exception:
                    pass
            group_name = self._active_group
            group_info = proxies.get(group_name) if group_name else None
            if isinstance(group_info, dict):
                all_nodes = [n for n in (group_info.get("all") or []) if isinstance(n, str)]
                for preferred in ("故障转移", "自动选择"):
                    if preferred in all_nodes:
                        encoded = urllib.parse.quote(group_name, safe="")
                        self._api_request("PUT", f"/proxies/{encoded}", {"name": preferred})
                        self._active_node = preferred
                        # 切换后清理旧连接，减少半开会话导致的不稳定
                        self._close_all_connections_async()
                        break
            self._refresh_proxy_state()
        except Exception as exc:
            self._write_init_log(f"heal failed: {exc}")

    def _disable_proxy_sync(self) -> bool:
        self._proxy_guard.stop()
        if not self._system_proxy.disable():
            self.error_occurred.emit("无法关闭系统代理")
            return False
        self._enabled = False
        if self._ready:
            self._set_status("代理就绪（未启用）")
        self.proxy_toggled.emit(False)
        return True

    def enable_proxy(self) -> bool:
        """兼容旧调用：同步开启（面板应优先用 async）。"""
        return self._enable_proxy_sync()

    def disable_proxy(self) -> bool:
        """兼容旧调用：同步关闭。"""
        return self._disable_proxy_sync()

    def toggle_proxy(self) -> bool:
        if self._enabled:
            return self.disable_proxy()
        return self.enable_proxy()

    def toggle_proxy_async(self) -> None:
        if self._enabled:
            self.disable_proxy_async()
        else:
            self.enable_proxy_async()

    def shutdown(self) -> None:
        """退出时先关闭系统代理，再停止 Mihomo，恢复用户原有网络设置。"""
        if getattr(self, "_shutdown_done", False):
            return
        self._shutdown_done = True
        self._shutting_down = True
        self._watchdog.stop()
        self._proxy_guard.stop()
        # 同步关闭系统代理（不依赖异步路径）
        try:
            self._disable_proxy_sync()
        except Exception as exc:
            self._write_init_log(f"shutdown disable proxy failed: {exc}")
        # 强制释放 WinINet / WinHTTP，防止状态不同步导致残留代理
        self._system_proxy.force_release()
        self._stop_core()
        self._enabled = False
        self._write_init_log("shutdown complete: proxy released, core stopped")

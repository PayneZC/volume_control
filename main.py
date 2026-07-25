"""
音量控制主程序：单实例、托盘与界面入口。

单实例策略（防「提示已启动但托盘无图标」）：
1. Windows 命名互斥量：进程异常退出后由内核自动释放，避免僵尸锁
2. 可选锁文件仅作辅助；校验失败（PID 不存在 / 非本程序）时自动清掉
3. QLocalServer：二次启动时唤醒已有实例并重建托盘，而不是只弹提示
"""

from __future__ import annotations

import atexit
import ctypes
import os
import sys
import tempfile
from ctypes import wintypes

from PySide6.QtCore import Qt, QTimer, QByteArray
from PySide6.QtGui import QActionGroup, QFont, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
)

from dock_widget import LIGHT_MENU_STYLE, DockWidget
from proxy_manager import ProxyManager
from proxy_panel import ProxyPanelDialog

# 二次启动时发给首实例的唤醒命令
WAKE_COMMAND = b"WAKE\n"
# 命名管道 / 本地套接字名（须唯一）
IPC_SERVER_NAME = "VolumeControlDock_IPC_v1"
# 全局互斥量名
MUTEX_NAME = "Local\\VolumeControlDock_SingleInstance_v1"


def get_icon() -> QIcon:
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    icon_path = os.path.join(base_path, "app.ico")

    if os.path.exists(icon_path):
        return QIcon(icon_path)

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    gradient = QLinearGradient(0, 0, 64, 64)
    gradient.setColorAt(0, Qt.blue)
    gradient.setColorAt(1, Qt.lightGray)
    painter.setBrush(gradient)
    painter.drawRoundedRect(8, 8, 48, 48, 8, 8)

    painter.setPen(Qt.white)
    painter.setFont(QFont("Segoe UI", 16, QFont.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "V")
    painter.end()

    return QIcon(pixmap)


def _apply_app_icon(app: QApplication, icon: QIcon) -> None:
    """设置应用与各窗口图标，保证任务栏/Alt+Tab 显示正确。"""
    app.setWindowIcon(icon)


def apply_window_icon(widget, icon: QIcon | None = None) -> None:
    """为顶层窗口设置与主程序一致的任务栏图标。"""
    widget.setWindowIcon(icon or get_icon())


def _our_process_names() -> set[str]:
    """本程序可能出现的进程名（开发 / 打包）。"""
    names = {"volumecontrol.exe", "volumecontrol", "python.exe", "pythonw.exe"}
    try:
        names.add(os.path.basename(sys.executable).lower())
    except Exception:
        pass
    try:
        names.add(os.path.basename(sys.argv[0]).lower())
    except Exception:
        pass
    return names


def _query_process_image(pid: int) -> str | None:
    """读取进程可执行路径；失败返回 None（含僵尸/无权限 PID）。"""
    if pid <= 0:
        return None
    kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        # 仍存活才认为有效：STILL_ACTIVE = 259
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return None
        if int(exit_code.value) != 259:
            return None

        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        path = buf.value.strip()
        return path or None
    finally:
        kernel32.CloseHandle(handle)


def _pid_is_our_app(pid: int) -> bool:
    """PID 是否对应仍在运行的本应用实例。"""
    image = _query_process_image(pid)
    if not image:
        return False
    base = os.path.basename(image).lower()
    our_names = _our_process_names()
    if base in our_names:
        # 打包名 VolumeControl.exe 直接命中；python 启动时再核对命令行/路径关键字
        if base.startswith("python"):
            lowered = image.lower().replace("\\", "/")
            return "volume_control" in lowered or "volumecontrol" in lowered
        return True
    # 路径中含项目/产品名也算（防重命名场景）
    lowered = image.lower().replace("\\", "/")
    return "volumecontrol" in lowered


class SingleInstance:
    """
    基于命名互斥量的单实例锁。
    进程崩溃时内核回收互斥量；辅以锁文件做跨启动诊断。
    """

    def __init__(self, unique_name: str = "VolumeControlDock"):
        self.unique_name = unique_name
        self.lock_file = os.path.join(tempfile.gettempdir(), f"{unique_name}.lock")
        self._mutex_handle = None
        self._owned = False

    def try_lock(self) -> tuple[bool, str | None]:
        """
        尝试成为唯一实例。
        返回 (成功, 失败原因)：原因仅为 "running"。
        """
        # 1) 清理明显失效的旧锁文件（僵尸 PID / 非本程序）
        self._purge_stale_lock_file()

        # 2) 创建命名互斥量（已存在则表示真有存活实例）
        kernel32 = ctypes.windll.kernel32
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if not handle:
            return False, "无法创建单实例锁"
        already = kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
        self._mutex_handle = handle
        if already:
            # 互斥量还在，但锁文件可能标记了错误 PID —— 仍视为已运行
            kernel32.CloseHandle(handle)
            self._mutex_handle = None
            return False, "running"

        self._owned = True
        self._write_lock_file()
        atexit.register(self.release)
        return True, None

    def _purge_stale_lock_file(self) -> None:
        """删除指向已死亡或不属于本程序的锁文件。"""
        if not os.path.exists(self.lock_file):
            return
        try:
            with open(self.lock_file, "r", encoding="utf-8") as f:
                raw = f.read().strip()
            pid = int(raw)
        except (ValueError, OSError):
            self._remove_lock_file()
            return
        if not _pid_is_our_app(pid):
            self._remove_lock_file()

    def _write_lock_file(self) -> None:
        try:
            with open(self.lock_file, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
        except OSError:
            pass

    def _remove_lock_file(self) -> None:
        try:
            if os.path.exists(self.lock_file):
                os.remove(self.lock_file)
        except OSError:
            pass

    def release(self) -> None:
        if not self._owned and self._mutex_handle is None:
            self._remove_lock_file()
            return
        self._owned = False
        self._remove_lock_file()
        if self._mutex_handle is not None:
            try:
                ctypes.windll.kernel32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
            self._mutex_handle = None


def _try_wake_existing_instance(timeout_ms: int = 800) -> bool:
    """向已运行实例发送唤醒命令；成功返回 True。"""
    socket = QLocalSocket()
    socket.connectToServer(IPC_SERVER_NAME)
    if not socket.waitForConnected(timeout_ms):
        socket.abort()
        return False
    socket.write(QByteArray(WAKE_COMMAND))
    socket.flush()
    socket.waitForBytesWritten(timeout_ms)
    socket.disconnectFromServer()
    if socket.state() != QLocalSocket.UnconnectedState:
        socket.waitForDisconnected(timeout_ms)
    return True


def _force_clear_stale_ipc() -> None:
    """清除异常退出后残留的本地套接字名，避免首实例监听失败。"""
    QLocalServer.removeServer(IPC_SERVER_NAME)


class AppController:
    """持有托盘 / 界面引用，并响应二次启动唤醒。"""

    def __init__(self, app: QApplication, dock: DockWidget, tray: QSystemTrayIcon):
        self.app = app
        self.dock = dock
        self.tray = tray
        self._ipc = QLocalServer(app)
        self._tray_watch = QTimer(app)
        self._tray_watch.setInterval(8000)
        self._tray_watch.timeout.connect(self.ensure_tray_visible)

    def start_ipc(self) -> None:
        _force_clear_stale_ipc()
        self._ipc.newConnection.connect(self._on_ipc_connection)
        if not self._ipc.listen(IPC_SERVER_NAME):
            # 监听失败不阻断主功能，仅影响二次启动唤醒
            pass
        self._tray_watch.start()

    def _on_ipc_connection(self) -> None:
        conn = self._ipc.nextPendingConnection()
        if conn is None:
            return

        def _read():
            data = bytes(conn.readAll()).decode("utf-8", errors="ignore")
            if "WAKE" in data.upper():
                self.wake_ui(show_balloon=True)
            conn.disconnectFromServer()

        conn.readyRead.connect(_read)
        # 部分情况下数据已到，直接读
        if conn.bytesAvailable():
            _read()

    def ensure_tray_visible(self) -> None:
        """explorer 重启或托盘丢失后自动恢复图标。"""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if not self.tray.isVisible():
            self.tray.show()

    def wake_ui(self, show_balloon: bool = False) -> None:
        """唤醒：恢复托盘、展开悬浮条并前置窗口。"""
        self.ensure_tray_visible()
        self.dock.show_dock()
        self.dock.raise_()
        self.dock.activateWindow()
        if show_balloon and self.tray.supportsMessages():
            self.tray.showMessage(
                "音量控制",
                "程序已在运行，已为你重新打开控制面板。",
                QSystemTrayIcon.Information,
                2500,
            )


def main() -> int:
    # Windows 任务栏 AppUserModelID（须在创建窗口前设置）
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "VolumeControl.Dock.1.0"
            )
        except Exception:
            pass

    # 高 DPI 下托盘/悬浮窗更稳定
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    single_instance = SingleInstance("VolumeControlDock")
    locked, lock_reason = single_instance.try_lock()
    if not locked:
        # 二次启动：优先唤醒已有实例（恢复托盘 + 展开面板）
        app = QApplication(sys.argv)
        if lock_reason == "running" and _try_wake_existing_instance():
            return 0
        if lock_reason == "running":
            QMessageBox.warning(
                None,
                "音量控制",
                "检测到程序已在运行，但未能唤醒界面（托盘图标可能丢失）。\n\n"
                "请打开任务管理器，结束所有 VolumeControl.exe 后重新启动。",
            )
            return 1
        QMessageBox.critical(
            None,
            "音量控制",
            f"无法启动程序：\n{lock_reason or '未知错误'}",
        )
        return 1

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("音量控制")
    app.setOrganizationName("VolumeControl")
    QApplication.setStyle("Fusion")

    app_icon = get_icon()
    _apply_app_icon(app, app_icon)

    try:
        dock = DockWidget()
        apply_window_icon(dock, app_icon)
        dock.show()
        dock.set_position()
    except Exception as exc:
        single_instance.release()
        QMessageBox.critical(None, "音量控制", f"界面初始化失败：\n{exc}")
        return 1

    if not QSystemTrayIcon.isSystemTrayAvailable():
        # 托盘暂时不可用时仍允许跑，并轮询恢复（部分机器启动早期托盘未就绪）
        pass

    tray_icon = QSystemTrayIcon(app)
    tray_icon.setIcon(app_icon)
    tray_icon.setToolTip("音量控制")

    controller = AppController(app, dock, tray_icon)

    proxy_manager = ProxyManager(app)
    # 进程正常退出时兜底释放代理（与 cleanup_all 幂等）
    atexit.register(proxy_manager.shutdown)
    proxy_panel = None

    def get_proxy_panel():
        nonlocal proxy_panel
        if proxy_panel is None:
            proxy_panel = ProxyPanelDialog(proxy_manager)
            apply_window_icon(proxy_panel, app_icon)
            proxy_panel.proxy_display_changed.connect(dock.update_proxy_display)
        return proxy_panel

    def open_proxy_panel():
        panel = get_proxy_panel()
        panel.show()
        panel.raise_()
        panel.activateWindow()

    dock.set_proxy_manager(proxy_manager)
    dock.proxy_panel_requested.connect(open_proxy_panel)

    def update_tray_tooltip():
        base = "音量控制"
        if proxy_manager.is_configured:
            base += f"\n代理: {proxy_manager.status_text}"
        tray_icon.setToolTip(base)

    def on_proxy_state_changed():
        update_tray_tooltip()
        dock.update_proxy_display()

    proxy_manager.status_changed.connect(on_proxy_state_changed, Qt.ConnectionType.QueuedConnection)
    proxy_manager.proxies_updated.connect(on_proxy_state_changed, Qt.ConnectionType.QueuedConnection)
    proxy_manager.node_health_changed.connect(on_proxy_state_changed, Qt.ConnectionType.QueuedConnection)
    proxy_manager.latency_updated.connect(on_proxy_state_changed, Qt.ConnectionType.QueuedConnection)
    proxy_manager.proxy_toggled.connect(on_proxy_state_changed, Qt.ConnectionType.QueuedConnection)
    proxy_manager.error_occurred.connect(
        lambda msg: tray_icon.showMessage("代理", msg, QSystemTrayIcon.Warning, 4000),
        Qt.ConnectionType.QueuedConnection,
    )
    proxy_manager.initialize_async()

    menu = QMenu()
    menu.setStyleSheet(LIGHT_MENU_STYLE)

    show_action = menu.addAction("显示控制面板")
    show_action.triggered.connect(dock.show_dock)

    hide_action = menu.addAction("隐藏控制面板")
    hide_action.triggered.connect(dock.hide_dock)

    menu.addSeparator()

    proxy_panel_action = menu.addAction("代理控制…")
    proxy_panel_action.triggered.connect(open_proxy_panel)

    toggle_proxy_action = menu.addAction("启用系统代理")

    def refresh_toggle_proxy_action():
        if proxy_manager.is_proxy_enabled:
            toggle_proxy_action.setText("关闭系统代理")
        else:
            toggle_proxy_action.setText("启用系统代理")
        toggle_proxy_action.setEnabled(proxy_manager.is_configured)

    def on_tray_toggle_proxy():
        proxy_manager.toggle_proxy_async()

    toggle_proxy_action.triggered.connect(on_tray_toggle_proxy)
    proxy_manager.proxy_toggled.connect(
        lambda _=None: refresh_toggle_proxy_action(),
        Qt.ConnectionType.QueuedConnection,
    )
    proxy_manager.status_changed.connect(
        lambda _=None: refresh_toggle_proxy_action(),
        Qt.ConnectionType.QueuedConnection,
    )
    refresh_toggle_proxy_action()

    menu.addSeparator()

    device_menu = menu.addMenu("输出设备")
    device_menu.setStyleSheet(LIGHT_MENU_STYLE)

    def refresh_device_menu():
        device_menu.clear()
        devices = dock.volume_manager.get_output_devices()
        if not devices:
            action = device_menu.addAction("未找到输出设备")
            action.setEnabled(False)
            return
        for device in devices:
            action = device_menu.addAction(device.name)
            action.setCheckable(True)
            action.setChecked(device.is_default)
            action.triggered.connect(
                lambda checked=False, device_id=device.id: dock._switch_device(device_id)
            )

    menu.aboutToShow.connect(refresh_device_menu)
    menu.addSeparator()

    toggle_auto_hide_action = menu.addAction(
        f"自动隐藏: {'开启' if dock.auto_hide_enabled else '关闭'}"
    )

    def toggle_auto_hide():
        dock.set_auto_hide(not dock.auto_hide_enabled)
        toggle_auto_hide_action.setText(
            f"自动隐藏: {'开启' if dock.auto_hide_enabled else '关闭'}"
        )

    toggle_auto_hide_action.triggered.connect(toggle_auto_hide)

    opacity_menu = menu.addMenu("透明度")
    opacity_menu.setStyleSheet(LIGHT_MENU_STYLE)
    opacity_group = QActionGroup(opacity_menu)
    opacity_group.setExclusive(True)

    for opacity in (0.3, 0.5, 0.7, 0.85, 0.9, 1.0):
        action = opacity_menu.addAction(f"{int(opacity * 100)}%")
        action.setCheckable(True)
        action.setData(opacity)
        opacity_group.addAction(action)
        if abs(opacity - dock.opacity) < 0.01:
            action.setChecked(True)

    def on_opacity_changed(action):
        if action is None:
            return
        dock.set_opacity(action.data())

    opacity_group.triggered.connect(on_opacity_changed)

    menu.addSeparator()

    _cleanup_done = {"value": False}

    def cleanup_all() -> None:
        """统一清理：关闭代理、停止内核、释放单实例锁（幂等）。"""
        if _cleanup_done["value"]:
            return
        _cleanup_done["value"] = True
        controller._tray_watch.stop()
        proxy_manager.shutdown()
        dock.shutdown()
        try:
            tray_icon.hide()
            tray_icon.setContextMenu(None)
        except Exception:
            pass
        single_instance.release()

    def shutdown_app():
        """托盘菜单退出：先清理代理再结束进程。"""
        cleanup_all()
        app.exit(0)
        QTimer.singleShot(300, lambda: os._exit(0))

    exit_action = menu.addAction("退出")
    exit_action.triggered.connect(lambda: QTimer.singleShot(0, shutdown_app))

    tray_icon.setContextMenu(menu)
    tray_icon.show()
    # 启动早期托盘有时未就绪，短暂后再确保一次
    QTimer.singleShot(1500, controller.ensure_tray_visible)

    controller.start_ipc()

    app.aboutToQuit.connect(cleanup_all)

    def on_tray_activated(reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            dock.show_dock()

    tray_icon.activated.connect(on_tray_activated)

    def on_close(event):
        dock.hide_dock()
        event.ignore()

    dock.closeEvent = on_close

    return app.exec()


if __name__ == "__main__":
    sys.exit(main() or 0)

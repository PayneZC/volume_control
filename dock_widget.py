import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSlider, QPushButton, QLabel, QMenu,
    QApplication, QGridLayout, QToolButton, QDialog, QLineEdit, QFileDialog,
    QFileIconProvider
)
from PySide6.QtCore import (
    Qt, QPropertyAnimation, QEasingCurve, QTimer, QRect, Signal, QPoint, QSize,
    QFileInfo, QParallelAnimationGroup, QAbstractAnimation
)
from PySide6.QtGui import (
    QMouseEvent, QCursor, QFont, QColor, QPainter, QPainterPath,
    QPen, QFontMetrics, QLinearGradient, QPixmap, QIcon,
)
from volume_manager import VolumeManager
from proxy_manager import NodeHealth


# 主题色（iOS 玻璃风：半透明底 + 细描边，避免实色卡片感）
ACCENT = "#5B7FFF"
ACCENT_HOVER = "#7B97FF"
ACCENT_LIGHT = "rgba(91, 127, 255, 0.14)"
MUTE_COLOR = "#E5484D"
MUTE_LIGHT = "rgba(229, 72, 77, 0.12)"
WARN_COLOR = "#C5840A"
WARN_LIGHT = "rgba(197, 132, 10, 0.14)"
OK_COLOR = "#249E5B"
OK_LIGHT = "rgba(36, 158, 91, 0.14)"
SURFACE = "rgba(255, 255, 255, 0.42)"
BORDER = "rgba(255, 255, 255, 0.55)"
BORDER_SOFT = "rgba(120, 130, 150, 0.22)"
TEXT = "#2D3748"
TEXT_MUTED = "#7A8498"
# 玻璃控件通用底色（按钮 / 滑槽）
GLASS_FILL = "rgba(255, 255, 255, 0.38)"
GLASS_HOVER = "rgba(255, 255, 255, 0.58)"
GLASS_PRESS = "rgba(91, 127, 255, 0.18)"
# 不透明描边 / 控件底（给白底对话框用，避免半透明白边融进背景）
SOLID_BORDER = "#D5DAE3"
SOLID_BORDER_FOCUS = "#5B7FFF"
SOLID_SURFACE = "#EEF0F4"
SOLID_INPUT_BG = "#FFFFFF"

# 弹出菜单样式（托盘、设备列表共用）
LIGHT_MENU_STYLE = f"""
    QMenu {{
        background: #FFFFFF;
        color: {TEXT};
        border: 1px solid {SOLID_BORDER};
        border-radius: 8px;
        padding: 5px;
    }}
    QMenu::item {{
        padding: 7px 28px 7px 12px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background: #EEF2FF;
        color: {ACCENT};
    }}
    QMenu::item:checked {{
        font-weight: 600;
        color: {ACCENT};
    }}
    QMenu::separator {{
        height: 1px;
        background: {SOLID_BORDER};
        margin: 4px 8px;
    }}
"""

# 内置二级工具（图标, 名称, 启动目标）
# 目标既可以是可执行文件（calc.exe），也可以是系统 URI（ms-clock:）
DEFAULT_TOOLS = [
    ("🧮", "计算器", "calc.exe"),
    ("⏰", "闹钟时钟", "ms-clock:"),
    ("📝", "记事本", "notepad.exe"),
    ("✂️", "截图", "ms-screenclip:"),
    ("📊", "任务管理", "taskmgr.exe"),
    ("⚙️", "设置", "ms-settings:"),
]

# 中文星期映射（datetime.weekday(): 周一为 0）
WEEKDAY_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _custom_tools_path() -> Path:
    """自定义工具配置文件路径（与代理配置同在 LOCALAPPDATA 下）。"""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    path = Path(base) / "VolumeControl"
    path.mkdir(parents=True, exist_ok=True)
    return path / "custom_tools.json"


def load_custom_tools() -> list:
    """读取用户自定义工具列表，格式异常时返回空列表。"""
    try:
        with open(_custom_tools_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        # 仅保留字段齐全的条目，防止手改文件导致崩溃
        return [
            t for t in data
            if isinstance(t, dict) and t.get("name") and t.get("target")
        ]
    except (OSError, json.JSONDecodeError):
        return []


def save_custom_tools(tools: list) -> None:
    """持久化用户自定义工具列表。"""
    try:
        with open(_custom_tools_path(), "w", encoding="utf-8") as f:
            json.dump(tools, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        print(f"保存自定义工具失败: {exc}")


def launch_tool(target: str) -> None:
    """启动系统工具：支持可执行文件路径与 ms-xxx: 协议 URI。"""
    try:
        os.startfile(target)
    except OSError as exc:
        print(f"启动工具失败 [{target}]: {exc}")


def emoji_icon(emoji: str, size: int = 30, color: str = None) -> QIcon:
    """把 emoji / 字符绘制成 QIcon，供图标磁贴使用（按屏幕缩放保持清晰）。"""
    screen = QApplication.primaryScreen()
    dpr = screen.devicePixelRatio() if screen else 1.0
    pixmap = QPixmap(int(size * dpr), int(size * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    font = QFont("Segoe UI Emoji")
    font.setPixelSize(int(size * 0.74))
    painter.setFont(font)
    # 普通字符（如「＋」）可指定颜色；彩色 emoji 不受画笔影响
    if color:
        painter.setPen(QColor(color))
    painter.drawText(QRect(0, 0, size, size), Qt.AlignCenter, emoji)
    painter.end()
    return QIcon(pixmap)


# 系统图标提取器（懒加载，QFileIconProvider 构造有一定开销）
_icon_provider = None


def tool_icon(target: str, fallback_emoji: str = "🔗") -> QIcon:
    """获取工具图标：本地程序直接取其 exe/lnk 图标，URI 回退到 emoji。"""
    global _icon_provider
    expanded = os.path.expandvars(target or "")
    if expanded and os.path.isfile(expanded):
        if _icon_provider is None:
            _icon_provider = QFileIconProvider()
        icon = _icon_provider.icon(QFileInfo(expanded))
        if not icon.isNull():
            return icon
    return emoji_icon(fallback_emoji)


class DockIndicator(QWidget):
    """主窗口隐藏后显示的边缘提示条，垂直位置跟随主窗口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool |
            Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        # 长度约为最初（200px）的一半，兼顾低干扰与易命中
        self.setFixedSize(6, 100)
        # 手型光标提示：悬停在提示条上即可展开主工具条
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("悬停展开工具条")
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        path = QPainterPath()
        w, h = self.width(), self.height()
        r = 3
        path.moveTo(r, 0)
        path.lineTo(w, 0)
        path.lineTo(w, h)
        path.lineTo(r, h)
        path.quadTo(0, h, 0, h - r)
        path.lineTo(0, r)
        path.quadTo(0, 0, r, 0)
        path.closeSubpath()

        gradient = QLinearGradient(0, 0, w, h)
        gradient.setColorAt(0, QColor(91, 127, 255, 120))
        gradient.setColorAt(1, QColor(91, 127, 255, 220))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawPath(path)

    def position_for_dock(self, dock_widget):
        """根据主窗口当前位置放置提示条。"""
        dock_geom = dock_widget.frameGeometry()
        screen_rect = dock_widget.screen().availableGeometry()
        y = dock_geom.top() + (dock_geom.height() - self.height()) // 2
        y = max(screen_rect.top(), min(y, screen_rect.bottom() - self.height()))
        x = screen_rect.right() - self.width()
        self.move(x, y)
        self.show()


class DockPanel(QWidget):
    """圆角玻璃面板背景，避免根样式污染子控件。"""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 20, 20)

        # 轻阴影（玻璃外缘）
        shadow = QPainterPath()
        shadow.addRoundedRect(rect.adjusted(0, 3, 0, 3), 20, 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(30, 40, 60, 28))
        painter.drawPath(shadow)

        # 半透明毛玻璃底
        glass = QLinearGradient(rect.topLeft(), rect.bottomRight())
        glass.setColorAt(0.0, QColor(255, 255, 255, 188))
        glass.setColorAt(0.55, QColor(255, 255, 255, 155))
        glass.setColorAt(1.0, QColor(235, 242, 255, 165))
        painter.setBrush(glass)
        painter.setPen(QPen(QColor(255, 255, 255, 170), 1.2))
        painter.drawPath(path)

        # 内高光描边，增强 iOS 玻璃层次
        inner = rect.adjusted(2, 2, -2, -2)
        inner_path = QPainterPath()
        inner_path.addRoundedRect(inner, 18, 18)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 90), 1))
        painter.drawPath(inner_path)


class AddToolDialog(QDialog):
    """添加自定义工具快捷方式的小对话框（白底实色，避免输入区看不清）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("添加自定义工具")
        # 置顶保证不被悬浮条等置顶窗口遮住
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setFixedWidth(340)
        self.setStyleSheet(f"""
            QDialog {{
                background: #F5F6F8;
                color: {TEXT};
            }}
            QLabel {{
                color: {TEXT};
                background: transparent;
                font-size: 12px;
            }}
            QLineEdit {{
                background: {SOLID_INPUT_BG};
                border: 1px solid {SOLID_BORDER};
                border-radius: 8px;
                padding: 6px 10px;
                color: {TEXT};
                font-size: 12px;
            }}
            QLineEdit:focus {{
                border-color: {SOLID_BORDER_FOCUS};
            }}
            QPushButton {{
                background: {SOLID_SURFACE};
                border: 1px solid {SOLID_BORDER};
                border-radius: 8px;
                color: {TEXT};
                padding: 6px 14px;
            }}
            QPushButton:hover {{
                border-color: {ACCENT};
                color: {ACCENT};
            }}
            QPushButton#primary {{
                background: {ACCENT};
                border-color: {ACCENT};
                color: #FFFFFF;
                font-weight: 600;
            }}
            QPushButton#primary:hover {{
                background: {ACCENT_HOVER};
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        # 图标预览 + emoji 兜底输入 + 名称同一行
        # 目标为本地程序时预览直接显示其 exe 图标，emoji 仅对 URI 生效
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.icon_preview = QLabel()
        self.icon_preview.setFixedSize(36, 36)
        self.icon_preview.setAlignment(Qt.AlignCenter)
        self.icon_preview.setStyleSheet(f"""
            QLabel {{
                background: {SOLID_INPUT_BG};
                border: 1px solid {SOLID_BORDER};
                border-radius: 8px;
            }}
        """)
        self.icon_edit = QLineEdit("🔗")
        self.icon_edit.setFixedWidth(48)
        self.icon_edit.setMaxLength(2)
        self.icon_edit.setAlignment(Qt.AlignCenter)
        self.icon_edit.setToolTip("URI 类目标的显示图标（本地程序自动取 exe 图标）")
        self.icon_edit.textChanged.connect(self._update_icon_preview)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("名称，如：画图")
        row1.addWidget(self.icon_preview)
        row1.addWidget(self.icon_edit)
        row1.addWidget(QLabel("名称"))
        row1.addWidget(self.name_edit, 1)
        layout.addLayout(row1)

        # 目标路径 / URI + 浏览
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("程序路径或 URI，如 mspaint.exe")
        self.target_edit.textChanged.connect(self._update_icon_preview)
        browse_btn = QPushButton("浏览…")
        browse_btn.clicked.connect(self._browse)
        row2.addWidget(QLabel("目标"))
        row2.addWidget(self.target_edit, 1)
        row2.addWidget(browse_btn)
        layout.addLayout(row2)

        hint = QLabel("支持 exe / bat / lnk 路径，也支持 ms-settings: 这类系统 URI")
        hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 10px;")
        layout.addWidget(hint)

        self._update_icon_preview()

        # 确定 / 取消
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("添加")
        ok_btn.setObjectName("primary")
        ok_btn.clicked.connect(self._on_accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def _update_icon_preview(self):
        """实时预览最终图标：本地程序取 exe 图标并禁用 emoji 输入。"""
        target = self.target_edit.text().strip()
        icon = tool_icon(target, self.icon_edit.text().strip() or "🔗")
        self.icon_preview.setPixmap(icon.pixmap(26, 26))
        # 目标是本地文件时图标已确定，emoji 输入置灰
        is_file = bool(target) and os.path.isfile(os.path.expandvars(target))
        self.icon_edit.setEnabled(not is_file)

    def _browse(self):
        """选择本地程序文件，回填目标输入框。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择程序",
            os.environ.get("ProgramFiles", "C:\\"),
            "程序 (*.exe *.bat *.cmd *.lnk);;所有文件 (*.*)"
        )
        if path:
            self.target_edit.setText(path)
            # 名称为空时用文件名自动填充
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(path).stem)

    def _on_accept(self):
        """名称与目标必填，通过校验才关闭。"""
        if self.name_edit.text().strip() and self.target_edit.text().strip():
            self.accept()

    def get_tool(self) -> dict:
        """返回录入的工具条目。"""
        return {
            "icon": self.icon_edit.text().strip() or "🔗",
            "name": self.name_edit.text().strip(),
            "target": self.target_edit.text().strip(),
        }


class ToolsPopup(QWidget):
    """向左弹出的二级工具面板：玻璃磁贴网格，支持自定义快捷方式。

    - 内置工具 + 用户自定义工具统一以「图标磁贴」展示（3 列网格）
    - 末尾「＋」磁贴用于添加自定义工具，自定义磁贴右键可删除
    - Qt.Popup 标志保证点击面板外部时自动关闭
    """

    COLUMNS = 3
    TILE_SIZE = QSize(66, 62)

    # 磁贴：透明底玻璃悬停，与主窗口按钮一致
    TILE_STYLE = f"""
        QToolButton {{
            background: transparent;
            border: none;
            border-radius: 12px;
            color: {TEXT};
            font-family: "Microsoft YaHei UI";
            font-size: 9px;
            padding: 4px 0px;
        }}
        QToolButton:hover {{
            background: {GLASS_HOVER};
            color: {ACCENT};
        }}
        QToolButton:pressed {{
            background: {GLASS_PRESS};
        }}
    """

    # 添加自定义工具的入口对话框由 DockWidget 打开
    add_tool_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.Popup |
            Qt.FramelessWindowHint |
            Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowOpacity(0.97)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(5, 5, 5, 5)
        outer.setSpacing(0)

        # 复用主窗口的玻璃面板作背景，保证风格完全一致
        self.panel = DockPanel()
        outer.addWidget(self.panel)

        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(10, 10, 10, 10)
        panel_layout.setSpacing(6)

        title = QLabel("快捷工具")
        title.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 9px; font-weight: 600;"
            "background: transparent; padding-left: 4px;"
        )
        panel_layout.addWidget(title)

        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(4)
        panel_layout.addLayout(self.grid)

    def _make_tile(self, icon: str, name: str) -> QToolButton:
        """创建统一样式的图标磁贴。"""
        tile = QToolButton(self.panel)
        tile.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        tile.setIcon(emoji_icon(icon))
        tile.setIconSize(QSize(28, 28))
        tile.setText(name)
        tile.setFixedSize(self.TILE_SIZE)
        tile.setCursor(Qt.PointingHandCursor)
        tile.setStyleSheet(self.TILE_STYLE)
        return tile

    def _clear_grid(self):
        """重建前清空网格中的旧磁贴。"""
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def rebuild(self):
        """按「内置 + 自定义 + 添加」顺序重建磁贴网格。"""
        self._clear_grid()
        tiles = []

        # 内置工具
        for icon, name, target in DEFAULT_TOOLS:
            tile = self._make_tile(icon, name)
            tile.setToolTip(target)
            tile.clicked.connect(
                lambda checked=False, t=target: self._launch_and_close(t)
            )
            tiles.append(tile)

        # 用户自定义工具（右键可删除）：本地程序直接取 exe 图标
        for tool in load_custom_tools():
            tile = self._make_tile(tool.get("icon", "🔗"), tool["name"])
            tile.setIcon(tool_icon(tool["target"], tool.get("icon", "🔗")))
            tile.setToolTip(f"{tool['target']}\n右键可删除")
            tile.clicked.connect(
                lambda checked=False, t=tool["target"]: self._launch_and_close(t)
            )
            tile.setContextMenuPolicy(Qt.CustomContextMenu)
            tile.customContextMenuRequested.connect(
                lambda pos, name=tool["name"], tile=tile:
                self._confirm_remove(tile, name)
            )
            tiles.append(tile)

        # 「＋」添加磁贴放在最后：虚线描边的次要样式，与功能磁贴区分
        add_tile = self._make_tile("＋", "添加")
        add_tile.setIcon(emoji_icon("＋", color=TEXT_MUTED))
        add_tile.setToolTip("添加自定义工具快捷方式")
        add_tile.setStyleSheet(self.TILE_STYLE + f"""
            QToolButton {{
                color: {TEXT_MUTED};
                border: 1px dashed rgba(120, 130, 150, 0.45);
            }}
            QToolButton:hover {{
                color: {ACCENT};
                border-color: rgba(91, 127, 255, 0.55);
            }}
        """)
        add_tile.clicked.connect(self._on_add_clicked)
        tiles.append(add_tile)

        for i, tile in enumerate(tiles):
            self.grid.addWidget(tile, i // self.COLUMNS, i % self.COLUMNS)

    def _launch_and_close(self, target: str):
        """启动工具后收起面板。"""
        self.close()
        launch_tool(target)

    def _on_add_clicked(self):
        """先关面板再交给 DockWidget 打开添加对话框，避免弹窗叠加。"""
        self.close()
        self.add_tool_requested.emit()

    def _confirm_remove(self, tile: QToolButton, name: str):
        """右键菜单确认删除自定义工具。"""
        menu = QMenu(self)
        menu.setStyleSheet(LIGHT_MENU_STYLE)
        action = menu.addAction(f"删除「{name}」")
        action.triggered.connect(lambda: self._remove_tool(name))
        menu.exec(tile.mapToGlobal(QPoint(0, tile.height())))

    def _remove_tool(self, name: str):
        """从配置中移除同名自定义工具并刷新面板。"""
        tools = [t for t in load_custom_tools() if t.get("name") != name]
        save_custom_tools(tools)
        self.rebuild()
        self.adjustSize()

    def popup_at(self, dock_widget):
        """在主窗口左侧弹出，垂直对齐工具按钮，带淡入 + 左滑动画。"""
        self.rebuild()
        self.adjustSize()

        dock_geom = dock_widget.frameGeometry()
        screen_rect = dock_widget.screen().availableGeometry()

        # 面板贴主窗口左缘，中心对齐「工具」按钮
        btn = dock_widget.tools_btn
        btn_center_y = btn.mapToGlobal(QPoint(0, btn.height() // 2)).y()
        x = dock_geom.left() - self.width() - 2
        y = btn_center_y - self.height() // 2
        # 防止越出屏幕
        x = max(screen_rect.left(), x)
        y = max(screen_rect.top(), min(y, screen_rect.bottom() - self.height()))

        # 从右侧 14px 处淡入滑到目标位置（iOS 弹层质感）
        self.setWindowOpacity(0.0)
        self.move(x + 14, y)
        self.show()

        fade = QPropertyAnimation(self, b"windowOpacity", self)
        fade.setDuration(160)
        fade.setStartValue(0.0)
        fade.setEndValue(0.97)
        fade.setEasingCurve(QEasingCurve.OutCubic)

        slide = QPropertyAnimation(self, b"pos", self)
        slide.setDuration(160)
        slide.setStartValue(QPoint(x + 14, y))
        slide.setEndValue(QPoint(x, y))
        slide.setEasingCurve(QEasingCurve.OutCubic)

        group = QParallelAnimationGroup(self)
        group.addAnimation(fade)
        group.addAnimation(slide)
        group.start(QAbstractAnimation.DeleteWhenStopped)


class DragHandle(QWidget):
    """侧边拖拽手柄。"""

    def __init__(self):
        super().__init__()
        self.setFixedSize(12, 130)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("拖拽移动")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(160, 170, 190, 140))

        for i in range(5):
            y = 20 + i * 22
            painter.drawRoundedRect(2, y, 8, 3, 1.5, 1.5)


class DockWidget(QWidget):
    volume_changed = Signal(float)
    mute_changed = Signal(bool)
    device_changed = Signal(str)
    proxy_panel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.volume_manager = VolumeManager()
        self.dock_edge = Qt.RightEdge
        self.is_animating = False
        self.is_visible = True
        self.auto_hide_enabled = True
        self.is_dragging = False
        self.drag_pos = QPoint()
        self.opacity = 0.9
        self._position_initialized = False
        self._proxy_manager = None

        self.hide_delay_timer = QTimer(self)
        self.hide_delay_timer.setSingleShot(True)
        self.hide_delay_timer.timeout.connect(self._delayed_hide)

        self.dock_indicator = DockIndicator()

        # 二级工具面板（向左弹出）；添加入口由本窗口打开对话框
        self.tools_popup = ToolsPopup()
        self.tools_popup.add_tool_requested.connect(self._add_custom_tool)
        # 模态对话框打开期间暂停自动收起
        self._suspend_auto_hide = False

        self._init_ui()
        self._init_animation()
        self._init_auto_hide()
        self._update_volume_display()
        self._update_device_button()

    def _init_ui(self):
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        # 宽度略增，保证 58px 控件在左右边距内真正水平居中；
        # 高度加高以容纳新增的时间芯片与工具按钮
        self.setFixedSize(88, 528)
        self.setWindowOpacity(self.opacity)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(5, 5, 5, 5)
        outer_layout.setSpacing(0)

        self.panel = DockPanel()
        main_layout = QVBoxLayout(self.panel)
        main_layout.setContentsMargins(10, 12, 10, 12)
        main_layout.setSpacing(8)
        # 整列在面板内垂直居中，避免顶部堆叠留白不对称
        main_layout.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)

        # 圆形步进按钮：半透明玻璃底；padding:0 保证 +/-/emoji 垂直居中
        round_btn_style = f"""
            QPushButton {{
                background: {GLASS_FILL};
                border: 1px solid {BORDER_SOFT};
                border-radius: 19px;
                color: {TEXT};
                font-family: "Segoe UI", "Microsoft YaHei UI";
                font-weight: 600;
                padding: 0px;
                margin: 0px;
            }}
            QPushButton:hover {{
                background: {GLASS_HOVER};
                border-color: rgba(91, 127, 255, 0.55);
                color: {ACCENT};
            }}
            QPushButton:pressed {{
                background: {GLASS_PRESS};
            }}
        """

        # 时间/日期芯片（纵向第一项）：上行时间、下行日期+星期，每秒刷新
        self.clock_label = QLabel()
        self.clock_label.setFixedSize(58, 40)
        self.clock_label.setAlignment(Qt.AlignCenter)
        self.clock_label.setTextFormat(Qt.RichText)
        self.clock_label.setStyleSheet(f"""
            QLabel {{
                color: {TEXT};
                background: {GLASS_FILL};
                border: 1px solid {BORDER_SOFT};
                border-radius: 12px;
                padding: 0px;
            }}
        """)
        self._update_clock_display()

        # 音源切换
        self.device_btn = QPushButton("输出")
        self.device_btn.setFixedSize(58, 28)
        self.device_btn.setFont(QFont("Microsoft YaHei UI", 8))
        self.device_btn.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT_LIGHT};
                border: 1px solid rgba(91, 127, 255, 0.35);
                border-radius: 14px;
                color: {ACCENT};
                font-size: 8px;
                font-weight: 500;
                padding: 0px;
                margin: 0px;
            }}
            QPushButton:hover {{
                background: rgba(91, 127, 255, 0.22);
                border-color: rgba(91, 127, 255, 0.55);
            }}
            QPushButton:pressed {{
                background: {GLASS_PRESS};
            }}
        """)
        self.device_btn.setCursor(Qt.PointingHandCursor)
        self.device_btn.clicked.connect(self._show_device_menu)

        self.increase_btn = QPushButton("+")
        self.increase_btn.setFixedSize(38, 38)
        self.increase_btn.setCursor(Qt.PointingHandCursor)
        # Windows 上大号字形基线偏下，轻微上移补齐视觉居中
        self.increase_btn.setStyleSheet(
            round_btn_style + "font-size: 20px; padding-bottom: 2px;"
        )
        self.increase_btn.clicked.connect(self._on_increase)

        self.volume_label = QLabel("100%")
        self.volume_label.setAlignment(Qt.AlignCenter)
        self.volume_label.setFont(QFont("Segoe UI", 13, QFont.Bold))
        self.volume_label.setFixedSize(52, 36)
        self.volume_label.setStyleSheet(f"""
            QLabel {{
                color: {ACCENT};
                background: {ACCENT_LIGHT};
                border: 1px solid rgba(91, 127, 255, 0.35);
                border-radius: 12px;
                padding: 0px;
            }}
        """)

        # 滑块 + 侧边拖拽手柄
        slider_container = QWidget()
        slider_container.setObjectName("sliderBox")
        slider_container.setFixedSize(54, 132)
        slider_container.setStyleSheet(f"""
            QWidget#sliderBox {{
                background: {GLASS_FILL};
                border: 1px solid {BORDER_SOFT};
                border-radius: 12px;
            }}
        """)
        slider_layout = QHBoxLayout(slider_container)
        slider_layout.setContentsMargins(2, 4, 6, 4)
        slider_layout.setSpacing(0)
        slider_layout.setAlignment(Qt.AlignVCenter)

        self.volume_slider = QSlider(Qt.Vertical)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setSingleStep(1)
        self.volume_slider.setPageStep(5)
        self.volume_slider.setFixedHeight(124)
        self.volume_slider.setFixedWidth(28)
        self.volume_slider.valueChanged.connect(self._on_slider_changed)
        self._update_slider_style(False)

        self.drag_handle = DragHandle()
        self.drag_handle.mousePressEvent = lambda e: self._drag_press(e)
        self.drag_handle.mouseMoveEvent = lambda e: self._drag_move(e)
        self.drag_handle.mouseReleaseEvent = lambda e: self._drag_release(e)

        slider_layout.addWidget(self.volume_slider, 0, Qt.AlignVCenter)
        slider_layout.addWidget(self.drag_handle, 0, Qt.AlignVCenter)

        self.decrease_btn = QPushButton("−")
        self.decrease_btn.setFixedSize(38, 38)
        self.decrease_btn.setCursor(Qt.PointingHandCursor)
        self.decrease_btn.setStyleSheet(
            round_btn_style + "font-size: 20px; padding-bottom: 2px;"
        )
        self.decrease_btn.clicked.connect(self._on_decrease)

        self.mute_btn = QPushButton("🔊")
        self.mute_btn.setFixedSize(38, 38)
        self.mute_btn.setCursor(Qt.PointingHandCursor)
        self.mute_btn.setStyleSheet(round_btn_style + "font-size: 16px;")
        self.mute_btn.clicked.connect(self._on_mute)

        # 二级工具入口：向左弹出玻璃风格工具面板（样式与音源按钮一致）
        self.tools_btn = QPushButton("工具")
        self.tools_btn.setFixedSize(58, 28)
        self.tools_btn.setFont(QFont("Microsoft YaHei UI", 8))
        self.tools_btn.setCursor(Qt.PointingHandCursor)
        self.tools_btn.setToolTip("快速打开计算器、闹钟等工具，支持自定义")
        self.tools_btn.setStyleSheet(f"""
            QPushButton {{
                background: {ACCENT_LIGHT};
                border: 1px solid rgba(91, 127, 255, 0.35);
                border-radius: 14px;
                color: {ACCENT};
                font-size: 8px;
                font-weight: 500;
                padding: 0px;
                margin: 0px;
            }}
            QPushButton:hover {{
                background: rgba(91, 127, 255, 0.22);
                border-color: rgba(91, 127, 255, 0.55);
            }}
            QPushButton:pressed {{
                background: {GLASS_PRESS};
            }}
        """)
        self.tools_btn.clicked.connect(self._show_tools_popup)

        # 单一代理入口：状态芯片即按钮（去掉重复的「代理」按钮）
        self.proxy_status_label = QPushButton("代理\n未就绪")
        self.proxy_status_label.setFixedSize(58, 44)
        self.proxy_status_label.setFont(QFont("Microsoft YaHei UI", 7))
        self.proxy_status_label.setCursor(Qt.PointingHandCursor)
        self.proxy_status_label.setToolTip("点击打开代理控制")
        self.proxy_status_label.clicked.connect(self.proxy_panel_requested.emit)
        self._apply_proxy_chip_style(TEXT_MUTED, SURFACE, BORDER_SOFT)

        # 逐项水平居中加入，避免嵌套 stretch 导致视觉偏移
        for widget in [
            self.clock_label,
            self.device_btn,
            self.increase_btn,
            self.volume_label,
            slider_container,
            self.decrease_btn,
            self.mute_btn,
            self.tools_btn,
            self.proxy_status_label,
        ]:
            main_layout.addWidget(widget, 0, Qt.AlignHCenter)

        outer_layout.addWidget(self.panel)

        # 时钟每秒刷新一次
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(1000)
        self.clock_timer.timeout.connect(self._update_clock_display)
        self.clock_timer.start()

    def _update_clock_display(self):
        """刷新时间/日期芯片：上行 HH:MM，下行 月/日 星期。"""
        now = datetime.now()
        weekday = WEEKDAY_NAMES[now.weekday()]
        self.clock_label.setText(
            f"<div style='font-size:13px; font-weight:600; line-height:1;'>"
            f"{now.strftime('%H:%M')}</div>"
            f"<div style='font-size:8px; color:{TEXT_MUTED};'>"
            f"{now.month:02d}/{now.day:02d} {weekday}</div>"
        )
        # 悬停显示完整日期时间
        self.clock_label.setToolTip(
            f"{now.year}年{now.month}月{now.day}日 {weekday} "
            f"{now.strftime('%H:%M:%S')}"
        )

    def _show_tools_popup(self):
        """在主窗口左侧弹出二级工具面板。"""
        self.tools_popup.popup_at(self)

    def _add_custom_tool(self):
        """打开添加对话框；期间暂停自动收起，保存后配置立即生效。"""
        self._suspend_auto_hide = True
        try:
            dialog = AddToolDialog(self)
            if dialog.exec() == QDialog.Accepted:
                new_tool = dialog.get_tool()
                # 同名条目直接覆盖，避免出现重复磁贴
                tools = [
                    t for t in load_custom_tools()
                    if t.get("name") != new_tool["name"]
                ]
                tools.append(new_tool)
                save_custom_tools(tools)
        finally:
            self._suspend_auto_hide = False

    def _apply_proxy_chip_style(self, color: str, bg: str, border: str) -> None:
        """统一代理状态芯片的玻璃样式。"""
        self.proxy_status_label.setStyleSheet(f"""
            QPushButton {{
                color: {color};
                background: {bg};
                border: 1px solid {border};
                border-radius: 12px;
                padding: 0px;
                margin: 0px;
                text-align: center;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background: {GLASS_HOVER};
                border-color: rgba(91, 127, 255, 0.45);
            }}
            QPushButton:pressed {{
                background: {GLASS_PRESS};
            }}
            QPushButton:disabled {{
                color: {TEXT_MUTED};
                background: {SURFACE};
                border-color: {BORDER_SOFT};
            }}
        """)

    def set_proxy_manager(self, proxy_manager) -> None:
        """绑定代理管理器，用于更新悬浮条上的连接状态。"""
        self._proxy_manager = proxy_manager
        self.update_proxy_display()

    def update_proxy_display(self) -> None:
        """刷新悬浮条上的代理连接状态、节点与可用性警示色。"""
        if self._proxy_manager is None:
            return

        manager = self._proxy_manager
        metrics = QFontMetrics(self.proxy_status_label.font())
        health = manager.active_node_health
        node = manager.active_node or ""

        if not manager.is_configured:
            line1, line2 = "代理", "未配置"
            color, bg, border = TEXT_MUTED, SURFACE, BORDER_SOFT
        elif not manager.is_ready:
            line1 = "代理"
            line2 = metrics.elidedText(manager.status_text, Qt.ElideRight, 50)
            color, bg, border = TEXT_MUTED, SURFACE, BORDER_SOFT
        elif health == NodeHealth.UNSELECTED or not node:
            line1 = "未选节点"
            line2 = "请切换"
            color, bg, border = WARN_COLOR, WARN_LIGHT, "rgba(197, 132, 10, 0.35)"
        elif health == NodeHealth.TIMEOUT:
            line1 = "节点超时"
            line2 = metrics.elidedText(node, Qt.ElideRight, 50)
            color, bg, border = MUTE_COLOR, MUTE_LIGHT, "rgba(229, 72, 77, 0.35)"
        elif health == NodeHealth.SLOW:
            line1 = "节点较慢"
            latency = manager.get_node_latency_text(node)
            line2 = metrics.elidedText(f"{node} {latency}", Qt.ElideRight, 50)
            color, bg, border = WARN_COLOR, WARN_LIGHT, "rgba(197, 132, 10, 0.35)"
        elif health == NodeHealth.TESTING:
            line1 = "测试中"
            line2 = metrics.elidedText(node or "-", Qt.ElideRight, 50)
            color, bg, border = ACCENT, ACCENT_LIGHT, "rgba(91, 127, 255, 0.35)"
        elif manager.is_proxy_enabled and health == NodeHealth.OK:
            line1 = "已连接"
            latency = manager.get_node_latency_text(node)
            line2 = metrics.elidedText(f"{node} {latency}", Qt.ElideRight, 50)
            color, bg, border = OK_COLOR, OK_LIGHT, "rgba(36, 158, 91, 0.40)"
        elif manager.is_proxy_enabled:
            line1 = "已连接"
            line2 = metrics.elidedText(node or "-", Qt.ElideRight, 50)
            color, bg, border = ACCENT, ACCENT_LIGHT, "rgba(91, 127, 255, 0.35)"
        else:
            line1 = "未连接"
            if health == NodeHealth.TIMEOUT:
                line2 = metrics.elidedText(f"{node} 超时", Qt.ElideRight, 50)
                color, bg, border = MUTE_COLOR, MUTE_LIGHT, "rgba(229, 72, 77, 0.35)"
            elif health == NodeHealth.SLOW:
                line2 = metrics.elidedText(node, Qt.ElideRight, 50)
                color, bg, border = WARN_COLOR, WARN_LIGHT, "rgba(197, 132, 10, 0.35)"
            else:
                line2 = metrics.elidedText(node or "点此设置", Qt.ElideRight, 50)
                color, bg, border = TEXT_MUTED, SURFACE, BORDER_SOFT

        self.proxy_status_label.setText(f"{line1}\n{line2}")
        self.proxy_status_label.setToolTip(
            f"点击打开代理面板\n"
            f"状态: {manager.status_text}\n"
            f"节点: {node or '-'}\n"
            f"延迟: {manager.get_node_latency_text(node) if node else '-'}"
        )
        self._apply_proxy_chip_style(color, bg, border)
        self.proxy_status_label.setEnabled(manager.is_configured)

    def _update_device_button(self):
        """更新音源按钮上的设备名称（过长时省略）。"""
        name = self.volume_manager.get_current_device_name()
        metrics = QFontMetrics(self.device_btn.font())
        elided = metrics.elidedText(name, Qt.ElideRight, self.device_btn.width() - 8)
        self.device_btn.setText(elided)
        self.device_btn.setToolTip(f"输出设备: {name}\n点击切换")

    def _show_device_menu(self):
        """弹出可选的输出设备列表。"""
        menu = QMenu(self)
        menu.setStyleSheet(LIGHT_MENU_STYLE)

        devices = self.volume_manager.get_output_devices()
        if not devices:
            action = menu.addAction("未找到输出设备")
            action.setEnabled(False)
            menu.exec(self.device_btn.mapToGlobal(QPoint(0, self.device_btn.height())))
            return

        for device in devices:
            action = menu.addAction(device.name)
            action.setCheckable(True)
            action.setChecked(device.is_default)
            action.triggered.connect(
                lambda checked=False, device_id=device.id: self._switch_device(device_id)
            )

        menu.exec(self.device_btn.mapToGlobal(QPoint(0, self.device_btn.height())))

    def _switch_device(self, device_id: str):
        """切换到指定输出设备并刷新音量显示。"""
        if self.volume_manager.set_output_device(device_id):
            self._update_device_button()
            self._update_volume_display()
            self.device_changed.emit(device_id)

    def build_device_menu(self, parent_menu: QMenu):
        """为托盘菜单构建音源切换子菜单。"""
        device_menu = parent_menu.addMenu("输出设备")
        device_menu.setStyleSheet(LIGHT_MENU_STYLE)

        devices = self.volume_manager.get_output_devices()
        if not devices:
            action = device_menu.addAction("未找到输出设备")
            action.setEnabled(False)
            return device_menu

        for device in devices:
            action = device_menu.addAction(device.name)
            action.setCheckable(True)
            action.setChecked(device.is_default)
            action.triggered.connect(
                lambda checked=False, device_id=device.id: self._switch_device(device_id)
            )
        return device_menu

    def _update_slider_style(self, is_muted):
        """根据静音状态更新滑块配色。"""
        if is_muted:
            handle = MUTE_COLOR
            fill = "#F87171"
            groove = "rgba(229, 72, 77, 0.12)"
        else:
            handle = ACCENT
            fill = ACCENT_HOVER
            groove = "rgba(120, 130, 150, 0.16)"

        self.volume_slider.setStyleSheet(f"""
            QSlider::groove:vertical {{
                background: {groove};
                width: 6px;
                border-radius: 3px;
                margin: 0 11px;
            }}
            QSlider::handle:vertical {{
                background: {handle};
                width: 14px;
                height: 14px;
                border-radius: 7px;
                margin: -4px -4px;
                border: 2px solid rgba(255, 255, 255, 0.85);
            }}
            QSlider::handle:vertical:hover {{
                background: {fill};
            }}
            QSlider::add-page:vertical {{
                background: {fill};
                width: 6px;
                border-radius: 3px;
                margin: 0 11px;
            }}
            QSlider::sub-page:vertical {{
                background: {groove};
                width: 6px;
                border-radius: 3px;
                margin: 0 11px;
            }}
        """)

    def set_opacity(self, opacity):
        """设置窗口透明度（托盘菜单调用）。"""
        self.opacity = max(0.3, min(1.0, opacity))
        self.setWindowOpacity(self.opacity)

    def _init_animation(self):
        self.animation = QPropertyAnimation(self, b"geometry")
        self.animation.setDuration(250)
        self.animation.setEasingCurve(QEasingCurve.InOutCubic)
        self.animation.finished.connect(self._on_animation_finished)

    def _on_animation_finished(self):
        self.is_animating = False
        if not self.is_visible:
            self.dock_indicator.position_for_dock(self)

    def _init_auto_hide(self):
        self.auto_hide_timer = QTimer(self)
        self.auto_hide_timer.setInterval(50)
        self.auto_hide_timer.timeout.connect(self._check_auto_hide)
        self.auto_hide_timer.start()

    def _dock_screen_rect(self):
        """获取主窗口所在屏幕的可用区域。"""
        screen = self.screen()
        if screen:
            return screen.availableGeometry()
        return QRect(0, 0, 1920, 1080)

    def _visible_target_rect(self):
        """计算主窗口展开时的目标位置（保留当前垂直位置）。"""
        screen_rect = self._dock_screen_rect()
        current_y = self.frameGeometry().top()
        y = max(
            screen_rect.top(),
            min(current_y, screen_rect.bottom() - self.height())
        )
        return QRect(
            screen_rect.right() - self.width(),
            y,
            self.width(),
            self.height()
        )

    def _hidden_target_rect(self):
        """计算主窗口收起时的目标位置（滑出屏幕右侧）。"""
        geom = self.frameGeometry()
        screen_rect = self._dock_screen_rect()
        return QRect(
            screen_rect.right(),
            geom.top(),
            self.width(),
            self.height()
        )

    def _sync_indicator_position(self):
        """主窗口移动时同步更新提示条位置。"""
        if not self.is_visible and self.dock_indicator.isVisible():
            self.dock_indicator.position_for_dock(self)

    def moveEvent(self, event):
        super().moveEvent(event)
        self._sync_indicator_position()

    def _check_auto_hide(self):
        if not self.auto_hide_enabled or self.is_dragging or self.is_animating:
            return

        # 添加工具对话框打开期间不自动收起
        if self._suspend_auto_hide:
            if self.hide_delay_timer.isActive():
                self.hide_delay_timer.stop()
            return

        # 有弹出层（设备菜单/工具面板）时暂停自动收起，避免弹层悬空
        if QApplication.activePopupWidget() is not None:
            if self.hide_delay_timer.isActive():
                self.hide_delay_timer.stop()
            return

        mouse_pos = QCursor.pos()
        global_rect = self.frameGeometry()

        if self.is_visible:
            window_area = QRect(
                global_rect.left() - 50,
                global_rect.top() - 20,
                global_rect.width() + 100,
                global_rect.height() + 40
            )
            if not window_area.contains(mouse_pos):
                if not self.hide_delay_timer.isActive():
                    self.hide_delay_timer.start(300)
            elif self.hide_delay_timer.isActive():
                self.hide_delay_timer.stop()
        else:
            # 仅当鼠标真正悬停在提示条上（含少量容差）时才展开主工具条，
            # 不再使用整条屏幕右缘热区，避免误触
            if not self.dock_indicator.isVisible():
                return
            hover_area = self.dock_indicator.frameGeometry().adjusted(-8, -8, 0, 8)
            if hover_area.contains(mouse_pos):
                self.show_dock()

    def _delayed_hide(self):
        self.hide_dock()

    def hide_dock(self):
        """收起主窗口到屏幕边缘（托盘「隐藏」调用）。"""
        if not self.is_visible:
            return
        if self.is_animating:
            self.animation.stop()

        self.dock_indicator.hide()
        self.is_animating = True
        self.is_visible = False

        self.animation.setStartValue(self.frameGeometry())
        self.animation.setEndValue(self._hidden_target_rect())
        self.animation.start()

    def show_dock(self):
        """展开主窗口（托盘「显示」或鼠标靠近边缘触发）。"""
        if self.hide_delay_timer.isActive():
            self.hide_delay_timer.stop()

        self.dock_indicator.hide()

        if self.is_visible and not self.is_animating:
            self.show()
            self.raise_()
            self._update_device_button()
            return

        if self.is_animating:
            self.animation.stop()

        self.show()
        self.is_animating = True
        self.is_visible = True

        self.animation.setStartValue(self.frameGeometry())
        self.animation.setEndValue(self._visible_target_rect())
        self.animation.start()

    def set_auto_hide(self, enabled):
        """开关自动隐藏（托盘菜单调用）。"""
        self.auto_hide_enabled = enabled
        if not enabled:
            self.show_dock()

    def shutdown(self):
        """退出前停止定时器并关闭所有窗口。"""
        self.auto_hide_enabled = False
        self.auto_hide_timer.stop()
        self.hide_delay_timer.stop()
        self.clock_timer.stop()
        if self.is_animating:
            self.animation.stop()
        self.dock_indicator.hide()
        self.dock_indicator.close()
        self.tools_popup.close()
        self.hide()
        self.close()

    def _on_slider_changed(self, value):
        self.volume_manager.set_volume(value)
        self._update_volume_display()
        self.volume_changed.emit(value)

    def _on_increase(self):
        new_volume = self.volume_manager.increase_volume(5)
        self.volume_slider.setValue(int(new_volume))
        self._update_volume_display()
        self.volume_changed.emit(new_volume)

    def _on_decrease(self):
        new_volume = self.volume_manager.decrease_volume(5)
        self.volume_slider.setValue(int(new_volume))
        self._update_volume_display()
        self.volume_changed.emit(new_volume)

    def _on_mute(self):
        is_muted = self.volume_manager.toggle_mute()
        self._update_volume_display()
        self.mute_changed.emit(is_muted)

    def _update_volume_display(self):
        volume = self.volume_manager.get_volume()
        is_muted = self.volume_manager.get_mute()

        if is_muted:
            self.volume_label.setText("静音")
            self.mute_btn.setText("🔇")
            self.volume_label.setStyleSheet(f"""
                QLabel {{
                    color: {MUTE_COLOR};
                    background: {MUTE_LIGHT};
                    border: 1px solid rgba(229, 72, 77, 0.35);
                    border-radius: 12px;
                }}
            """)
            self._update_slider_style(True)
        else:
            self.volume_label.setText(f"{int(volume)}%")
            self.mute_btn.setText("🔊")
            self.volume_label.setStyleSheet(f"""
                QLabel {{
                    color: {ACCENT};
                    background: {ACCENT_LIGHT};
                    border: 1px solid rgba(91, 127, 255, 0.28);
                    border-radius: 12px;
                }}
            """)
            self._update_slider_style(False)

        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(int(volume))
        self.volume_slider.blockSignals(False)

    def set_position(self, edge=Qt.RightEdge):
        """初始化默认停靠位置（仅首次）。"""
        self.dock_edge = edge
        screen_rect = self._dock_screen_rect()
        target_x = screen_rect.right() - self.width()
        target_y = screen_rect.top() + (screen_rect.height() - self.height()) // 2
        self.move(target_x, target_y)
        self._position_initialized = True

    def showEvent(self, event):
        super().showEvent(event)
        if not self._position_initialized:
            self.set_position()
        self._update_device_button()

    def _drag_press(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self.drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.is_dragging = True
            self.drag_handle.setCursor(Qt.ClosedHandCursor)
            if self.hide_delay_timer.isActive():
                self.hide_delay_timer.stop()
            event.accept()

    def _drag_move(self, event: QMouseEvent):
        if self.is_dragging and event.buttons() & Qt.LeftButton:
            new_pos = event.globalPosition().toPoint() - self.drag_pos
            screen_rect = self._dock_screen_rect()
            clamped_y = max(
                screen_rect.top(),
                min(new_pos.y(), screen_rect.bottom() - self.height())
            )
            self.move(new_pos.x(), clamped_y)
            event.accept()

    def _drag_release(self, event: QMouseEvent):
        self.is_dragging = False
        self.drag_handle.setCursor(Qt.OpenHandCursor)
        screen_rect = self._dock_screen_rect()
        self.move(screen_rect.right() - self.width(), self.y())
        self._sync_indicator_position()

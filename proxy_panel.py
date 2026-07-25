"""
代理控制面板：对齐 Clash Verge Rev 的代理页交互。

- 顶部模式切换（规则 / 全局 / 直连）
- 系统代理开关
- 单击节点即可切换（带延迟色标）
- 不暴露订阅相关功能
- 操作均有即时反馈，避免「点了没反应」
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QTimer, QPropertyAnimation, QEasingCurve
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from dock_widget import (
    ACCENT,
    MUTE_COLOR,
    OK_COLOR,
    SOLID_BORDER,
    SOLID_BORDER_FOCUS,
    SOLID_INPUT_BG,
    SOLID_SURFACE,
    TEXT,
    TEXT_MUTED,
    WARN_COLOR,
)
from proxy_manager import NodeHealth, ProxyManager


PANEL_STYLE = f"""
    QDialog {{
        background: #F5F6F8;
        color: {TEXT};
    }}
    QLabel {{
        color: {TEXT};
        background: transparent;
    }}
    QLabel#pageTitle {{
        font-size: 20px;
        font-weight: 700;
        letter-spacing: 0.5px;
    }}
    QLabel#sectionTitle {{
        font-size: 12px;
        font-weight: 600;
        color: {TEXT_MUTED};
        text-transform: uppercase;
    }}
    QLabel#statusValue {{
        color: {TEXT};
        font-size: 13px;
    }}
    QFrame#heroCard, QFrame#listCard {{
        background: #ffffff;
        border: 1px solid {SOLID_BORDER};
        border-radius: 14px;
    }}
    QFrame#floatingToast {{
        border-radius: 12px;
        padding: 0px;
    }}
    QLabel#toastText {{
        font-size: 13px;
        font-weight: 500;
        background: transparent;
    }}
    QPushButton#toastClose {{
        background: transparent;
        border: none;
        color: {TEXT_MUTED};
        font-size: 16px;
        font-weight: 600;
        min-width: 24px;
        max-width: 24px;
        min-height: 24px;
        padding: 0px;
    }}
    QPushButton#toastClose:hover {{
        color: {TEXT};
        background: rgba(0, 0, 0, 0.06);
        border-radius: 12px;
    }}
    QPushButton {{
        background: {SOLID_SURFACE};
        border: 1px solid {SOLID_BORDER};
        border-radius: 8px;
        color: {TEXT};
        padding: 8px 14px;
        min-height: 20px;
    }}
    QPushButton:hover {{
        border-color: {ACCENT};
        color: {ACCENT};
        background: #E8EEFF;
    }}
    QPushButton:disabled {{
        color: #B0B7C3;
        border-color: {SOLID_BORDER};
        background: #F3F4F6;
    }}
    QPushButton#primary {{
        background: {ACCENT};
        color: #ffffff;
        border: none;
        font-weight: 600;
        padding: 10px 18px;
        border-radius: 10px;
    }}
    QPushButton#primary:hover {{
        background: #7B97FF;
        color: #ffffff;
    }}
    QPushButton#danger {{
        background: #fff5f5;
        color: {MUTE_COLOR};
        border: 1px solid #fecaca;
        font-weight: 600;
        padding: 10px 18px;
        border-radius: 10px;
    }}
    QPushButton#danger:hover {{
        background: #fee2e2;
        color: {MUTE_COLOR};
    }}
    QPushButton#modeBtn {{
        min-width: 72px;
        padding: 8px 16px;
        border-radius: 8px;
        background: transparent;
        border: none;
        color: {TEXT_MUTED};
        font-weight: 500;
    }}
    QPushButton#modeBtn:checked {{
        background: #ffffff;
        color: {ACCENT};
        font-weight: 700;
        border: 1px solid {SOLID_BORDER};
    }}
    QFrame#modeGroup {{
        background: {SOLID_SURFACE};
        border: 1px solid {SOLID_BORDER};
        border-radius: 10px;
    }}
    QLineEdit, QComboBox {{
        background: {SOLID_INPUT_BG};
        color: {TEXT};
        border: 1px solid {SOLID_BORDER};
        border-radius: 8px;
        padding: 6px 10px;
        min-height: 30px;
        selection-background-color: #DCE4FF;
    }}
    QLineEdit:hover, QComboBox:hover {{
        border-color: #B8C0CE;
    }}
    QLineEdit:focus, QComboBox:focus {{
        border: 1px solid {SOLID_BORDER_FOCUS};
        background: #ffffff;
    }}
    QComboBox::drop-down {{
        border: none;
        width: 22px;
    }}
    QComboBox::down-arrow {{
        width: 8px;
        height: 8px;
    }}
    QComboBox QAbstractItemView {{
        background: #ffffff;
        border: 1px solid {SOLID_BORDER};
        selection-background-color: #EEF2FF;
        selection-color: {ACCENT};
        outline: 0;
        padding: 4px;
    }}
    QScrollArea#cardScroll {{
        background: transparent;
        border: none;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: #C5CBD6;
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #A8B0BD;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
"""

# 顶部悬浮 Toast 配色：bg / text / border
TOAST_STYLES = {
    "info": ("#EEF2FF", "#3D5AFE", "#C7D2FE"),
    "success": ("#ECFDF5", "#059669", "#A7F3D0"),
    "warning": ("#FFFBEB", "#B45309", "#FDE68A"),
    "error": ("#FEF2F2", "#DC2626", "#FECACA"),
}


class FloatingToast(QFrame):
    """顶部居中悬浮提示：不挤占主布局，自动消失，可手动关闭。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("floatingToast")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.hide()

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 10, 10)
        row.setSpacing(10)

        self._text = QLabel()
        self._text.setObjectName("toastText")
        self._text.setWordWrap(True)
        self._text.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        row.addWidget(self._text, stretch=1)

        close_btn = QPushButton("×")
        close_btn.setObjectName("toastClose")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setToolTip("关闭提示")
        close_btn.clicked.connect(self.dismiss)
        row.addWidget(close_btn, 0, Qt.AlignTop)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.dismiss)

        self._opacity = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity)
        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade.setDuration(180)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)

    def show_message(self, message: str, level: str = "info", duration_ms: int = 3200) -> None:
        """更新文案并显示；duration_ms=0 表示持续显示直到被下一条覆盖或手动关闭。"""
        bg, fg, border = TOAST_STYLES.get(level, TOAST_STYLES["info"])
        self.setStyleSheet(f"""
            QFrame#floatingToast {{
                background: {bg};
                border: 1px solid {border};
                border-radius: 12px;
            }}
            QLabel#toastText {{
                color: {fg};
                font-size: 13px;
                font-weight: 500;
                background: transparent;
            }}
        """)
        self._text.setText(message)
        self.adjustSize()
        self._reposition()
        self.raise_()

        self._hide_timer.stop()
        self._fade.stop()
        self._opacity.setOpacity(0.0)
        self.show()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

        if duration_ms > 0:
            self._hide_timer.start(duration_ms)

    def dismiss(self) -> None:
        """淡出后隐藏。"""
        self._hide_timer.stop()
        if not self.isVisible():
            return
        self._fade.stop()
        self._fade.setStartValue(self._opacity.opacity())
        self._fade.setEndValue(0.0)
        # 淡出结束后隐藏，避免残留可点区域
        try:
            self._fade.finished.disconnect()
        except (TypeError, RuntimeError):
            pass

        def _on_finished():
            self.hide()
            try:
                self._fade.finished.disconnect(_on_finished)
            except (TypeError, RuntimeError):
                pass

        self._fade.finished.connect(_on_finished)
        self._fade.start()

    def _reposition(self) -> None:
        """贴顶部居中，宽度随内容与父窗口自适应（偏宽，减少长文案换行）。"""
        parent = self.parentWidget()
        if parent is None:
            return
        margin = 16
        # 最大约 85% 窗宽，上限 720px；最小 360px
        max_w = max(360, min(720, int(parent.width() * 0.85) - margin * 2))
        self.setMaximumWidth(max_w)
        self.setMinimumWidth(0)
        self._text.setMaximumWidth(max_w - 56)
        self.adjustSize()
        hint = self.sizeHint()
        w = min(max(hint.width(), 360), max_w)
        self.setFixedSize(w, max(hint.height(), 44))
        x = (parent.width() - w) // 2
        y = margin
        self.move(x, y)


class NodeCard(QFrame):
    """单个节点卡片：单击切换，右侧测速。"""

    activated = Signal(str)
    latency_test_requested = Signal(str)

    def __init__(self, node_name: str, parent=None):
        super().__init__(parent)
        self.node_name = node_name
        self._is_active = False
        self._health = NodeHealth.UNKNOWN
        self.setObjectName("nodeCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        self._name_label = QLabel(node_name)
        self._name_label.setWordWrap(True)
        self._name_label.setStyleSheet("font-size: 13px; font-weight: 600;")
        top_row.addWidget(self._name_label, stretch=1)

        self._badge = QLabel("使用中")
        self._badge.setStyleSheet(f"""
            QLabel {{
                background: {ACCENT};
                color: #ffffff;
                border-radius: 8px;
                padding: 2px 8px;
                font-size: 10px;
                font-weight: 600;
            }}
        """)
        self._badge.hide()
        top_row.addWidget(self._badge)
        layout.addLayout(top_row)

        bottom_row = QHBoxLayout()
        self._latency_label = QLabel("未测试")
        self._latency_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        bottom_row.addWidget(self._latency_label, stretch=1)

        test_btn = QPushButton("测速")
        test_btn.setFixedSize(44, 22)
        test_btn.setCursor(Qt.PointingHandCursor)
        test_btn.setStyleSheet("font-size: 10px; padding: 0 4px; min-height: 0;")
        # 阻止测速按钮触发卡片单击切换
        test_btn.clicked.connect(lambda: self.latency_test_requested.emit(self.node_name))
        bottom_row.addWidget(test_btn)
        layout.addLayout(bottom_row)

        self._apply_style()

    def set_active(self, active: bool) -> None:
        self._is_active = active
        self._badge.setVisible(active)
        self._apply_style()

    def set_latency_display(self, text: str, health: str) -> None:
        color_map = {
            NodeHealth.OK: OK_COLOR,
            NodeHealth.SLOW: WARN_COLOR,
            NodeHealth.TIMEOUT: MUTE_COLOR,
            NodeHealth.TESTING: ACCENT,
            NodeHealth.UNKNOWN: TEXT_MUTED,
            NodeHealth.META: TEXT_MUTED,
        }
        color = color_map.get(health, TEXT_MUTED)
        self._health = health
        self._latency_label.setText(text)
        self._latency_label.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 600;")
        self._apply_style(health)

    def _apply_style(self, health: str | None = None) -> None:
        health = self._health if health is None else health
        if self._is_active:
            border, bg = ACCENT, "#EEF2FF"
        elif health == NodeHealth.TIMEOUT:
            border, bg = MUTE_COLOR, "#FEF2F2"
        elif health == NodeHealth.SLOW:
            border, bg = WARN_COLOR, "#FFFBEB"
        elif health == NodeHealth.OK:
            border, bg = "#86EFAC", "#F0FDF4"
        else:
            border, bg = SOLID_BORDER, "#ffffff"

        self.setStyleSheet(f"""
            QFrame#nodeCard {{
                background: {bg};
                border: 2px solid {border};
                border-radius: 12px;
            }}
            QFrame#nodeCard:hover {{
                border-color: {ACCENT};
            }}
        """)

    def mousePressEvent(self, event):
        # 单击切换节点（对齐 Clash Verge）
        if event.button() == Qt.LeftButton:
            self.activated.emit(self.node_name)
            event.accept()
            return
        super().mousePressEvent(event)


class NodeCardGrid(QWidget):
    """节点卡片网格容器（三列布局）。"""

    COLUMNS = 3

    node_activated = Signal(str)
    test_node_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cards: dict[str, NodeCard] = {}
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(4, 4, 4, 4)
        self._grid.setSpacing(10)
        self._grid.setAlignment(Qt.AlignTop)

    def set_nodes(self, nodes: list[str], active_node: str) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self._cards.clear()

        for index, node in enumerate(nodes):
            card = NodeCard(node)
            card.set_active(node == active_node)
            card.activated.connect(self.node_activated.emit)
            card.latency_test_requested.connect(self.test_node_requested.emit)
            row, col = divmod(index, self.COLUMNS)
            self._grid.addWidget(card, row, col)
            self._cards[node] = card

        # 空列表时给出占位提示
        if not nodes:
            empty = QLabel("暂无可用节点，请点击下方「重新同步」")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color: {TEXT_MUTED}; padding: 40px;")
            self._grid.addWidget(empty, 0, 0, 1, self.COLUMNS)

    def update_card(self, node_name: str, latency_text: str, health: str, active_node: str) -> None:
        card = self._cards.get(node_name)
        if card is None:
            return
        card.set_active(node_name == active_node)
        card.set_latency_display(latency_text, health)

    def refresh_active_state(self, active_node: str) -> None:
        for name, card in self._cards.items():
            card.set_active(name == active_node)

    def card_names(self) -> list[str]:
        return list(self._cards.keys())


class ProxyPanelDialog(QDialog):
    """代理控制窗口（Verge 风格，不暴露订阅）。"""

    proxy_display_changed = Signal()

    def __init__(self, proxy_manager: ProxyManager, parent=None):
        super().__init__(parent)
        self.proxy_manager = proxy_manager
        self.setWindowTitle("代理")
        self.setModal(False)
        self.resize(880, 740)
        self.setMinimumSize(760, 640)
        self.setStyleSheet(PANEL_STYLE)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)

        self._card_grid = NodeCardGrid()
        self._status_label = QLabel()
        self._toggle_btn = QPushButton()
        self._reinit_btn = QPushButton("重新同步")
        self._test_all_btn = QPushButton("测试全部延迟")
        self._mode_buttons: dict[str, QPushButton] = {}
        self._filter_edit = QLineEdit()
        self._sort_combo = QComboBox()
        self._all_nodes: list[str] = []
        self._selecting = False
        self._pending_select_node: str | None = None
        self._batch_testing = False
        self._batch_pending = 0
        self._reinit_pending = False
        # 底部悬浮提示（不占用布局）
        self._toast = FloatingToast(self)

        self._build_ui()
        self._reload_nodes()
        self._sync_from_manager()

        pm = self.proxy_manager
        pm.proxies_updated.connect(self._on_proxies_updated, Qt.ConnectionType.QueuedConnection)
        pm.status_changed.connect(self._sync_from_manager, Qt.ConnectionType.QueuedConnection)
        pm.proxies_updated.connect(self._sync_from_manager, Qt.ConnectionType.QueuedConnection)
        pm.latency_updated.connect(self._on_latency_updated, Qt.ConnectionType.QueuedConnection)
        pm.node_health_changed.connect(self._on_node_health_changed, Qt.ConnectionType.QueuedConnection)
        pm.proxy_toggled.connect(self._on_proxy_toggled, Qt.ConnectionType.QueuedConnection)
        pm.error_occurred.connect(self._on_manager_error, Qt.ConnectionType.QueuedConnection)
        pm.operation_progress.connect(self._on_operation_progress, Qt.ConnectionType.QueuedConnection)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(14)

        # 顶栏：标题 + 模式切换（对齐 Verge proxies 页头）
        header = QHBoxLayout()
        title = QLabel("代理")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch()

        mode_frame = QFrame()
        mode_frame.setObjectName("modeGroup")
        mode_layout = QHBoxLayout(mode_frame)
        mode_layout.setContentsMargins(4, 4, 4, 4)
        mode_layout.setSpacing(2)
        mode_group = QButtonGroup(self)
        mode_group.setExclusive(True)
        for mode, label in ProxyManager.MODE_LABELS.items():
            btn = QPushButton(label)
            btn.setObjectName("modeBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(f"切换为「{label}」模式")
            btn.clicked.connect(lambda checked=False, m=mode: self._on_mode_changed(m))
            mode_group.addButton(btn)
            self._mode_buttons[mode] = btn
            mode_layout.addWidget(btn)
        header.addWidget(mode_frame)
        root.addLayout(header)

        # 状态与开关卡片
        hero = QFrame()
        hero.setObjectName("heroCard")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(16, 14, 16, 14)
        hero_layout.setSpacing(12)

        status_title = QLabel("连接状态")
        status_title.setObjectName("sectionTitle")
        hero_layout.addWidget(status_title)
        self._status_label.setObjectName("statusValue")
        self._status_label.setWordWrap(True)
        hero_layout.addWidget(self._status_label)

        toggle_row = QHBoxLayout()
        self._toggle_btn.setCursor(Qt.PointingHandCursor)
        self._toggle_btn.clicked.connect(self._on_toggle_proxy)
        toggle_row.addWidget(self._toggle_btn)
        toggle_row.addStretch()
        hero_layout.addLayout(toggle_row)
        root.addWidget(hero)

        # 节点列表卡片
        list_card = QFrame()
        list_card.setObjectName("listCard")
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(16, 14, 16, 14)
        list_layout.setSpacing(10)

        list_header = QHBoxLayout()
        nodes_title = QLabel("节点")
        nodes_title.setObjectName("sectionTitle")
        list_header.addWidget(nodes_title)
        list_header.addStretch()

        self._filter_edit.setPlaceholderText("过滤节点名称…")
        self._filter_edit.setFixedWidth(180)
        self._filter_edit.textChanged.connect(self._apply_filter_sort)
        list_header.addWidget(self._filter_edit)

        self._sort_combo.addItem("默认排序", "default")
        self._sort_combo.addItem("延迟从低到高", "delay_asc")
        self._sort_combo.addItem("延迟从高到低", "delay_desc")
        self._sort_combo.addItem("名称 A-Z", "name")
        self._sort_combo.currentIndexChanged.connect(self._apply_filter_sort)
        list_header.addWidget(self._sort_combo)

        self._test_all_btn.setCursor(Qt.PointingHandCursor)
        self._test_all_btn.setToolTip("并发测试当前列表全部节点延迟")
        self._test_all_btn.clicked.connect(self._on_test_all)
        list_header.addWidget(self._test_all_btn)
        list_layout.addLayout(list_header)

        hint = QLabel("单击卡片切换节点 · 延迟颜色：绿=畅通 / 橙=较慢 / 红=超时")
        hint.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        list_layout.addWidget(hint)

        card_scroll = QScrollArea()
        card_scroll.setObjectName("cardScroll")
        card_scroll.setWidgetResizable(True)
        card_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        card_scroll.setMinimumHeight(420)
        card_scroll.setWidget(self._card_grid)
        list_layout.addWidget(card_scroll, stretch=1)
        root.addWidget(list_card, stretch=1)

        self._card_grid.node_activated.connect(self._select_node)
        self._card_grid.test_node_requested.connect(self._on_test_node)

        # 底栏：重新同步（含刷新+重启）与关闭；去掉重复的「刷新节点」
        footer = QHBoxLayout()
        footer.addStretch()
        self._reinit_btn.setCursor(Qt.PointingHandCursor)
        self._reinit_btn.setToolTip("重新拉取配置并重启内核（网络异常或节点列表过期时使用）")
        self._reinit_btn.clicked.connect(self._on_reinit)
        footer.addWidget(self._reinit_btn)
        close_btn = QPushButton("关闭")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    # ---- 操作提示（顶部悬浮 Toast）----

    def _show_notice(self, message: str, level: str = "info", duration_ms: int = 3200) -> None:
        """顶部悬浮提示：不推挤布局，成功/失败自动消失，进度类可持续显示。"""
        self._toast.show_message(message, level, duration_ms)

    def _hide_notice(self) -> None:
        self._toast.dismiss()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # 窗口变化时保持 Toast 贴顶居中
        if self._toast.isVisible():
            self._toast._reposition()

    def _on_reinit(self) -> None:
        # 「重新同步」= 原「重新初始化」，已合并掉轻量「刷新节点」
        self._reinit_pending = True
        self._reinit_btn.setEnabled(False)
        self._show_notice("正在重新同步配置并重启内核，请稍候…", "info", 0)
        self.proxy_manager.reinitialize_async()
        self._sync_from_manager()

    def _on_manager_error(self, message: str) -> None:
        self._reinit_pending = False
        self._show_notice(f"失败：{message}", "error", 6000)
        self._sync_from_manager()

    def _on_operation_progress(self, message: str) -> None:
        """内核长耗时步骤的进度提示（开启代理/优化节点/连通检测）。"""
        # duration=0 表示保持显示，直到下一条进度或成功提示覆盖
        level = "success" if ("正常" in message or "已自动修复" in message) else "info"
        duration = 3500 if level == "success" else 0
        self._show_notice(message, level, duration)
        self._sync_from_manager()

    def showEvent(self, event):
        super().showEvent(event)
        # 打开面板时静默刷新内核状态；用户可见操作用「重新同步」
        self.proxy_manager.refresh_async()
        self._reload_nodes()
        self._sync_from_manager()

    def _on_proxy_toggled(self, enabled: bool) -> None:
        self._sync_from_manager()
        if enabled:
            node = self.proxy_manager.active_node or "未选节点"
            # 先告诉用户「开关已成功」；后续连通优化会由 progress 覆盖
            self._show_notice(
                f"已开启系统代理（端口 {getattr(self.proxy_manager, 'mixed_port', '')}）· 当前节点：{node}",
                "success",
                3500,
            )
        else:
            self._show_notice("已关闭系统代理", "success", 2500)

    def _on_toggle_proxy(self) -> None:
        enabling = not self.proxy_manager.is_proxy_enabled
        self._toggle_btn.setEnabled(False)
        # 立即反馈点击成功，再等待后台完成
        self._show_notice(
            "正在开启系统代理…" if enabling else "正在关闭系统代理…",
            "info",
            0,
        )
        self.proxy_manager.toggle_proxy_async()

    def _on_proxies_updated(self) -> None:
        self._reload_nodes()
        # 若刚点了切换节点，给出成功反馈
        pending = self._pending_select_node
        if pending and self.proxy_manager.active_node == pending:
            self._show_notice(f"已切换节点：{pending}", "success")
            self._pending_select_node = None
        # 重新同步完成
        if self._reinit_pending and self.proxy_manager.is_ready:
            self._reinit_pending = False
            count = len(self._all_nodes)
            self._show_notice(f"重新同步完成，共 {count} 个节点", "success", 4000)

    def _sync_from_manager(self) -> None:
        enabled = self.proxy_manager.is_proxy_enabled
        core_ok = self.proxy_manager.is_core_running
        self._toggle_btn.setText("关闭系统代理" if enabled else "启用系统代理")
        self._toggle_btn.setObjectName("danger" if enabled else "primary")
        self._toggle_btn.style().unpolish(self._toggle_btn)
        self._toggle_btn.style().polish(self._toggle_btn)
        self._toggle_btn.setEnabled(self.proxy_manager.is_configured)

        ready = self.proxy_manager.is_ready
        mode = ProxyManager.MODE_LABELS.get(self.proxy_manager.current_mode, "-")
        node = self.proxy_manager.active_node or "-"
        latency = self.proxy_manager.get_node_latency_text(node) if node != "-" else "-"
        health = self.proxy_manager.active_node_health
        mixed_port = getattr(self.proxy_manager, "mixed_port", "")

        if not self.proxy_manager.is_configured:
            status = "未配置"
        elif not ready:
            status = self.proxy_manager.status_text
        elif enabled:
            status = f"系统代理已开启 · {node}（{latency}）"
        else:
            status = f"内核就绪，系统代理未开启 · 当前节点 {node}（{latency}）"

        health_hint = {
            NodeHealth.TIMEOUT: " · 当前节点超时",
            NodeHealth.SLOW: " · 当前节点较慢",
            NodeHealth.UNSELECTED: " · 未选择节点",
            NodeHealth.TESTING: " · 测速中",
        }.get(health, "")

        port_hint = f"    端口：{mixed_port}" if mixed_port else ""
        self._status_label.setText(
            f"{status}{health_hint}\n"
            f"模式：{mode}    内核：{'运行中' if core_ok else '未运行'}{port_hint}"
        )

        for mode_key, btn in self._mode_buttons.items():
            btn.setChecked(self.proxy_manager.current_mode == mode_key)
            btn.setEnabled(ready and core_ok)

        # 重新同步进行中时禁用按钮，避免连点
        busy = (not ready) and self.proxy_manager.is_configured
        self._reinit_btn.setEnabled(self.proxy_manager.is_configured and not busy)
        self._test_all_btn.setEnabled(ready and core_ok and not self._batch_testing)

        self._card_grid.refresh_active_state(self.proxy_manager.active_node)
        self.proxy_display_changed.emit()

    def _get_active_group(self):
        """获取当前代理组（不向用户暴露组切换/订阅概念）。"""
        group_name = self.proxy_manager.active_group
        if not group_name:
            return None
        return next((g for g in self.proxy_manager.groups if g.name == group_name), None)

    def _reload_nodes(self) -> None:
        group = self._get_active_group()
        if group is None:
            self._all_nodes = []
            self._card_grid.set_nodes([], "")
            return
        self._all_nodes = list(group.nodes)
        self._apply_filter_sort()

    def _apply_filter_sort(self) -> None:
        """按过滤词与排序规则重建节点网格。"""
        keyword = self._filter_edit.text().strip().lower()
        nodes = [n for n in self._all_nodes if keyword in n.lower()] if keyword else list(self._all_nodes)

        sort_key = self._sort_combo.currentData()
        if sort_key == "name":
            nodes.sort(key=lambda n: n.lower())
        elif sort_key in ("delay_asc", "delay_desc"):
            # 未测 / 超时排到最后
            def delay_rank(name: str) -> tuple:
                ms = self.proxy_manager.get_node_latency_ms(name)
                health = self.proxy_manager.get_node_health(name)
                if ms is None or health == NodeHealth.TIMEOUT:
                    return (1, 10_000_000)
                return (0, ms)

            reverse = sort_key == "delay_desc"
            nodes.sort(key=delay_rank, reverse=reverse)

        active = self.proxy_manager.active_node
        self._card_grid.set_nodes(nodes, active)
        self._refresh_card_latencies()

    def _refresh_card_latencies(self) -> None:
        active = self.proxy_manager.active_node
        for node in self._card_grid.card_names():
            health = self.proxy_manager.get_node_health(node)
            if not self.proxy_manager.is_testable_node(node):
                health = NodeHealth.META
            text = self.proxy_manager.get_node_latency_text(node)
            self._card_grid.update_card(node, text, health, active)

    def _on_latency_updated(self, node_name: str, _delay: int, health: str) -> None:
        text = self.proxy_manager.get_node_latency_text(node_name)
        self._card_grid.update_card(
            node_name, text, health, self.proxy_manager.active_node
        )
        self._sync_from_manager()
        # 单节点测速结束提示（批量测速另有汇总）
        if not self._batch_testing:
            if health == NodeHealth.TESTING:
                return
            if health == NodeHealth.TIMEOUT:
                self._show_notice(f"测速完成：{node_name} · 超时", "warning")
            elif health == NodeHealth.OK:
                self._show_notice(f"测速完成：{node_name} · {text}", "success")
            elif health == NodeHealth.SLOW:
                self._show_notice(f"测速完成：{node_name} · {text}（较慢）", "warning")
            else:
                self._show_notice(f"测速完成：{node_name} · {text}", "info")
        else:
            # 批量测速：只在最终结果（非 testing）时计数，避免重复扣减
            if health != NodeHealth.TESTING:
                self._batch_pending = max(0, self._batch_pending - 1)

    def _on_node_health_changed(self) -> None:
        self._refresh_card_latencies()
        # 批量测速全部完成时给出汇总
        if self._batch_testing and self._batch_pending <= 0:
            self._batch_testing = False
            self._test_all_btn.setEnabled(True)
            group = self._get_active_group()
            ok = slow = timeout = 0
            if group:
                for node in group.nodes:
                    if not self.proxy_manager.is_testable_node(node):
                        continue
                    h = self.proxy_manager.get_node_health(node)
                    if h == NodeHealth.OK:
                        ok += 1
                    elif h == NodeHealth.SLOW:
                        slow += 1
                    elif h == NodeHealth.TIMEOUT:
                        timeout += 1
            self._show_notice(
                f"全部测速完成：畅通 {ok} · 较慢 {slow} · 超时 {timeout}",
                "success" if timeout == 0 else "warning",
                4500,
            )
            self._sync_from_manager()

    def _select_node(self, node_name: str) -> None:
        if self._selecting:
            return
        group_name = self.proxy_manager.active_group
        if not group_name:
            self._show_notice("无法切换：尚未加载节点组", "warning")
            return
        if node_name == self.proxy_manager.active_node:
            self._show_notice(f"当前已在使用：{node_name}", "info", 2000)
            return
        self._selecting = True
        try:
            self._pending_select_node = node_name
            self._card_grid.refresh_active_state(node_name)
            self._show_notice(f"正在切换节点：{node_name}…", "info", 0)
            if not self.proxy_manager.select_node(group_name, node_name):
                self._pending_select_node = None
                self._show_notice(f"切换失败：{node_name}", "error")
                self._card_grid.refresh_active_state(self.proxy_manager.active_node)
        finally:
            self._selecting = False

    def _on_test_node(self, node_name: str) -> None:
        if not self.proxy_manager.is_core_running:
            self._show_notice("内核未运行，无法测速", "warning")
            return
        if not self.proxy_manager.is_testable_node(node_name):
            self._show_notice(f"「{node_name}」无需测速", "info", 2000)
            return
        self._show_notice(f"正在测速：{node_name}…", "info", 0)
        self.proxy_manager.test_node_latency_async(node_name)

    def _on_test_all(self) -> None:
        group = self._get_active_group()
        if group is None:
            self._show_notice("暂无节点可测速", "warning")
            return
        if not self.proxy_manager.is_core_running:
            self._show_notice("内核未运行，无法测速", "warning")
            return
        testable = [n for n in group.nodes if self.proxy_manager.is_testable_node(n)]
        if not testable:
            self._show_notice("没有可测速的节点", "warning")
            return
        self._batch_testing = True
        self._batch_pending = len(testable)
        self._test_all_btn.setEnabled(False)
        self._show_notice(f"正在测试全部延迟（共 {len(testable)} 个）…", "info", 0)
        self.proxy_manager.test_nodes_batch_async(testable)

    def _on_mode_changed(self, mode: str) -> None:
        label = ProxyManager.MODE_LABELS.get(mode, mode)
        if self.proxy_manager.current_mode == mode:
            self._show_notice(f"当前已是「{label}」模式", "info", 2000)
            return
        self._show_notice(f"正在切换为「{label}」模式…", "info", 0)
        if self.proxy_manager.set_mode(mode):
            self._sync_from_manager()
            self._show_notice(f"已切换为「{label}」模式", "success")
        else:
            self._show_notice(f"切换「{label}」模式失败", "error")
            self._sync_from_manager()

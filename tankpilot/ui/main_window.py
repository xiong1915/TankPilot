"""Main desktop shell window for TankPilot (sidebar navigation, shortcuts, status bar, close protection)."""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from tankpilot import __version__
from tankpilot.engine.runner import RunnerStatusSnapshot
from tankpilot.ui.theme import apply_theme, load_app_icon
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets.common import (
    ConfirmDialog,
    EmptyStateWidget,
    SourceModeBadge,
    StatusBadge,
    ToastBanner,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PageSpec:
    key: str
    title: str
    class_name: str
    description: str


PAGE_SPECS: tuple[PageSpec, ...] = (
    PageSpec("dashboard", "总览仪表盘", "DashboardPage", "运行状态、授权摘要、收益概览与快捷启动"),
    PageSpec("tasks_config", "任务与模式配置", "TasksConfigPage", "5 种任务模式、停止条件、定时启动与模板热加载"),
    PageSpec("run_control", "运行控制", "RunControlPage", "目标窗口绑定、启停控制、实时场景与状态机遥测"),
    PageSpec("stats", "数据统计", "StatsPage", "日/周/月统计、模式收益拆解与 CSV 导出"),
    PageSpec("logs", "实时日志", "LogsPage", "脱敏实时运行日志与级别过滤"),
    PageSpec("license", "授权管理", "LicensePage", "激活码绑定、设备指纹摘要与在线/离线宽限状态"),
    PageSpec("settings", "软件设置", "SettingsPage", "主题、捕获后端、帧率、低资源模式与诊断配额"),
    PageSpec("about_update", "关于与更新", "AboutUpdatePage", "用户协议回看、Ed25519 安全更新与诊断包导出"),
)

_STATE_LABELS: dict[str, tuple[str, str]] = {
    "IDLE": ("空闲", "neutral"),
    "CHECKING_LICENSE": ("校验授权", "info"),
    "FINDING_WINDOW": ("查找窗口", "info"),
    "LOBBY": ("大厅就绪", "accent"),
    "ENTERING_QUEUE": ("进入队列", "info"),
    "MATCHMAKING": ("匹配中", "info"),
    "IN_BATTLE": ("战斗中", "success"),
    "BATTLE_SETTLEMENT": ("对局结算", "accent"),
    "CLAIMING_REWARDS": ("领取奖励", "accent"),
    "HANDLING_POPUP": ("处理弹窗", "warning"),
    "RECOVERING": ("异常恢复", "warning"),
    "PAUSED": ("已暂停", "warning"),
    "STOPPING": ("正在停止", "warning"),
    "EMERGENCY_STOPPED": ("紧急停止", "danger"),
    "FAULTED": ("异常故障", "danger"),
}


class _PlaceholderPage(QWidget):
    """Graceful placeholder mounted ONLY when tankpilot.ui.pages.<Class> is absent."""

    def __init__(self, spec: PageSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        badge_row = QHBoxLayout()
        badge = StatusBadge("模块未接入 (M6B 待加载)", "warning")
        badge.setToolTip(f"等待 tankpilot.ui.pages.{spec.class_name} 实现后自动挂载")
        badge_row.addWidget(badge)
        badge_row.addStretch(1)
        layout.addLayout(badge_row)

        empty = EmptyStateWidget(
            title=f"{spec.title}",
            description=f"{spec.description}\n当前仅显示占位视图（tankpilot.ui.pages.{spec.class_name} 尚未存在）。",
            symbol="◫",
        )
        layout.addWidget(empty, 1)


class MainWindow(QMainWindow):
    """Primary TankPilot desktop window with 8-page sidebar, top bar, shortcuts, and tray alerts."""

    def __init__(
        self,
        controller: TankPilotController,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self._nav_buttons: list[QPushButton] = []
        self._pages: dict[str, QWidget] = {}
        self._shortcuts: list[QShortcut] = []
        self._tray_icon: QSystemTrayIcon | None = None

        self.setObjectName("MainWindow")
        self.setWindowTitle(f"TankPilot 巅峰坦克助手 v{__version__}")
        self.setMinimumSize(1080, 700)
        self.resize(1280, 820)

        icon = load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        self._build_ui()
        self._mount_pages()
        self._setup_shortcuts()
        self._setup_tray(icon)
        self._connect_signals()

        self.apply_theme(self.controller.app_config.theme)
        self.select_page(0)
        self._refresh_top_badges()

    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("RootWidget")
        self.setCentralWidget(root)

        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Left Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(220)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(14, 18, 14, 14)
        side_layout.setSpacing(6)

        brand_title = QLabel("TankPilot")
        brand_title.setObjectName("AppBrandTitle")
        side_layout.addWidget(brand_title)

        brand_sub = QLabel(f"v{__version__} · 本地视觉助手")
        brand_sub.setObjectName("AppBrandSubtitle")
        side_layout.addWidget(brand_sub)
        side_layout.addSpacing(12)

        for idx, spec in enumerate(PAGE_SPECS):
            btn = QPushButton(f"{spec.title}")
            btn.setObjectName("NavButton")
            btn.setProperty("active", "false")
            btn.setToolTip(f"{spec.description} (Ctrl+{idx + 1})")
            btn.clicked.connect(lambda _checked=False, i=idx: self.select_page(i))
            side_layout.addWidget(btn)
            self._nav_buttons.append(btn)

        self.capture_window = None
        self.capture_btn = QPushButton("素材采集")
        self.capture_btn.clicked.connect(self.open_capture)
        side_layout.addWidget(self.capture_btn)
        side_layout.addStretch(1)

        # Sidebar footer shortcut hint
        hint_lbl = QLabel("快捷键\nCtrl+1..8 切换页面\nCtrl+Shift+S 启动/暂停\nCtrl+Shift+X 紧急停止\nCtrl+T 切换主题")
        hint_lbl.setObjectName("SubtleLabel")
        side_layout.addWidget(hint_lbl)
        outer.addWidget(sidebar)

        # Right content area
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        # Top status bar
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_bar.setFixedHeight(58)
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(20, 8, 20, 8)
        top_layout.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.page_title_label = QLabel(PAGE_SPECS[0].title)
        self.page_title_label.setObjectName("PageTitle")
        title_col.addWidget(self.page_title_label)

        self.page_subtitle_label = QLabel(PAGE_SPECS[0].description)
        self.page_subtitle_label.setObjectName("SubtleLabel")
        title_col.addWidget(self.page_subtitle_label)
        top_layout.addLayout(title_col, 1)

        self.source_badge = SourceModeBadge(self.controller.get_source_mode())
        top_layout.addWidget(self.source_badge)

        self.license_badge = StatusBadge("授权检查中", "neutral")
        top_layout.addWidget(self.license_badge)

        self.engine_badge = StatusBadge("空闲", "neutral")
        top_layout.addWidget(self.engine_badge)

        self.theme_toggle_btn = QPushButton("浅色模式" if self.controller.app_config.theme == "dark" else "深色模式")
        self.theme_toggle_btn.setToolTip("切换深色/浅色主题 (Ctrl+T)")
        self.theme_toggle_btn.clicked.connect(self.controller.toggle_theme)
        top_layout.addWidget(self.theme_toggle_btn)

        self.emergency_stop_btn = QPushButton("紧急停止 (Ctrl+Shift+X)")
        self.emergency_stop_btn.setObjectName("DangerButton")
        self.emergency_stop_btn.setToolTip("立即中断所有待执行操作并释放输入控制状态")
        self.emergency_stop_btn.clicked.connect(self._on_emergency_stop_clicked)
        top_layout.addWidget(self.emergency_stop_btn)

        right_col.addWidget(top_bar)

        # Toast banner container + Stacked pages
        content_wrap = QWidget()
        content_layout = QVBoxLayout(content_wrap)
        content_layout.setContentsMargins(18, 12, 18, 14)
        content_layout.setSpacing(10)

        self.toast_banner = ToastBanner()
        content_layout.addWidget(self.toast_banner)

        self.page_stack = QStackedWidget()
        content_layout.addWidget(self.page_stack, 1)

        right_col.addWidget(content_wrap, 1)
        outer.addLayout(right_col, 1)

    def _mount_pages(self) -> None:
        pages_mod: Any = None
        try:
            pages_mod = importlib.import_module("tankpilot.ui.pages")
        except ImportError:
            pages_mod = None
        except Exception as exc:
            logger.warning("Failed importing tankpilot.ui.pages: %s", exc)
            pages_mod = None

        for spec in PAGE_SPECS:
            widget: QWidget | None = None
            if pages_mod is not None:
                page_cls = getattr(pages_mod, spec.class_name, None)
                if page_cls is not None:
                    try:
                        widget = page_cls(self.controller, self)
                    except TypeError:
                        widget = page_cls(self.controller)
            if widget is None:
                widget = _PlaceholderPage(spec, self)
            self._pages[spec.key] = widget
            self.page_stack.addWidget(widget)

    def _setup_shortcuts(self) -> None:
        for idx in range(len(PAGE_SPECS)):
            sc = QShortcut(QKeySequence(f"Ctrl+{idx + 1}"), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(lambda i=idx: self.select_page(i))
            self._shortcuts.append(sc)

        sc_toggle = QShortcut(QKeySequence("Ctrl+Shift+S"), self)
        sc_toggle.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_toggle.activated.connect(self._on_start_pause_shortcut)
        self._shortcuts.append(sc_toggle)

        sc_estop = QShortcut(QKeySequence("Ctrl+Shift+X"), self)
        sc_estop.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_estop.activated.connect(self._on_emergency_stop_clicked)
        self._shortcuts.append(sc_estop)

        sc_theme = QShortcut(QKeySequence("Ctrl+T"), self)
        sc_theme.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_theme.activated.connect(self.controller.toggle_theme)
        self._shortcuts.append(sc_theme)

    def _setup_tray(self, icon: Any) -> None:
        try:
            if QSystemTrayIcon.isSystemTrayAvailable() and not icon.isNull():
                tray = QSystemTrayIcon(icon, self)
                tray.setToolTip("TankPilot 巅峰坦克助手")
                tray.show()
                self._tray_icon = tray
        except Exception as exc:
            logger.debug("QSystemTrayIcon unavailable: %s", exc)
            self._tray_icon = None

    def _connect_signals(self) -> None:
        self.controller.state_changed.connect(self._on_state_changed)
        self.controller.license_changed.connect(self._on_license_changed)
        self.controller.source_mode_changed.connect(self._on_source_mode_changed)
        self.controller.theme_changed.connect(self.apply_theme)
        self.controller.toast_requested.connect(self._on_toast_requested)
        self.controller.run_finished.connect(self._on_run_finished)
        self.controller.quit_requested.connect(self._on_quit_requested)

    def select_page(self, index: int) -> None:
        if index < 0 or index >= len(PAGE_SPECS):
            return
        self.page_stack.setCurrentIndex(index)
        spec = PAGE_SPECS[index]
        self.page_title_label.setText(spec.title)
        self.page_subtitle_label.setText(spec.description)
        for i, btn in enumerate(self._nav_buttons):
            active = "true" if i == index else "false"
            if btn.property("active") != active:
                btn.setProperty("active", active)
                style = btn.style()
                if style is not None:
                    style.unpolish(btn)
                    style.polish(btn)
                btn.update()

    def get_page(self, key: str) -> QWidget | None:
        return self._pages.get(key)

    def apply_theme(self, theme_mode: str) -> None:
        mode = "light" if str(theme_mode).strip().lower() == "light" else "dark"
        apply_theme(self, mode)
        self.theme_toggle_btn.setText("浅色模式" if mode == "dark" else "深色模式")
        for page in self._pages.values():
            if hasattr(page, "apply_theme"):
                try:
                    page.apply_theme(mode)
                except Exception:
                    pass

    def _refresh_top_badges(self) -> None:
        self.source_badge.set_source_mode(self.controller.get_source_mode())
        self._on_license_changed(self.controller.get_license_status())
        self._on_state_changed(self.controller.get_runner_snapshot())

    def _on_source_mode_changed(self, source_mode: str) -> None:
        self.source_badge.set_source_mode(source_mode)

    def _on_license_changed(self, summary: dict[str, Any]) -> None:
        valid = bool(summary.get("valid", False))
        offline = bool(summary.get("offline_mode", False))
        code = str(summary.get("code", "UNLICENSED"))
        msg = str(summary.get("message", ""))
        if valid:
            if offline:
                self.license_badge.set_status("离线宽限中", "warning")
            else:
                self.license_badge.set_status("已授权", "success")
        elif code == "UNLICENSED":
            self.license_badge.set_status("未激活", "danger")
        else:
            self.license_badge.set_status(f"授权受限 ({code})", "danger")
        self.license_badge.setToolTip(msg)

    def _on_state_changed(self, snapshot: object) -> None:
        if not isinstance(snapshot, RunnerStatusSnapshot):
            return
        if snapshot.is_waiting_schedule:
            self.engine_badge.set_status(
                f"定时等待 ({int(snapshot.scheduled_remaining_s)}s)",
                "info",
            )
            return
        label, variant = _STATE_LABELS.get(snapshot.state, (snapshot.state, "neutral"))
        self.engine_badge.set_status(label, variant)  # type: ignore[arg-type]

    def _on_toast_requested(self, message: str, level: str) -> None:
        self.toast_banner.show_toast(message, level)  # type: ignore[arg-type]

    def _on_run_finished(self, summary: dict[str, Any]) -> None:
        notif = self.controller.task_config.end_notification
        app_cfg = self.controller.app_config
        status = str(summary.get("status", "stopped"))
        battles = int(summary.get("battles_total", 0))
        gold = int(summary.get("gold_delta", 0))
        exp = int(summary.get("exp_delta", 0))
        title = "TankPilot 任务已结束"
        body = f"状态: {status} | 场次: {battles} | 金币: {gold:+d} | 经验: {exp:+d}"

        if (notif.desktop_toast and app_cfg.end_notification_enabled) and self._tray_icon is not None:
            try:
                self._tray_icon.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, 4000)
            except Exception:
                pass

        if notif.sound_enabled or app_cfg.end_sound_enabled:
            try:
                QApplication.beep()
            except Exception:
                pass

    def _on_start_pause_shortcut(self) -> None:
        self.controller.toggle_start_pause()

    def _on_emergency_stop_clicked(self) -> None:
        self.controller.emergency_stop("ui_emergency_stop")

    def open_capture(self) -> None:
        from tankpilot.capture_tool.window import CaptureWindow

        window = self.capture_window
        if window is None or not window.isVisible():
            if window is not None:
                window.deleteLater()
            window = CaptureWindow(theme=self.controller.app_config.theme, auto_refresh_windows=False)
            window.setParent(self, Qt.WindowType.Window)
            self.capture_window = window
            window.auto_discover_window()
        window.showNormal()
        window.raise_()
        window.activateWindow()

    def _on_quit_requested(self) -> None:
        if self.capture_window is not None:
            self.capture_window.close()
            self.capture_window = None
        self.controller.shutdown()
        if self._tray_icon is not None:
            try:
                self._tray_icon.hide()
            except Exception:
                pass
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.controller.is_running():
            confirmed = ConfirmDialog.ask(
                self,
                "确认退出 TankPilot",
                "当前任务正在运行中，退出将安全停止任务并清理后台服务。确认退出吗？",
                confirm_text="停止并退出",
                cancel_text="继续运行",
                danger=True,
            )
            if not confirmed:
                event.ignore()
                return

        if self.capture_window is not None:
            self.capture_window.close()
            self.capture_window = None
        self.controller.shutdown()
        if self._tray_icon is not None:
            try:
                self._tray_icon.hide()
            except Exception:
                pass
        super().closeEvent(event)


__all__ = ["MainWindow", "PAGE_SPECS", "PageSpec"]

"""Guided Quick-Start Dashboard page for TankPilot."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tankpilot.core.config import VALID_TASK_MODES
from tankpilot.core.models import RunSession
from tankpilot.engine.metrics import MetricsSample
from tankpilot.engine.runner import RunnerStatusSnapshot
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets.common import (
    BadgeVariant,
    Card,
    CollapsibleSection,
    EmptyStateWidget,
    MetricStatCard,
    SourceModeBadge,
    StatusBadge,
)

_FSM_LABELS: dict[str, tuple[str, BadgeVariant]] = {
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

_MODE_LABELS: dict[str, str] = {
    "comprehensive": "综合托管",
    "gold_target": "金币目标",
    "exp_target": "经验目标",
    "daily_tasks": "日常任务",
    "custom": "自定义流程",
}

_SESSION_STATUS_LABELS: dict[str, str] = {
    "running": "运行中",
    "paused": "已暂停",
    "completed": "已完成",
    "stopped": "已停止",
    "emergency_stopped": "紧急停止",
    "faulted": "异常故障",
}

_QUICK_STOP_PRESETS: tuple[tuple[str, str, int, int], ...] = (
    ("manual", "不限 / 手动停", 0, 0),
    ("min_30", "运行 30 分钟", 0, 30),
    ("min_60", "运行 60 分钟", 0, 60),
    ("bat_10", "打满 10 局", 10, 0),
    ("bat_30", "打满 30 局", 30, 0),
)


def _format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class DashboardPage(QWidget):
    """引导式一键启动台：3 步启动前就绪区、原地快速激活、核心 KPI 与折叠遥测。"""

    navigate_requested = Signal(str)
    open_capture_requested = Signal()

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("DashboardPage")
        self._license_summary: dict[str, Any] = {}
        self._readiness: dict[str, Any] = {}
        self._activating_in_flight = False

        self._build_ui()
        self._connect_signals()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(2, 2, 6, 12)
        root.setSpacing(12)
        scroll.setWidget(container)

        # ------------------------------------------------------------------
        # 1. Top 3-Step Pre-flight Readiness Bar (Row 1: 3 cards, Row 2: inline activation)
        # ------------------------------------------------------------------
        readiness_wrap = QVBoxLayout()
        readiness_wrap.setSpacing(10)

        steps_grid = QGridLayout()
        steps_grid.setSpacing(10)
        for col in range(3):
            steps_grid.setColumnStretch(col, 1)

        # Step 1: License status
        self.lic_step_card = QFrame()
        self.lic_step_card.setObjectName("ReadinessCard")
        self.lic_step_card.setProperty("ready", "false")
        lic_lay = QVBoxLayout(self.lic_step_card)
        lic_lay.setContentsMargins(12, 10, 12, 10)
        lic_lay.setSpacing(6)

        lic_hdr = QHBoxLayout()
        lic_hdr.setSpacing(6)
        lic_step_num = QLabel("① 激活软件")
        lic_step_num.setObjectName("ReadinessStepBadge")
        lic_hdr.addWidget(lic_step_num)
        self.lic_step_badge = StatusBadge("检查中", "neutral")
        lic_hdr.addWidget(self.lic_step_badge)
        lic_hdr.addStretch(1)
        self.lic_manage_btn = QPushButton("管理")
        self.lic_manage_btn.setObjectName("GhostButton")
        self.lic_manage_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lic_manage_btn.clicked.connect(lambda: self.navigate_requested.emit("license"))
        lic_hdr.addWidget(self.lic_manage_btn)
        lic_lay.addLayout(lic_hdr)

        self.lic_step_detail = QLabel("正在检查授权状态...")
        self.lic_step_detail.setObjectName("MutedLabel")
        self.lic_step_detail.setWordWrap(True)
        lic_lay.addWidget(self.lic_step_detail, 1)
        steps_grid.addWidget(self.lic_step_card, 0, 0)

        # Step 2: Game Window
        self.win_step_card = QFrame()
        self.win_step_card.setObjectName("ReadinessCard")
        self.win_step_card.setProperty("ready", "false")
        win_lay = QVBoxLayout(self.win_step_card)
        win_lay.setContentsMargins(12, 10, 12, 10)
        win_lay.setSpacing(6)

        win_hdr = QHBoxLayout()
        win_hdr.setSpacing(6)
        win_step_num = QLabel("② 连接游戏窗口")
        win_step_num.setObjectName("ReadinessStepBadge")
        win_hdr.addWidget(win_step_num)
        self.win_step_badge = StatusBadge("自动查找", "neutral")
        win_hdr.addWidget(self.win_step_badge)
        win_hdr.addStretch(1)
        win_lay.addLayout(win_hdr)

        self.win_step_detail = QLabel("尚未连接：请先打开游戏，或点下方按钮检测")
        self.win_step_detail.setObjectName("MutedLabel")
        self.win_step_detail.setWordWrap(True)
        win_lay.addWidget(self.win_step_detail, 1)

        win_btn_row = QHBoxLayout()
        win_btn_row.setSpacing(6)
        self.auto_find_window_btn = QPushButton("检测游戏窗口")
        self.auto_find_window_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_find_window_btn.setToolTip("自动查找并连接正在运行的游戏或模拟窗口")
        self.auto_find_window_btn.clicked.connect(self._on_auto_find_window_clicked)
        win_btn_row.addWidget(self.auto_find_window_btn)

        self.launch_mock_btn = QPushButton("打开模拟窗口")
        self.launch_mock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.launch_mock_btn.setToolTip("打开内置模拟练习窗口，不操作真实游戏也能熟悉挂机流程")
        self.launch_mock_btn.clicked.connect(self.controller.launch_mock_game)
        win_btn_row.addWidget(self.launch_mock_btn)
        win_btn_row.addStretch(1)
        win_lay.addLayout(win_btn_row)
        steps_grid.addWidget(self.win_step_card, 0, 1)

        # Step 3: Current Plan (quick mode & quick stop)
        self.plan_step_card = QFrame()
        self.plan_step_card.setObjectName("ReadinessCard")
        self.plan_step_card.setProperty("ready", "true")
        plan_lay = QVBoxLayout(self.plan_step_card)
        plan_lay.setContentsMargins(12, 10, 12, 10)
        plan_lay.setSpacing(6)

        plan_hdr = QHBoxLayout()
        plan_hdr.setSpacing(6)
        plan_step_num = QLabel("③ 挂机设置")
        plan_step_num.setObjectName("ReadinessStepBadge")
        plan_hdr.addWidget(plan_step_num)
        self.plan_step_badge = StatusBadge("已就绪", "success")
        plan_hdr.addWidget(self.plan_step_badge)
        plan_hdr.addStretch(1)
        self.advanced_config_btn = QPushButton("高级配置")
        self.advanced_config_btn.setObjectName("GhostButton")
        self.advanced_config_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_config_btn.clicked.connect(lambda: self.navigate_requested.emit("tasks_config"))
        plan_hdr.addWidget(self.advanced_config_btn)
        plan_lay.addLayout(plan_hdr)

        combo_grid = QGridLayout()
        combo_grid.setSpacing(6)

        mode_lbl = QLabel("模式")
        mode_lbl.setObjectName("SubtleLabel")
        self.quick_mode_combo = QComboBox()
        self.quick_mode_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quick_mode_combo.setMinimumContentsLength(8)
        self.quick_mode_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for mode_key in VALID_TASK_MODES:
            self.quick_mode_combo.addItem(_MODE_LABELS.get(mode_key, mode_key), mode_key)
        self.quick_mode_combo.currentIndexChanged.connect(self._on_quick_mode_changed)
        combo_grid.addWidget(mode_lbl, 0, 0)
        combo_grid.addWidget(self.quick_mode_combo, 0, 1)

        stop_lbl = QLabel("停机")
        stop_lbl.setObjectName("SubtleLabel")
        self.quick_stop_combo = QComboBox()
        self.quick_stop_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.quick_stop_combo.setMinimumContentsLength(8)
        self.quick_stop_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for key, label, _bat, _mins in _QUICK_STOP_PRESETS:
            self.quick_stop_combo.addItem(label, key)
        self.quick_stop_combo.addItem("自定义分钟 / 局数...", "custom_stop")
        self.quick_stop_combo.currentIndexChanged.connect(self._on_quick_stop_combo_changed)
        combo_grid.addWidget(stop_lbl, 1, 0)
        combo_grid.addWidget(self.quick_stop_combo, 1, 1)
        combo_grid.setColumnStretch(1, 1)
        plan_lay.addLayout(combo_grid)

        # Inline custom stop target row (shown when custom_stop is picked)
        self.custom_stop_row = QWidget()
        custom_stop_lay = QHBoxLayout(self.custom_stop_row)
        custom_stop_lay.setContentsMargins(0, 0, 0, 0)
        custom_stop_lay.setSpacing(4)
        self.custom_stop_type_combo = QComboBox()
        self.custom_stop_type_combo.addItem("分钟", "minutes")
        self.custom_stop_type_combo.addItem("局数", "battles")
        self.custom_stop_value_spin = QSpinBox()
        self.custom_stop_value_spin.setRange(1, 1440)
        self.custom_stop_value_spin.setValue(45)
        self.custom_stop_apply_btn = QPushButton("应用")
        self.custom_stop_apply_btn.clicked.connect(self._on_custom_stop_applied)
        custom_stop_lay.addWidget(self.custom_stop_type_combo)
        custom_stop_lay.addWidget(self.custom_stop_value_spin, 1)
        custom_stop_lay.addWidget(self.custom_stop_apply_btn)
        self.custom_stop_row.setVisible(False)
        plan_lay.addWidget(self.custom_stop_row)

        # Plan notices & quick fix buttons (custom empty steps / real capture / delta=0)
        self.plan_notice_label = QLabel("")
        self.plan_notice_label.setObjectName("MutedLabel")
        self.plan_notice_label.setWordWrap(True)
        self.plan_notice_label.setVisible(False)
        plan_lay.addWidget(self.plan_notice_label)

        plan_fix_row = QHBoxLayout()
        plan_fix_row.setSpacing(6)
        self.goto_custom_steps_btn = QPushButton("去添加步骤")
        self.goto_custom_steps_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.goto_custom_steps_btn.clicked.connect(lambda: self.navigate_requested.emit("tasks_config"))
        self.goto_custom_steps_btn.setVisible(False)
        plan_fix_row.addWidget(self.goto_custom_steps_btn)

        self.open_capture_btn = QPushButton("打开素材采集")
        self.open_capture_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_capture_btn.clicked.connect(self.open_capture_requested.emit)
        self.open_capture_btn.setVisible(False)
        plan_fix_row.addWidget(self.open_capture_btn)
        plan_fix_row.addStretch(1)
        plan_lay.addLayout(plan_fix_row)

        steps_grid.addWidget(self.plan_step_card, 0, 2)
        readiness_wrap.addLayout(steps_grid)

        # Row 2: Full-width inline Quick Activation Bar (visible ONLY when unlicensed)
        self.quick_activate_bar = QFrame()
        self.quick_activate_bar.setObjectName("QuickActivateBar")
        act_lay = QHBoxLayout(self.quick_activate_bar)
        act_lay.setContentsMargins(14, 10, 14, 10)
        act_lay.setSpacing(8)

        act_title = QLabel("快速激活")
        act_title.setObjectName("CardTitle")
        act_lay.addWidget(act_title)

        self.quick_code_edit = QLineEdit()
        self.quick_code_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.quick_code_edit.setPlaceholderText("粘贴或输入激活码即可立即启用（默认掩码保护）")
        self.quick_code_edit.returnPressed.connect(self._on_quick_activate_clicked)
        act_lay.addWidget(self.quick_code_edit, 1)

        self.paste_code_btn = QPushButton("粘贴")
        self.paste_code_btn.setObjectName("GhostButton")
        self.paste_code_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.paste_code_btn.setToolTip("从剪贴板一键粘贴激活码")
        self.paste_code_btn.clicked.connect(self._on_paste_code_clicked)
        act_lay.addWidget(self.paste_code_btn)

        self.toggle_code_vis_btn = QPushButton("显示")
        self.toggle_code_vis_btn.setObjectName("GhostButton")
        self.toggle_code_vis_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_code_vis_btn.clicked.connect(self._on_toggle_code_visibility)
        act_lay.addWidget(self.toggle_code_vis_btn)

        self.quick_activate_btn = QPushButton("立即激活")
        self.quick_activate_btn.setObjectName("PrimaryButton")
        self.quick_activate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_activate_btn.clicked.connect(self._on_quick_activate_clicked)
        act_lay.addWidget(self.quick_activate_btn)

        self.license_detail_btn = QPushButton("授权详情")
        self.license_detail_btn.setObjectName("GhostButton")
        self.license_detail_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.license_detail_btn.clicked.connect(lambda: self.navigate_requested.emit("license"))
        act_lay.addWidget(self.license_detail_btn)

        self.quick_activate_bar.setVisible(False)
        readiness_wrap.addWidget(self.quick_activate_bar)
        root.addLayout(readiness_wrap)

        # ------------------------------------------------------------------
        # 2. Primary Action Hero Card
        # ------------------------------------------------------------------
        hero_card = QFrame()
        hero_card.setObjectName("HeroActionCard")
        hero_lay = QVBoxLayout(hero_card)
        hero_lay.setContentsMargins(16, 13, 16, 13)
        hero_lay.setSpacing(10)

        hero_hdr = QHBoxLayout()
        hero_hdr.setSpacing(8)
        hero_title = QLabel("开始挂机")
        hero_title.setObjectName("SectionTitle")
        hero_hdr.addWidget(hero_title)

        self.source_badge = SourceModeBadge(self.controller.get_source_mode())
        self.source_badge.setVisible(False)
        self.template_badge = StatusBadge("模板检查中", "neutral")
        self.template_badge.setVisible(False)

        self.status_badge = StatusBadge("空闲", "neutral")
        hero_hdr.addWidget(self.status_badge)
        hero_hdr.addStretch(1)

        self.run_details_btn = QPushButton("运行详情")
        self.run_details_btn.setObjectName("GhostButton")
        self.run_details_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_details_btn.clicked.connect(lambda: self.navigate_requested.emit("run_control"))
        hero_hdr.addWidget(self.run_details_btn)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setObjectName("GhostButton")
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refresh)
        hero_hdr.addWidget(self.refresh_btn)
        hero_lay.addLayout(hero_hdr)

        # Persistent, unmistakable status/error alert banner
        self.hero_alert_banner = QFrame()
        self.hero_alert_banner.setObjectName("HeroAlertBanner")
        self.hero_alert_banner.setProperty("tone", "info")
        alert_lay = QHBoxLayout(self.hero_alert_banner)
        alert_lay.setContentsMargins(12, 8, 12, 8)
        alert_lay.setSpacing(8)
        self.hero_alert_badge = StatusBadge("提示", "info")
        alert_lay.addWidget(self.hero_alert_badge)
        self.action_hint_label = QLabel("")
        self.action_hint_label.setObjectName("HeroAlertLabel")
        self.action_hint_label.setWordWrap(True)
        alert_lay.addWidget(self.action_hint_label, 1)
        hero_lay.addWidget(self.hero_alert_banner)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.start_pause_btn = QPushButton("一键启动")
        self.start_pause_btn.setObjectName("HeroStartButton")
        self.start_pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_pause_btn.clicked.connect(self._on_start_pause_clicked)
        btn_row.addWidget(self.start_pause_btn)

        self.stop_btn = QPushButton("安全停止")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setToolTip("安全停止当前运行中的任务并保存统计记录")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        btn_row.addWidget(self.stop_btn)

        self.emergency_stop_btn = QPushButton("紧急停止")
        self.emergency_stop_btn.setObjectName("DangerOutlineButton")
        self.emergency_stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.emergency_stop_btn.setToolTip("立即中断全部待执行操作并释放输入控制状态 (Ctrl+Shift+X)")
        self.emergency_stop_btn.clicked.connect(self._on_emergency_stop_clicked)
        self.emergency_btn = self.emergency_stop_btn
        btn_row.addWidget(self.emergency_stop_btn)
        btn_row.addStretch(1)
        hero_lay.addLayout(btn_row)
        root.addWidget(hero_card)

        # ------------------------------------------------------------------
        # 3. Core 4 Business KPIs (always visible)
        # ------------------------------------------------------------------
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(10)

        self.state_card = MetricStatCard(
            "运行状态",
            "空闲",
            "授权状态检查中",
            badge_text="空闲",
            badge_variant="neutral",
        )
        self.duration_card = MetricStatCard("累计时长", "暂无数据", "尚未产生运行记录")
        self.battles_card = MetricStatCard("完成对局 (胜率)", "暂无数据", "暂无对局记录")
        self.yield_card = MetricStatCard("金币 / 经验收益", "暂无数据", "暂无时均收益数据")

        kpi_grid.addWidget(self.state_card, 0, 0)
        kpi_grid.addWidget(self.duration_card, 0, 1)
        kpi_grid.addWidget(self.battles_card, 0, 2)
        kpi_grid.addWidget(self.yield_card, 0, 3)
        for col in range(4):
            kpi_grid.setColumnStretch(col, 1)
        root.addLayout(kpi_grid)

        # ------------------------------------------------------------------
        # 4. Collapsible Technical Telemetry (collapsed by default)
        # ------------------------------------------------------------------
        self.telemetry_section = CollapsibleSection(
            "电脑性能监控（高级）",
            "查看 CPU、内存占用与画面识别速度（日常挂机无需展开）",
            expanded=False,
        )
        tele_grid = QGridLayout()
        tele_grid.setSpacing(10)

        self.cpu_card = MetricStatCard("CPU 占用", "不可用", "等待遥测采样")
        self.mem_card = MetricStatCard("内存占用 (RSS)", "不可用", "等待遥测采样")
        self.gpu_card = MetricStatCard("GPU 占用", "不可用", "仅在可用时读取，绝不伪造")
        self.perf_card = MetricStatCard("捕获 FPS / OCR 延迟", "不可用", "等待视觉管线采样")

        tele_grid.addWidget(self.cpu_card, 0, 0)
        tele_grid.addWidget(self.mem_card, 0, 1)
        tele_grid.addWidget(self.gpu_card, 0, 2)
        tele_grid.addWidget(self.perf_card, 0, 3)
        for col in range(4):
            tele_grid.setColumnStretch(col, 1)
        self.telemetry_section.body_layout().addLayout(tele_grid)
        root.addWidget(self.telemetry_section)

        # ------------------------------------------------------------------
        # 5. Recent Sessions Table
        # ------------------------------------------------------------------
        sessions_card = Card("近期挂机记录", "每次挂机结束后的对局数、金币经验收益与耗时")
        if sessions_card.header_layout is not None:
            self.view_stats_btn = QPushButton("查看完整统计")
            self.view_stats_btn.setObjectName("GhostButton")
            self.view_stats_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.view_stats_btn.clicked.connect(lambda: self.navigate_requested.emit("stats"))
            sessions_card.header_layout.addWidget(self.view_stats_btn)

        self.sessions_table = QTableWidget(0, 9)
        self.sessions_table.setHorizontalHeaderLabels(
            ["会话 ID", "模式", "素材源", "状态", "场次 (胜/负)", "金币变化", "经验变化", "时长", "开始时间"]
        )
        self.sessions_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sessions_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sessions_table.setAlternatingRowColors(True)
        self.sessions_table.verticalHeader().setVisible(False)
        self.sessions_table.setMinimumHeight(200)
        header = self.sessions_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        sessions_card.body_layout().addWidget(self.sessions_table)

        self.sessions_empty = EmptyStateWidget(
            "暂无数据",
            "本地 SQLite 尚无运行记录。完成上方就绪检查并启动任务后，将在此展示真实统计与会话历史。",
        )
        sessions_card.body_layout().addWidget(self.sessions_empty)
        root.addWidget(sessions_card, 1)

    def _connect_signals(self) -> None:
        self.controller.state_changed.connect(self._on_state_changed)
        self.controller.metrics_updated.connect(self._on_metrics_updated)
        self.controller.license_changed.connect(self._on_license_changed)
        self.controller.source_mode_changed.connect(self._on_source_mode_changed)
        self.controller.windows_refreshed.connect(self._on_windows_refreshed)
        self.controller.pages_refresh_requested.connect(self.refresh)
        self.controller.operation_completed.connect(self._on_operation_completed)

    def apply_theme(self, theme_mode: str) -> None:
        _ = theme_mode

    def refresh(self) -> None:
        self._refresh_sqlite_summary()
        self._refresh_recent_sessions()
        self._license_summary = self.controller.get_license_status()
        self._sync_quick_plan_combos()
        self._on_source_mode_changed(self.controller.get_source_mode())
        self._on_state_changed(self.controller.get_runner_snapshot())
        metrics = self.controller.get_latest_metrics()
        if metrics is not None:
            self._on_metrics_updated(metrics)

    def _refresh_sqlite_summary(self) -> None:
        summary = self.controller.get_dashboard_summary()
        if summary.sessions_total == 0 and summary.battles_total == 0 and summary.total_duration_s <= 0:
            self.duration_card.set_value("暂无数据", "尚未产生运行记录")
            self.battles_card.set_value("暂无数据", "暂无对局记录")
            self.yield_card.set_value("暂无数据", "暂无时均收益数据")
            return

        self.duration_card.set_value(
            _format_duration(summary.total_duration_s),
            f"总会话 {summary.sessions_total} 次 · 完成任务 {summary.tasks_completed} 项",
        )
        if summary.battles_total > 0:
            self.battles_card.set_value(
                f"{summary.battles_total} 场",
                f"胜 {summary.battles_win} / 负 {summary.battles_loss} · 胜率 {summary.win_rate * 100:.1f}%",
            )
        else:
            self.battles_card.set_value("暂无数据", f"已运行 {summary.sessions_total} 次会话，暂无完成对局")

        if summary.total_duration_s > 0:
            self.yield_card.set_value(
                f"{summary.gold_delta:+d} / {summary.exp_delta:+d}",
                f"时均 +{summary.gold_per_hour:.0f} 金币 · +{summary.exp_per_hour:.0f} 经验",
            )
        else:
            self.yield_card.set_value(
                f"{summary.gold_delta:+d} / {summary.exp_delta:+d}",
                "暂无足够时长计算时均收益",
            )

    def _refresh_recent_sessions(self) -> None:
        sessions: list[RunSession] = self.controller.list_recent_sessions(limit=10)
        has_rows = len(sessions) > 0
        self.sessions_table.setVisible(has_rows)
        self.sessions_empty.setVisible(not has_rows)
        if not has_rows:
            self.sessions_table.setRowCount(0)
            return

        self.sessions_table.setRowCount(len(sessions))
        for row_idx, s in enumerate(sessions):
            src_text = "[MOCK]" if s.source_mode == "mock" else "[REAL]"
            values = [
                s.session_uuid[:8],
                _MODE_LABELS.get(s.mode, s.mode),
                src_text,
                _SESSION_STATUS_LABELS.get(s.status, s.status),
                f"{s.battles_total} ({s.battles_win}/{s.battles_loss})",
                f"{s.gold_delta:+d}",
                f"{s.exp_delta:+d}",
                _format_duration(s.duration_seconds),
                s.started_at,
            ]
            for col_idx, val in enumerate(values):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.sessions_table.setItem(row_idx, col_idx, item)

    def _sync_quick_plan_combos(self) -> None:
        cfg = self.controller.get_task_config()
        running = self.controller.is_running()

        self.quick_mode_combo.blockSignals(True)
        m_idx = self.quick_mode_combo.findData(cfg.mode)
        if m_idx >= 0:
            self.quick_mode_combo.setCurrentIndex(m_idx)
        self.quick_mode_combo.setEnabled(not running)
        self.quick_mode_combo.blockSignals(False)

        battles, minutes = self._current_stop_targets_from_config()

        matched_key: str | None = None
        for key, _label, p_bat, p_min in _QUICK_STOP_PRESETS:
            if battles == p_bat and minutes == p_min:
                matched_key = key
                break

        self.quick_stop_combo.blockSignals(True)
        if matched_key is not None:
            s_idx = self.quick_stop_combo.findData(matched_key)
            if s_idx >= 0:
                self.quick_stop_combo.setCurrentIndex(s_idx)
            self.custom_stop_row.setVisible(False)
        else:
            s_idx = self.quick_stop_combo.findData("custom_stop")
            if s_idx >= 0:
                self.quick_stop_combo.setCurrentIndex(s_idx)
            if battles > 0:
                self.custom_stop_type_combo.setCurrentIndex(self.custom_stop_type_combo.findData("battles"))
                self.custom_stop_value_spin.setValue(min(1440, max(1, battles)))
            else:
                self.custom_stop_type_combo.setCurrentIndex(self.custom_stop_type_combo.findData("minutes"))
                self.custom_stop_value_spin.setValue(min(1440, max(1, minutes or 45)))
            self.custom_stop_row.setVisible(True)
        self.quick_stop_combo.setEnabled(not running)
        self.custom_stop_type_combo.setEnabled(not running)
        self.custom_stop_value_spin.setEnabled(not running)
        self.custom_stop_apply_btn.setEnabled(not running)
        self.quick_stop_combo.blockSignals(False)

    def _refresh_readiness(self, snap: RunnerStatusSnapshot | None = None) -> dict[str, Any]:
        readiness = self.controller.get_readiness_summary()
        self._readiness = readiness

        # Card 1: License
        lic_ok = bool(readiness.get("license_ok", False))
        lic_label = str(readiness.get("license_label", "未激活"))
        lic_detail = str(readiness.get("license_detail", ""))
        offline = "离线宽限" in lic_label
        self.lic_step_badge.set_status(
            "离线宽限中" if offline else ("已就绪" if lic_ok else lic_label),
            "warning" if (offline or not lic_ok) else "success",
        )
        self.lic_step_detail.setText(lic_detail)
        self.lic_step_card.setProperty("ready", "true" if lic_ok else "false")
        _repolish(self.lic_step_card)

        # Inline quick activation bar only visible when unlicensed
        self.quick_activate_bar.setVisible(not lic_ok)

        # Card 2: Game window
        win_ok = bool(readiness.get("window_ok", False))
        win_not_found = bool(readiness.get("window_not_found", False))
        uipi_ok = bool(readiness.get("uipi_ok", True))
        win_title = str(readiness.get("window_title", ""))
        win_detail = str(readiness.get("window_detail", "自动查找（未指定）"))
        source_mode = str(readiness.get("source_mode", "mock"))
        if win_ok and uipi_ok:
            self.win_step_badge.set_status("已绑定", "success")
            self.win_step_detail.setText(f"已连接：{win_title}\n{win_detail}")
            self.win_step_card.setProperty("ready", "true")
        elif win_ok and not uipi_ok:
            self.win_step_badge.set_status("权限受限", "danger")
            self.win_step_detail.setText(f"{win_title}\n{win_detail}")
            self.win_step_card.setProperty("ready", "false")
        elif win_not_found:
            self.win_step_badge.set_status("未检测到", "danger")
            if source_mode == "mock":
                self.win_step_detail.setText("未检测到游戏窗口！请先打开游戏，或点击下方「打开模拟窗口」试用。")
            else:
                self.win_step_detail.setText("未检测到《巅峰坦克》窗口！请先打开游戏（窗口化/无边框），再点「检测游戏窗口」。")
            self.win_step_card.setProperty("ready", "false")
        else:
            self.win_step_badge.set_status("自动查找", "warning")
            self.win_step_detail.setText(
                "尚未连接游戏窗口：请先打开游戏后点「检测游戏窗口」"
                if "未手动指定" in win_detail
                else win_detail
            )
            self.win_step_card.setProperty("ready", "false")
        _repolish(self.win_step_card)

        show_mock_btn = source_mode == "mock" and not win_ok
        self.launch_mock_btn.setVisible(show_mock_btn)
        self.launch_mock_btn.setEnabled(source_mode == "mock")

        # Card 3: Plan & templates
        config_ok = bool(readiness.get("config_ok", True))
        template_ok = bool(readiness.get("template_ok", True))
        custom_ok = bool(readiness.get("custom_ok", True))
        cfg = self.controller.get_task_config()
        plan_ready = config_ok and not (source_mode == "real" and not template_ok)

        self.goto_custom_steps_btn.setVisible(False)
        self.open_capture_btn.setVisible(False)
        notices: list[str] = []

        if not custom_ok:
            self.plan_step_badge.set_status("缺少步骤", "warning")
            notices.append("自定义模式尚未配置执行步骤，请先添加步骤后再启动。")
            self.goto_custom_steps_btn.setVisible(True)
        elif source_mode == "real" and not template_ok:
            self.plan_step_badge.set_status("素材未就绪", "danger")
            notices.append("[REAL] 真实模板未就绪（需先采集画面，未验收前保持阻塞）。")
            self.open_capture_btn.setVisible(True)
        elif cfg.stop_conditions.operator == "ALL" and cfg.stop_conditions.conditions:
            self.plan_step_badge.set_status("高阶规则", "info")
            notices.append(str(readiness.get("config_detail", "")))
        else:
            self.plan_step_badge.set_status("已就绪", "success")

        if custom_ok and not (source_mode == "real" and not template_ok):
            if cfg.mode == "gold_target" and cfg.target_gold_delta == 0:
                notices.append("金币目标增量为 0（将持续运行至手动或停机条件触发）")
            elif cfg.mode == "exp_target" and cfg.target_exp_delta == 0:
                notices.append("经验目标增量为 0（将持续运行至手动或停机条件触发）")
            battles, minutes = self._current_stop_targets_from_config()
            if battles > 0 and minutes > 0:
                notices.append(f"当前组合停机：最多 {battles} 局 / 运行 {minutes} 分钟")

        deduped_notices: list[str] = []
        seen_notice_keys: set[str] = set()
        for item in notices:
            cleaned_item = str(item or "").strip()
            if not cleaned_item:
                continue
            norm_key = cleaned_item.rstrip("。")
            if norm_key not in seen_notice_keys:
                seen_notice_keys.add(norm_key)
                deduped_notices.append(cleaned_item)

        if deduped_notices:
            self.plan_notice_label.setText("\n".join(deduped_notices))
            self.plan_notice_label.setVisible(True)
        else:
            self.plan_notice_label.setText("")
            self.plan_notice_label.setVisible(False)

        self.plan_step_card.setProperty("ready", "true" if plan_ready else "false")
        _repolish(self.plan_step_card)

        if snap is not None:
            self._update_action_buttons(snap, readiness)
        return readiness

    def _on_windows_refreshed(self, _windows: list[Any]) -> None:
        self._refresh_readiness(self.controller.get_runner_snapshot())

    def _on_state_changed(self, snapshot: object) -> None:
        if not isinstance(snapshot, RunnerStatusSnapshot):
            return
        label, variant = _FSM_LABELS.get(snapshot.state, (snapshot.state, "neutral"))
        if snapshot.is_waiting_schedule:
            label = f"定时等待 ({int(snapshot.scheduled_remaining_s)}s)"
            variant = "info"
        lic = self._license_summary or {"valid": False, "code": "UNLICENSED", "message": "未激活"}
        lic_txt = (
            "离线宽限中"
            if (lic.get("valid") and lic.get("offline_mode"))
            else ("已激活" if lic.get("valid") else "未激活")
        )
        self.state_card.set_value(
            label,
            f"{lic_txt} · {_MODE_LABELS.get(snapshot.mode, snapshot.mode)}",
            badge_text=label,
            badge_variant=variant,
        )
        self.status_badge.set_status(label, variant)
        self._sync_quick_plan_combos()
        self._refresh_readiness(snapshot)

    def _on_license_changed(self, summary: dict[str, Any]) -> None:
        self._license_summary = dict(summary or {})
        self._on_state_changed(self.controller.get_runner_snapshot())

    def _on_source_mode_changed(self, source_mode: str) -> None:
        self.source_badge.set_source_mode(source_mode)
        st = self.controller.get_template_status()
        if st["is_ready"]:
            self.template_badge.set_status(
                f"模板就绪 ({st['scenes_count']} 场景)",
                "success" if source_mode == "real" else "warning",
            )
            self.template_badge.setToolTip(str(st["manifest_path"]))
        else:
            self.template_badge.set_status(f"模板未就绪 ({st['status']})", "danger")
            self.template_badge.setToolTip(
                "真实素材模板 manifest.json 缺失或处于占位状态，请先使用素材采集工具采集真实画面"
            )
        self._refresh_readiness(self.controller.get_runner_snapshot())

    def _update_action_buttons(self, snap: RunnerStatusSnapshot, readiness: dict[str, Any]) -> None:
        can_start = bool(readiness.get("can_start", False))
        lic_ok = bool(readiness.get("license_ok", False))
        win_ok = bool(readiness.get("window_ok", False))
        source_mode = str(readiness.get("source_mode", "mock"))
        template_ok = bool(readiness.get("template_ok", False))
        blocking_reason = str(readiness.get("blocking_reason", ""))

        self.stop_btn.setEnabled(snap.is_running)

        if snap.is_running:
            if snap.is_paused:
                self.start_pause_btn.setText("继续任务")
                self.start_pause_btn.setEnabled(lic_ok)
                self.start_pause_btn.setToolTip(
                    "恢复当前暂停的任务" if lic_ok else "授权无效，无法恢复任务"
                )
            else:
                self.start_pause_btn.setText("暂停任务")
                self.start_pause_btn.setEnabled(True)
                self.start_pause_btn.setToolTip("暂停当前运行中的任务")
        else:
            self.start_pause_btn.setText("一键启动")
            self.start_pause_btn.setEnabled(can_start)
            self.start_pause_btn.setToolTip(
                "按当前方案启动视觉自动化任务 (Ctrl+Shift+S)"
                if can_start
                else (blocking_reason or "当前尚未满足启动条件")
            )

        last_error = str(snap.last_error or readiness.get("last_error", "")).strip()
        win_not_found = bool(readiness.get("window_not_found", False))

        if snap.is_running:
            if snap.is_paused:
                if last_error:
                    tone, badge_txt, msg = (
                        "warning",
                        "已安全暂停",
                        f"{last_error}（排除后点「继续任务」或「安全停止」）",
                    )
                else:
                    tone, badge_txt, msg = (
                        "warning",
                        "已暂停",
                        "任务已暂停，点「继续任务」恢复挂机，或点「安全停止」结束。",
                    )
            else:
                tone, badge_txt, msg = "success", "挂机中", "正在自动运行中；随时可按红色「紧急停止」或 Ctrl+Shift+X 立即中断。"
        elif snap.state == "FAULTED":
            fault_detail = last_error or str(snap.stop_reason or "").strip() or "任务运行异常中止，请查看实时日志。"
            tone, badge_txt, msg = "danger", "运行故障", fault_detail
        elif last_error:
            tone, badge_txt, msg = "danger", "运行提示", last_error
        elif not can_start and blocking_reason:
            tone, badge_txt, msg = "danger", "无法启动", blocking_reason
        elif win_not_found:
            if source_mode == "mock":
                tone, badge_txt, msg = (
                    "danger",
                    "未找到窗口",
                    "未检测到游戏窗口：请先点上方「打开模拟窗口」试用，或先打开《巅峰坦克》后再点「检测游戏窗口」。",
                )
            else:
                tone, badge_txt, msg = (
                    "danger",
                    "未找到窗口",
                    "未检测到《巅峰坦克》游戏窗口：请先打开游戏（窗口化或无边框模式），再点「检测游戏窗口」。",
                )
        elif not win_ok:
            if source_mode == "mock":
                tone, badge_txt, msg = (
                    "warning",
                    "待连接窗口",
                    "当前为模拟练习模式：点上方「打开模拟窗口」即可自动连接，然后点击「一键启动」体验。",
                )
            else:
                tone, badge_txt, msg = (
                    "warning",
                    "待连接窗口",
                    "请先打开《巅峰坦克》（窗口化或无边框），再点「检测游戏窗口」或直接「一键启动」。",
                )
        else:
            mode_note = "（模拟练习模式）" if source_mode == "mock" else "（真实游戏模式）"
            tone, badge_txt, msg = "success", "已就绪", f"一切准备就绪{mode_note}！点击「一键启动」即可开始挂机。"

        self.hero_alert_banner.setProperty("tone", tone)
        _repolish(self.hero_alert_banner)
        self.hero_alert_badge.set_status(badge_txt, tone)  # type: ignore[arg-type]
        self.action_hint_label.setText(msg)

    def _on_metrics_updated(self, sample: object) -> None:
        if not isinstance(sample, MetricsSample):
            return
        self.cpu_card.set_value(
            f"{sample.cpu_percent:.1f}%",
            f"线程 {sample.thread_count} · 句柄 {sample.handle_count}",
        )
        self.mem_card.set_value(
            f"{sample.memory_rss_mb:.1f} MB",
            f"采样时间 {sample.timestamp}",
        )
        if sample.gpu_usage_percent is not None:
            self.gpu_card.set_value(f"{sample.gpu_usage_percent:.1f}%", "Windows PDH 实时采集")
        else:
            self.gpu_card.set_value("不可用", f"GPU 遥测: {sample.gpu_status}（无厂商 SDK 时不伪造数据）")

        self.perf_card.set_value(
            f"{sample.capture_fps:.1f} FPS",
            f"捕获 {sample.capture_latency_ms:.1f} ms · OCR {sample.ocr_latency_ms:.1f} ms · 识别 {sample.recognize_latency_ms:.1f} ms",
        )
        self.telemetry_section.set_summary(
            f"CPU {sample.cpu_percent:.1f}% · RSS {sample.memory_rss_mb:.0f} MB · {sample.capture_fps:.1f} FPS"
        )

    def _on_auto_find_window_clicked(self) -> None:
        win = self.controller.auto_find_game_window()
        if win is None:
            mode = self.controller.get_source_mode()
            msg = self.controller.get_last_error_message() or (
                "未检测到模拟练习窗口：请先点击「打开模拟窗口」进行练习。"
                if mode == "mock"
                else "未检测到《巅峰坦克》窗口：请先打开游戏（窗口化或无边框模式）后重试。"
            )
            self.controller.toast_requested.emit(msg, "error")
        else:
            self.controller.toast_requested.emit(
                f"已成功连接窗口：{win.title} ({win.client_width}×{win.client_height})",
                "success",
            )
        self._refresh_readiness(self.controller.get_runner_snapshot())

    def _current_stop_targets_from_config(self) -> tuple[int, int]:
        cfg = self.controller.get_task_config()
        battles = 0
        minutes = 0
        for c in cfg.stop_conditions.conditions:
            if c.type == "max_battles":
                battles = int(c.value)
            elif c.type == "duration_seconds":
                minutes = max(1, int(round(int(c.value) / 60.0)))
        return battles, minutes

    def _selected_quick_stop_targets(self) -> tuple[int, int]:
        stop_key = str(self.quick_stop_combo.currentData() or "manual")
        for key, _label, p_bat, p_min in _QUICK_STOP_PRESETS:
            if key == stop_key:
                return p_bat, p_min
        if stop_key == "custom_stop":
            val = int(self.custom_stop_value_spin.value())
            if self.custom_stop_type_combo.currentData() == "battles":
                return val, 0
            return 0, val
        return 0, 0

    def _on_quick_mode_changed(self) -> None:
        mode = str(self.quick_mode_combo.currentData() or "comprehensive")
        battles, minutes = self._current_stop_targets_from_config()
        ok, msg = self.controller.quick_apply_mode_and_stop(
            mode,
            max_battles=battles,
            duration_minutes=minutes,
        )
        if not ok:
            self.controller.toast_requested.emit(msg, "warning")
            self._sync_quick_plan_combos()
        else:
            self._refresh_readiness(self.controller.get_runner_snapshot())

    def _on_quick_plan_changed(self) -> None:
        mode = str(self.quick_mode_combo.currentData() or "comprehensive")
        battles, minutes = self._selected_quick_stop_targets()
        ok, msg = self.controller.quick_apply_mode_and_stop(
            mode,
            max_battles=battles,
            duration_minutes=minutes,
        )
        if not ok:
            self.controller.toast_requested.emit(msg, "warning")
            self._sync_quick_plan_combos()
        else:
            self._refresh_readiness(self.controller.get_runner_snapshot())

    def _on_quick_stop_combo_changed(self) -> None:
        stop_key = str(self.quick_stop_combo.currentData() or "manual")
        if stop_key == "custom_stop":
            self.custom_stop_row.setVisible(True)
            return
        self.custom_stop_row.setVisible(False)
        self._on_quick_plan_changed()

    def _on_custom_stop_applied(self) -> None:
        mode = str(self.quick_mode_combo.currentData() or "comprehensive")
        val = int(self.custom_stop_value_spin.value())
        if self.custom_stop_type_combo.currentData() == "battles":
            ok, msg = self.controller.quick_apply_mode_and_stop(mode, max_battles=val, duration_minutes=0)
        else:
            ok, msg = self.controller.quick_apply_mode_and_stop(mode, max_battles=0, duration_minutes=val)
        self.controller.toast_requested.emit(msg, "success" if ok else "warning")
        if not ok:
            self._sync_quick_plan_combos()
        else:
            self._refresh_readiness(self.controller.get_runner_snapshot())

    def _on_paste_code_clicked(self) -> None:
        clipboard = QApplication.clipboard()
        text = clipboard.text().strip() if clipboard is not None else ""
        if not text:
            self.controller.toast_requested.emit("剪贴板为空，请先复制激活码", "warning")
            return
        self.quick_code_edit.setText(text)
        self.quick_code_edit.setFocus()
        self.controller.toast_requested.emit("已粘贴激活码，点击「立即激活」即可启用", "info")

    def _on_toggle_code_visibility(self) -> None:
        is_pw = self.quick_code_edit.echoMode() == QLineEdit.EchoMode.Password
        self.quick_code_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if is_pw else QLineEdit.EchoMode.Password
        )
        self.toggle_code_vis_btn.setText("隐藏" if is_pw else "显示")

    def _on_quick_activate_clicked(self) -> None:
        if self._activating_in_flight:
            return
        code = self.quick_code_edit.text().strip()
        if not code:
            self.controller.toast_requested.emit("请输入激活码", "warning")
            return
        self._activating_in_flight = True
        self.quick_activate_btn.setEnabled(False)
        self.quick_activate_btn.setText("激活中...")
        self.quick_code_edit.setEnabled(False)
        self.controller.activate_license_async(code)

    def _on_operation_completed(self, op_name: str, ok: bool, _message: str) -> None:
        if op_name != "activate":
            return
        self._activating_in_flight = False
        self.quick_activate_btn.setEnabled(True)
        self.quick_activate_btn.setText("立即激活")
        self.quick_code_edit.setEnabled(True)
        if ok:
            self.quick_code_edit.clear()

    def _on_start_pause_clicked(self) -> None:
        self.controller.toggle_start_pause()

    def _on_stop_clicked(self) -> None:
        self.controller.stop_task("dashboard_stop")

    def _on_emergency_stop_clicked(self) -> None:
        self.controller.emergency_stop("dashboard_emergency_stop")


__all__ = ["DashboardPage"]

"""Tasks & Modes Configuration page with progressive disclosure & single-source sync."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tankpilot.core.config import (
    CustomStep,
    EndNotificationConfig,
    ScheduledStartConfig,
    StopCondition,
    StopConditionsConfig,
    TaskConfig,
    VALID_CUSTOM_STEP_ACTIONS,
    VALID_STOP_CONDITION_TYPES,
    VALID_TASK_MODES,
)
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets import (
    Card,
    CollapsibleSection,
    ConfirmDialog,
    SourceModeBadge,
    StatusBadge,
)

_MODE_ITEMS: tuple[tuple[str, str, str], ...] = (
    (
        "comprehensive",
        "综合托管模式",
        "自动循环出击战斗，每 3 场或检测到日常可领取时自动进入日常页面领取奖励。",
    ),
    (
        "gold_target",
        "金币目标模式",
        "优先选择金币收益分支持续对局，达到设定的目标金币增量后自动安全停止。",
    ),
    (
        "exp_target",
        "经验目标模式",
        "优先选择经验收益分支持续对局，达到设定的目标经验增量后自动安全停止。",
    ),
    (
        "daily_tasks",
        "日常任务模式",
        "检查并完成日常任务与活跃度奖励领取，完成全部日常后自动安全停止。",
    ),
    (
        "custom",
        "自定义步骤模式",
        "按顺序执行下方「自定义流程与步骤编排」动作；每步执行前经 SafetyGuard 拦截高危关键词。",
    ),
)

_STOP_CONDITION_LABELS: dict[str, tuple[str, str]] = {
    "duration_seconds": ("运行时长上限 (秒)", "例如 3600"),
    "max_battles": ("最大对局场次", "例如 20"),
    "gold_delta": ("累计金币增量目标", "例如 5000"),
    "exp_delta": ("累计经验增量目标", "例如 12000"),
    "tasks_completed": ("完成任务数上限", "例如 5"),
    "end_time_hhmm": ("截止本地时间 (HH:MM)", "例如 23:30"),
}

_ACTION_LABELS: dict[str, str] = {
    "wait_scene": "等待场景 (wait_scene)",
    "click_roi": "点击归一化区域 (click_roi)",
    "press_key": "按键 (press_key)",
    "sleep_ms": "等待毫秒 (sleep_ms)",
}

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class TasksConfigPage(QWidget):
    """任务与模式配置页：基础常用项前置 + 高阶参数渐进式折叠 + 停机规则单一数据源同步。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("TasksConfigPage")

        self._stop_operator: str = "ANY"
        self._stop_conditions: list[StopCondition] = []
        self._custom_steps: list[CustomStep] = []
        self._mode_param_widgets: dict[str, dict[str, QSpinBox | QDoubleSpinBox]] = {}
        self._dirty: bool = False
        self._loading: bool = False

        self._build_ui()
        self._connect_signals()
        self.refresh_from_controller()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll, 1)

        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(2, 2, 6, 12)
        root.setSpacing(12)
        scroll.setWidget(container)

        # ==================================================================
        # BASIC ZONE (Always visible)
        # 1. Preset management
        # ==================================================================
        preset_card = Card("预设方案", "快速切换、保存或删除本地任务预设方案")
        p_row = QHBoxLayout()
        p_row.setSpacing(8)
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(160)
        self.preset_combo.currentTextChanged.connect(self._on_preset_combo_changed)
        p_row.addWidget(self.preset_combo, 1)

        self.load_preset_btn = QPushButton("加载预设")
        self.load_preset_btn.clicked.connect(self._on_load_preset_clicked)
        p_row.addWidget(self.load_preset_btn)

        self.delete_preset_btn = QPushButton("删除预设")
        self.delete_preset_btn.setObjectName("DangerOutlineButton")
        self.delete_preset_btn.clicked.connect(self._on_delete_preset_clicked)
        p_row.addWidget(self.delete_preset_btn)
        preset_card.body_layout().addLayout(p_row)

        save_row = QHBoxLayout()
        save_row.setSpacing(8)
        self.preset_name_edit = QLineEdit()
        self.preset_name_edit.setPlaceholderText("输入新预设名称（如 daily_farm）")
        save_row.addWidget(self.preset_name_edit, 1)
        self.save_preset_btn = QPushButton("保存当前为预设")
        self.save_preset_btn.clicked.connect(self._on_save_preset_clicked)
        save_row.addWidget(self.save_preset_btn)
        preset_card.body_layout().addLayout(save_row)
        root.addWidget(preset_card)

        # 2. Task Mode Selector + Core Mode Fields
        mode_card = Card("任务模式与核心目标", "选择任务模式并设置核心目标；高级参数已收纳至下方折叠区")
        mode_select_row = QHBoxLayout()
        mode_select_row.setSpacing(10)
        mode_select_row.addWidget(QLabel("当前任务模式:"))
        self.mode_combo = QComboBox()
        for key, label, _ in _MODE_ITEMS:
            self.mode_combo.addItem(f"{label} ({key})", key)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_combo_changed)
        mode_select_row.addWidget(self.mode_combo, 1)
        mode_card.body_layout().addLayout(mode_select_row)

        self.mode_stack = QStackedWidget()
        for key, label, desc in _MODE_ITEMS:
            self.mode_stack.addWidget(self._build_mode_panel(key, label, desc))
        mode_card.body_layout().addWidget(self.mode_stack)
        root.addWidget(mode_card)

        # 3. Quick Stop Target Controls (Single-Source-of-Truth synced with AST)
        quick_stop_card = Card(
            "常用停机目标",
            "快捷设定运行分钟数或最大对局场次（0 表示不限）；与下方高阶规则实时双向同步",
        )
        quick_row = QHBoxLayout()
        quick_row.setSpacing(12)

        quick_row.addWidget(QLabel("运行时长:"))
        self.quick_duration_spin = QSpinBox()
        self.quick_duration_spin.setRange(0, 1440)
        self.quick_duration_spin.setSingleStep(10)
        self.quick_duration_spin.setSuffix(" 分钟")
        self.quick_duration_spin.setSpecialValueText("不限")
        self.quick_duration_spin.valueChanged.connect(self._on_quick_duration_changed)
        quick_row.addWidget(self.quick_duration_spin)

        quick_row.addWidget(QLabel("最大场次:"))
        self.quick_battles_spin = QSpinBox()
        self.quick_battles_spin.setRange(0, 1000)
        self.quick_battles_spin.setSingleStep(5)
        self.quick_battles_spin.setSuffix(" 局")
        self.quick_battles_spin.setSpecialValueText("不限")
        self.quick_battles_spin.valueChanged.connect(self._on_quick_battles_changed)
        quick_row.addWidget(self.quick_battles_spin)

        quick_row.addStretch(1)

        self.quick_unlimited_btn = QPushButton("不限")
        self.quick_unlimited_btn.setObjectName("QuickChipButton")
        self.quick_unlimited_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_unlimited_btn.clicked.connect(self._on_quick_unlimited_clicked)
        quick_row.addWidget(self.quick_unlimited_btn)

        self.quick_30m_btn = QPushButton("30 分钟")
        self.quick_30m_btn.setObjectName("QuickChipButton")
        self.quick_30m_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_30m_btn.clicked.connect(lambda: self.quick_duration_spin.setValue(30))
        quick_row.addWidget(self.quick_30m_btn)

        self.quick_60m_btn = QPushButton("60 分钟")
        self.quick_60m_btn.setObjectName("QuickChipButton")
        self.quick_60m_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_60m_btn.clicked.connect(lambda: self.quick_duration_spin.setValue(60))
        quick_row.addWidget(self.quick_60m_btn)

        self.quick_10b_btn = QPushButton("10 局")
        self.quick_10b_btn.setObjectName("QuickChipButton")
        self.quick_10b_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_10b_btn.clicked.connect(lambda: self.quick_battles_spin.setValue(10))
        quick_row.addWidget(self.quick_10b_btn)

        self.quick_20b_btn = QPushButton("20 局")
        self.quick_20b_btn.setObjectName("QuickChipButton")
        self.quick_20b_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_20b_btn.clicked.connect(lambda: self.quick_battles_spin.setValue(20))
        quick_row.addWidget(self.quick_20b_btn)

        quick_stop_card.body_layout().addLayout(quick_row)

        self.quick_stop_note_label = QLabel("")
        self.quick_stop_note_label.setObjectName("MutedLabel")
        self.quick_stop_note_label.setWordWrap(True)
        quick_stop_card.body_layout().addWidget(self.quick_stop_note_label)
        root.addWidget(quick_stop_card)

        # ==================================================================
        # PROGRESSIVE DISCLOSURE SECTIONS (Default collapsed)
        # 1. Custom steps builder (auto-expands when mode == "custom")
        # ==================================================================
        self.custom_section = CollapsibleSection(
            "自定义流程与步骤编排",
            "按顺序循环执行 wait_scene / click_roi / press_key / sleep_ms 步骤；选择「自定义步骤模式」时自动展开",
            expanded=False,
        )
        self.custom_section.body_layout().addWidget(self._build_custom_steps_editor())
        root.addWidget(self.custom_section)

        # 2. Advanced composite stop conditions (AST)
        self.advanced_stop_section = CollapsibleSection(
            "高阶停机组合规则 (ANY / ALL)",
            "支持 ANY（任一满足即停）或 ALL（全部满足才停）以及全部 6 类停止条件",
            expanded=False,
        )
        op_row = QHBoxLayout()
        op_row.setSpacing(8)
        op_row.addWidget(QLabel("组合逻辑:"))
        self.stop_operator_combo = QComboBox()
        self.stop_operator_combo.addItem("ANY — 满足任一条件即停止", "ANY")
        self.stop_operator_combo.addItem("ALL — 满足全部条件才停止", "ALL")
        self.stop_operator_combo.currentIndexChanged.connect(self._on_stop_operator_changed)
        op_row.addWidget(self.stop_operator_combo)

        op_row.addWidget(QLabel("条件类型:"))
        self.stop_type_combo = QComboBox()
        for ctype in VALID_STOP_CONDITION_TYPES:
            lbl, _ = _STOP_CONDITION_LABELS[ctype]
            self.stop_type_combo.addItem(f"{lbl} [{ctype}]", ctype)
        self.stop_type_combo.currentIndexChanged.connect(self._on_stop_type_changed)
        op_row.addWidget(self.stop_type_combo, 1)

        self.stop_value_edit = QLineEdit()
        self.stop_value_edit.setMinimumWidth(140)
        op_row.addWidget(self.stop_value_edit)

        self.add_stop_cond_btn = QPushButton("添加条件")
        self.add_stop_cond_btn.clicked.connect(self._on_add_stop_condition)
        op_row.addWidget(self.add_stop_cond_btn)

        self.remove_stop_cond_btn = QPushButton("移除选中")
        self.remove_stop_cond_btn.clicked.connect(self._on_remove_stop_condition)
        op_row.addWidget(self.remove_stop_cond_btn)
        self.advanced_stop_section.body_layout().addLayout(op_row)

        self.stop_cond_list = QListWidget()
        self.stop_cond_list.setMaximumHeight(130)
        self.advanced_stop_section.body_layout().addWidget(self.stop_cond_list)
        root.addWidget(self.advanced_stop_section)

        # 3. Reliability, retry, circuit-breaker, scheduled start & WM_CLOSE
        self.reliability_section = CollapsibleSection(
            "异常处理、重试与定时/结束动作",
            "安全边界声明：绝不注册开机自启，结束关闭仅发送 WM_CLOSE",
            expanded=False,
        )
        rel_form = QFormLayout()
        rel_form.setSpacing(10)

        self.action_delay_spin = QSpinBox()
        self.action_delay_spin.setRange(0, 10_000)
        self.action_delay_spin.setSingleStep(50)
        self.action_delay_spin.setValue(250)
        self.action_delay_spin.valueChanged.connect(self._on_user_edited)
        rel_form.addRow("操作后延迟 (ms):", self.action_delay_spin)

        self.max_retries_spin = QSpinBox()
        self.max_retries_spin.setRange(0, 20)
        self.max_retries_spin.setValue(3)
        self.max_retries_spin.valueChanged.connect(self._on_user_edited)
        rel_form.addRow("单次异常最大重试:", self.max_retries_spin)

        self.consecutive_failure_spin = QSpinBox()
        self.consecutive_failure_spin.setRange(1, 20)
        self.consecutive_failure_spin.setValue(3)
        self.consecutive_failure_spin.valueChanged.connect(self._on_user_edited)
        rel_form.addRow("连续失败熔断阈值:", self.consecutive_failure_spin)

        self.no_progress_spin = QDoubleSpinBox()
        self.no_progress_spin.setRange(5.0, 3600.0)
        self.no_progress_spin.setDecimals(1)
        self.no_progress_spin.setValue(90.0)
        self.no_progress_spin.valueChanged.connect(self._on_user_edited)
        rel_form.addRow("无进展超时暂停 (秒):", self.no_progress_spin)

        for mode_key in VALID_TASK_MODES:
            widgets = self._mode_param_widgets.setdefault(mode_key, {})
            widgets["action_delay_ms"] = self.action_delay_spin
            widgets["max_retries_per_fault"] = self.max_retries_spin
            widgets["consecutive_failure_limit"] = self.consecutive_failure_spin
            widgets["no_progress_timeout_seconds"] = self.no_progress_spin

        sched_row = QHBoxLayout()
        sched_row.setSpacing(10)
        self.sched_enabled_chk = QCheckBox("启用会话内定时启动")
        self.sched_enabled_chk.toggled.connect(self._on_user_edited)
        sched_row.addWidget(self.sched_enabled_chk)
        self.sched_time_edit = QLineEdit("08:00")
        self.sched_time_edit.setMaximumWidth(100)
        self.sched_time_edit.setPlaceholderText("HH:MM")
        self.sched_time_edit.textEdited.connect(self._on_user_edited)
        sched_row.addWidget(self.sched_time_edit)
        sched_note = QLabel("仅本次运行有效，不创建开机自启或后台服务")
        sched_note.setObjectName("MutedLabel")
        sched_row.addWidget(sched_note, 1)
        rel_form.addRow("定时启动:", sched_row)

        notif_row = QHBoxLayout()
        notif_row.setSpacing(14)
        self.notif_desktop_chk = QCheckBox("桌面托盘通知")
        self.notif_desktop_chk.toggled.connect(self._on_user_edited)
        self.notif_banner_chk = QCheckBox("应用内横幅通知")
        self.notif_banner_chk.toggled.connect(self._on_user_edited)
        self.notif_sound_chk = QCheckBox("结束提示音")
        self.notif_sound_chk.toggled.connect(self._on_user_edited)
        notif_row.addWidget(self.notif_desktop_chk)
        notif_row.addWidget(self.notif_banner_chk)
        notif_row.addWidget(self.notif_sound_chk)
        notif_row.addStretch(1)
        rel_form.addRow("结束通知:", notif_row)

        close_row = QHBoxLayout()
        close_row.setSpacing(10)
        self.close_game_chk = QCheckBox("任务完成后关闭游戏窗口")
        self.close_game_chk.toggled.connect(self._on_user_edited)
        close_row.addWidget(self.close_game_chk)
        close_note = QLabel("仅发送安全 WM_CLOSE 消息，不强杀进程或注入")
        close_note.setObjectName("MutedLabel")
        close_row.addWidget(close_note, 1)
        rel_form.addRow("结束动作:", close_row)

        self.reliability_section.body_layout().addLayout(rel_form)
        root.addWidget(self.reliability_section)

        # 4. Template source & hot-reload ([MOCK] / [REAL])
        self.template_section = CollapsibleSection(
            "模板素材源与热加载 ([MOCK] / [REAL])",
            "严格区分 [MOCK] 模拟测试与 [REAL] 真实客户端目录",
            expanded=False,
        )
        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        self.source_badge = SourceModeBadge(self.controller.get_source_mode())
        badge_row.addWidget(self.source_badge)
        self.template_badge = StatusBadge("检查中", "neutral")
        badge_row.addWidget(self.template_badge)
        badge_row.addStretch(1)
        self.template_section.body_layout().addLayout(badge_row)

        tpl_row = QHBoxLayout()
        tpl_row.setSpacing(8)
        self.source_mode_combo = QComboBox()
        self.source_mode_combo.addItem("模拟环境 [MOCK] (assets/templates/mock)", "mock")
        self.source_mode_combo.addItem("真实素材 [REAL] (assets/templates/real)", "real")
        self.source_mode_combo.currentIndexChanged.connect(self._on_source_mode_combo_changed)
        tpl_row.addWidget(self.source_mode_combo, 1)

        self.reload_templates_btn = QPushButton("重载模板")
        self.reload_templates_btn.clicked.connect(self._on_reload_templates_clicked)
        tpl_row.addWidget(self.reload_templates_btn)
        self.template_section.body_layout().addLayout(tpl_row)

        self.template_notice_label = QLabel("")
        self.template_notice_label.setObjectName("MutedLabel")
        self.template_notice_label.setWordWrap(True)
        self.template_section.body_layout().addWidget(self.template_notice_label)
        root.addWidget(self.template_section)
        root.addStretch(1)

        # ==================================================================
        # Pinned action footer (always visible without scrolling)
        # ==================================================================
        footer_card = Card()
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.dirty_badge = StatusBadge("未保存修改", "warning")
        self.dirty_badge.setVisible(False)
        footer.addWidget(self.dirty_badge)

        self.config_status_label = QLabel("")
        self.config_status_label.setObjectName("MutedLabel")
        self.config_status_label.setWordWrap(True)
        footer.addWidget(self.config_status_label, 1)

        self.reset_form_btn = QPushButton("还原当前已应用配置")
        self.reset_form_btn.clicked.connect(self._on_reset_form_clicked)
        footer.addWidget(self.reset_form_btn)

        self.apply_config_btn = QPushButton("应用当前任务配置")
        self.apply_config_btn.setObjectName("PrimaryButton")
        self.apply_config_btn.clicked.connect(self._on_apply_config_clicked)
        footer.addWidget(self.apply_config_btn)

        footer_card.body_layout().addLayout(footer)
        outer.addWidget(footer_card)

        self._on_stop_type_changed()

    def _build_mode_panel(self, mode_key: str, title: str, description: str) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 6, 0, 4)
        layout.setSpacing(8)

        desc_lbl = QLabel(f"{title}：{description}")
        desc_lbl.setObjectName("MutedLabel")
        desc_lbl.setWordWrap(True)
        layout.addWidget(desc_lbl)

        widgets: dict[str, QSpinBox | QDoubleSpinBox] = {}
        if mode_key == "gold_target":
            form = QFormLayout()
            form.setSpacing(8)
            gold_spin = QSpinBox()
            gold_spin.setRange(0, 10_000_000)
            gold_spin.setSingleStep(500)
            gold_spin.setValue(3000)
            gold_spin.valueChanged.connect(self._on_user_edited)
            form.addRow("目标金币增量 (0 表示不限):", gold_spin)
            widgets["target_gold_delta"] = gold_spin
            layout.addLayout(form)
        elif mode_key == "exp_target":
            form = QFormLayout()
            form.setSpacing(8)
            exp_spin = QSpinBox()
            exp_spin.setRange(0, 10_000_000)
            exp_spin.setSingleStep(500)
            exp_spin.setValue(5000)
            exp_spin.valueChanged.connect(self._on_user_edited)
            form.addRow("目标经验增量 (0 表示不限):", exp_spin)
            widgets["target_exp_delta"] = exp_spin
            layout.addLayout(form)
        elif mode_key == "daily_tasks":
            hint = QLabel("日常奖励与活跃度领取完成后将自动安全停止，无需额外目标数值。")
            hint.setObjectName("SubtleLabel")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        elif mode_key == "custom":
            hint = QLabel("已自动展开下方「自定义流程与步骤编排」，请至少保留 1 个有效动作步骤。")
            hint.setObjectName("SubtleLabel")
            hint.setWordWrap(True)
            layout.addWidget(hint)

        self._mode_param_widgets[mode_key] = widgets
        return panel

    def _build_custom_steps_editor(self) -> QWidget:
        box = QFrame()
        box.setObjectName("ElevatedCard")
        v = QVBoxLayout(box)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)

        title = QLabel("自定义步骤编辑器 (按顺序循环执行)")
        title.setObjectName("CardTitle")
        v.addWidget(title)

        self.steps_table = QTableWidget(0, 4)
        self.steps_table.setHorizontalHeaderLabels(["#", "动作类型", "目标参数", "超时 (ms)"])
        self.steps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.steps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.steps_table.verticalHeader().setVisible(False)
        self.steps_table.setMinimumHeight(140)
        hdr = self.steps_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        v.addWidget(self.steps_table)

        editor_row = QHBoxLayout()
        editor_row.setSpacing(8)
        self.step_action_combo = QComboBox()
        for act in VALID_CUSTOM_STEP_ACTIONS:
            self.step_action_combo.addItem(_ACTION_LABELS.get(act, act), act)
        self.step_action_combo.currentIndexChanged.connect(self._on_step_action_changed)
        editor_row.addWidget(self.step_action_combo)

        self.step_target_edit = QLineEdit()
        self.step_target_edit.setPlaceholderText("例如 LOBBY / SPACE / 500")
        editor_row.addWidget(self.step_target_edit, 1)

        self.roi_widget = QWidget()
        roi_layout = QHBoxLayout(self.roi_widget)
        roi_layout.setContentsMargins(0, 0, 0, 0)
        roi_layout.setSpacing(4)
        self.roi_spins: list[QDoubleSpinBox] = []
        for idx, default_val in enumerate((0.40, 0.80, 0.60, 0.90)):
            sp = QDoubleSpinBox()
            sp.setRange(0.0, 1.0)
            sp.setDecimals(3)
            sp.setSingleStep(0.05)
            sp.setValue(default_val)
            sp.setToolTip(["x1", "y1", "x2", "y2"][idx])
            roi_layout.addWidget(sp)
            self.roi_spins.append(sp)
        editor_row.addWidget(self.roi_widget, 1)

        self.step_timeout_spin = QSpinBox()
        self.step_timeout_spin.setRange(50, 120_000)
        self.step_timeout_spin.setValue(5000)
        self.step_timeout_spin.setSuffix(" ms")
        editor_row.addWidget(self.step_timeout_spin)
        v.addLayout(editor_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.add_step_btn = QPushButton("添加步骤")
        self.add_step_btn.clicked.connect(self._on_add_custom_step)
        btn_row.addWidget(self.add_step_btn)

        self.move_up_btn = QPushButton("上移")
        self.move_up_btn.clicked.connect(lambda: self._move_custom_step(-1))
        btn_row.addWidget(self.move_up_btn)

        self.move_down_btn = QPushButton("下移")
        self.move_down_btn.clicked.connect(lambda: self._move_custom_step(1))
        btn_row.addWidget(self.move_down_btn)

        self.remove_step_btn = QPushButton("删除选中步骤")
        self.remove_step_btn.setObjectName("DangerOutlineButton")
        self.remove_step_btn.clicked.connect(self._on_remove_custom_step)
        btn_row.addWidget(self.remove_step_btn)
        btn_row.addStretch(1)
        v.addLayout(btn_row)

        self._on_step_action_changed()
        return box

    def _connect_signals(self) -> None:
        self.controller.source_mode_changed.connect(self._refresh_template_status)
        self.controller.pages_refresh_requested.connect(self._on_pages_refresh_requested)

    def apply_theme(self, theme_mode: str) -> None:
        _ = theme_mode

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = bool(dirty)
        self.dirty_badge.setVisible(self._dirty)

    def _on_user_edited(self, *_args: object) -> None:
        if not self._loading:
            self._set_dirty(True)

    def _on_pages_refresh_requested(self) -> None:
        if self._dirty:
            self._refresh_presets()
            self._refresh_template_status()
            self.config_status_label.setText(
                "后台配置已更新；当前有未保存修改，已保留您的表单输入（可点击「还原」加载最新配置）"
            )
            return
        self.refresh_from_controller()

    def _on_reset_form_clicked(self) -> None:
        self._set_dirty(False)
        self.refresh_from_controller()

    def refresh_from_controller(self) -> None:
        self._loading = True
        try:
            self._refresh_presets()
            self._refresh_template_status()

            cfg = self.controller.get_task_config()
            idx_mode = self.mode_combo.findData(cfg.mode)
            if idx_mode >= 0:
                self.mode_combo.blockSignals(True)
                self.mode_combo.setCurrentIndex(idx_mode)
                self.mode_stack.setCurrentIndex(idx_mode)
                self.mode_combo.blockSignals(False)

            self.custom_section.set_expanded(cfg.mode == "custom")

            for sp, val in (
                (self.action_delay_spin, int(cfg.action_delay_ms)),
                (self.max_retries_spin, int(cfg.max_retries_per_fault)),
                (self.consecutive_failure_spin, int(cfg.consecutive_failure_limit)),
            ):
                sp.blockSignals(True)
                sp.setValue(val)
                sp.blockSignals(False)

            self.no_progress_spin.blockSignals(True)
            self.no_progress_spin.setValue(float(cfg.no_progress_timeout_seconds))
            self.no_progress_spin.blockSignals(False)

            if "target_gold_delta" in self._mode_param_widgets["gold_target"]:
                sp_g = self._mode_param_widgets["gold_target"]["target_gold_delta"]
                sp_g.blockSignals(True)
                sp_g.setValue(int(cfg.target_gold_delta))  # type: ignore[arg-type]
                sp_g.blockSignals(False)

            if "target_exp_delta" in self._mode_param_widgets["exp_target"]:
                sp_e = self._mode_param_widgets["exp_target"]["target_exp_delta"]
                sp_e.blockSignals(True)
                sp_e.setValue(int(cfg.target_exp_delta))  # type: ignore[arg-type]
                sp_e.blockSignals(False)

            # Stop conditions single source of truth
            self._stop_operator = str(cfg.stop_conditions.operator or "ANY")
            op_idx = self.stop_operator_combo.findData(self._stop_operator)
            if op_idx >= 0:
                self.stop_operator_combo.blockSignals(True)
                self.stop_operator_combo.setCurrentIndex(op_idx)
                self.stop_operator_combo.blockSignals(False)
            self._stop_conditions = list(cfg.stop_conditions.conditions)
            self._render_stop_conditions()
            self._sync_quick_stop_from_model()

            # Custom steps
            self._custom_steps = list(cfg.steps)
            self._render_custom_steps()

            # Schedule & end options
            for chk, val in (
                (self.sched_enabled_chk, bool(cfg.scheduled_start.enabled)),
                (self.notif_desktop_chk, bool(cfg.end_notification.desktop_toast)),
                (self.notif_banner_chk, bool(cfg.end_notification.in_app_banner)),
                (self.notif_sound_chk, bool(cfg.end_notification.sound_enabled)),
                (self.close_game_chk, bool(cfg.close_game_on_finish)),
            ):
                chk.blockSignals(True)
                chk.setChecked(val)
                chk.blockSignals(False)

            self.sched_time_edit.blockSignals(True)
            self.sched_time_edit.setText(cfg.scheduled_start.target_time_hhmm)
            self.sched_time_edit.blockSignals(False)

            self._set_dirty(False)
            self.config_status_label.setText(
                f"当前已加载模式: {cfg.mode} | 素材源: {cfg.source_mode.upper()}"
            )
        finally:
            self._loading = False

    def _refresh_presets(self) -> None:
        presets = self.controller.list_presets()
        current_active = self.controller.app_config.active_preset
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        for p in presets:
            self.preset_combo.addItem(p.name, p.name)
        idx = self.preset_combo.findData(current_active)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.blockSignals(False)
        has_presets = len(presets) > 0
        self.load_preset_btn.setEnabled(has_presets)
        self.delete_preset_btn.setEnabled(has_presets)
        if not has_presets:
            self.load_preset_btn.setToolTip("尚无已保存预设")
            self.delete_preset_btn.setToolTip("尚无已保存预设")
        else:
            self.load_preset_btn.setToolTip("加载选中的预设方案")
            self.delete_preset_btn.setToolTip("删除选中的预设方案（需二次确认）")

    def _refresh_template_status(self, *_args: object) -> None:
        st = self.controller.get_template_status()
        src = str(st["source_mode"])
        self.source_badge.set_source_mode(src)

        self.source_mode_combo.blockSignals(True)
        idx = self.source_mode_combo.findData(src)
        if idx >= 0:
            self.source_mode_combo.setCurrentIndex(idx)
        self.source_mode_combo.blockSignals(False)

        if st["is_ready"]:
            self.template_badge.set_status(
                f"已就绪 ({st['scenes_count']} 场景 / {st['templates_count']} 模板)",
                "success" if src == "real" else "warning",
            )
            self.template_notice_label.setText(f"模板清单路径: {st['manifest_path']}")
            self.template_section.set_summary(f"[{src.upper()}] 已就绪 ({st['scenes_count']} 场景)")
        else:
            self.template_badge.set_status(f"未就绪 ({st['status']})", "danger")
            missing = ", ".join(st["missing_files"][:4])
            extra = f"；缺失文件: {missing}" if missing else ""
            self.template_notice_label.setText(
                f"真实素材 manifest.json 未就绪或为占位状态 ({st['status']}){extra}。"
                "请参考 assets/CAPTURE_CHECKLIST.md 使用 TankPilot Capture 采集后更新 assets/templates/real/manifest.json。"
            )
            self.template_section.set_summary(f"[{src.upper()}] 未就绪")

    def _on_preset_combo_changed(self, text: str) -> None:
        if text.strip():
            self.preset_name_edit.setText(text.strip())

    def _on_load_preset_clicked(self) -> None:
        name = self.preset_combo.currentText().strip()
        if not name:
            return
        prev_dirty = self._dirty
        self._dirty = False
        ok, _ = self.controller.load_preset(name)
        if not ok:
            self._set_dirty(prev_dirty)

    def _on_save_preset_clicked(self) -> None:
        name = self.preset_name_edit.text().strip() or self.preset_combo.currentText().strip()
        if not name:
            self.config_status_label.setText("请先输入预设名称再保存")
            return
        try:
            cfg = self.build_task_config()
        except Exception as exc:
            self.config_status_label.setText(f"配置校验失败: {exc}")
            self.controller.toast_requested.emit(f"配置校验失败: {exc}", "error")
            return
        prev_dirty = self._dirty
        self._dirty = False
        ok, msg = self.controller.save_preset(name, task_config=cfg)
        self.config_status_label.setText(msg)
        if ok:
            self._set_dirty(False)
            self._refresh_presets()
        else:
            self._set_dirty(prev_dirty)

    def _on_delete_preset_clicked(self) -> None:
        name = self.preset_combo.currentText().strip()
        if not name:
            return
        if not ConfirmDialog.ask(
            self,
            "确认删除预设",
            f"确定要永久删除预设方案「{name}」吗？此操作不可撤销。",
            confirm_text="删除预设",
            danger=True,
        ):
            return
        ok, msg = self.controller.delete_preset(name)
        self.config_status_label.setText(msg)
        if ok:
            self._refresh_presets()

    def _on_source_mode_combo_changed(self) -> None:
        src = str(self.source_mode_combo.currentData() or "mock")
        ok, msg = self.controller.switch_source_mode(src)
        if not ok:
            self.template_badge.set_status("模板清单缺失", "danger")
            self.template_notice_label.setText(
                f"{msg}。请参考 assets/CAPTURE_CHECKLIST.md 与 assets/templates/real/schema_readme.md，"
                "使用 TankPilot Capture 采集并生成 assets/templates/real/manifest.json。"
            )
            actual = self.controller.get_source_mode()
            self.source_mode_combo.blockSignals(True)
            idx = self.source_mode_combo.findData(actual)
            if idx >= 0:
                self.source_mode_combo.setCurrentIndex(idx)
            self.source_mode_combo.blockSignals(False)

    def _on_reload_templates_clicked(self) -> None:
        ok, msg = self.controller.reload_templates()
        self.config_status_label.setText(msg)
        self._refresh_template_status()
        _ = ok

    def _on_mode_combo_changed(self) -> None:
        idx = self.mode_combo.currentIndex()
        if 0 <= idx < self.mode_stack.count():
            self.mode_stack.setCurrentIndex(idx)
        mode = str(self.mode_combo.currentData() or "comprehensive")
        self.custom_section.set_expanded(mode == "custom")
        if not self._loading:
            self._set_dirty(True)

    # ------------------------------------------------------------------
    # Single-Source-of-Truth Sync (Quick Stop <-> AST Stop Conditions)
    # ------------------------------------------------------------------
    def _on_quick_unlimited_clicked(self) -> None:
        if self.quick_duration_spin.value() == 0 and self.quick_battles_spin.value() == 0:
            return
        self.quick_duration_spin.setValue(0)
        self.quick_battles_spin.setValue(0)

    def _on_quick_duration_changed(self, minutes: int) -> None:
        if self._loading:
            return
        other = [c for c in self._stop_conditions if c.type != "duration_seconds"]
        if int(minutes) > 0:
            other.append(StopCondition(type="duration_seconds", value=int(minutes) * 60))
        self._stop_conditions = other
        self._render_stop_conditions()
        self._set_dirty(True)

    def _on_quick_battles_changed(self, battles: int) -> None:
        if self._loading:
            return
        other = [c for c in self._stop_conditions if c.type != "max_battles"]
        if int(battles) > 0:
            other.append(StopCondition(type="max_battles", value=int(battles)))
        self._stop_conditions = other
        self._render_stop_conditions()
        self._set_dirty(True)

    def _sync_quick_stop_from_model(self) -> None:
        duration_minutes = 0
        max_battles = 0
        for cond in self._stop_conditions:
            if cond.type == "duration_seconds":
                secs = float(cond.value)
                duration_minutes = max(1, int(round(secs / 60.0))) if secs > 0 else 0
            elif cond.type == "max_battles":
                b = int(round(float(cond.value)))
                max_battles = b if b > 0 else 0

        self.quick_duration_spin.blockSignals(True)
        self.quick_duration_spin.setValue(duration_minutes)
        self.quick_duration_spin.blockSignals(False)

        self.quick_battles_spin.blockSignals(True)
        self.quick_battles_spin.setValue(max_battles)
        self.quick_battles_spin.blockSignals(False)

    def _on_stop_operator_changed(self) -> None:
        self._stop_operator = str(self.stop_operator_combo.currentData() or "ANY")
        self._update_stop_summaries()
        if not self._loading:
            self._set_dirty(True)

    def _on_stop_type_changed(self) -> None:
        ctype = str(self.stop_type_combo.currentData() or "duration_seconds")
        _, placeholder = _STOP_CONDITION_LABELS.get(ctype, (ctype, ""))
        self.stop_value_edit.setPlaceholderText(placeholder)

    def _on_add_stop_condition(self) -> None:
        ctype = str(self.stop_type_combo.currentData() or "duration_seconds")
        raw = self.stop_value_edit.text().strip()
        if not raw:
            self.config_status_label.setText("请输入停止条件的目标值")
            return
        try:
            if ctype == "end_time_hhmm":
                if not _HHMM_RE.match(raw):
                    raise ValueError("截止时间格式必须为 HH:MM (00:00-23:59)")
                cond = StopCondition(type=ctype, value=raw).validate()  # type: ignore[arg-type]
            else:
                num = int(raw) if raw.isdigit() else float(raw)
                cond = StopCondition(type=ctype, value=num).validate()  # type: ignore[arg-type]
            self._stop_conditions.append(cond)
            self._render_stop_conditions()
            self._sync_quick_stop_from_model()
            self.stop_value_edit.clear()
            self._set_dirty(True)
            self.config_status_label.setText(f"已添加停止条件: {cond.type} = {cond.value}")
        except Exception as exc:
            self.config_status_label.setText(f"停止条件无效: {exc}")
            self.controller.toast_requested.emit(f"停止条件无效: {exc}", "warning")

    def _on_remove_stop_condition(self) -> None:
        row = self.stop_cond_list.currentRow()
        if 0 <= row < len(self._stop_conditions):
            self._stop_conditions.pop(row)
            self._render_stop_conditions()
            self._sync_quick_stop_from_model()
            self._set_dirty(True)

    def _render_stop_conditions(self) -> None:
        self.stop_cond_list.clear()
        for cond in self._stop_conditions:
            lbl, _ = _STOP_CONDITION_LABELS.get(cond.type, (cond.type, ""))
            item = QListWidgetItem(f"{lbl} [{cond.type}] = {cond.value}")
            self.stop_cond_list.addItem(item)
        self._update_stop_summaries()

    def _update_stop_summaries(self) -> None:
        total = len(self._stop_conditions)
        op = self._stop_operator or "ANY"
        if total == 0:
            self.advanced_stop_section.set_summary("未设置停机规则")
            self.quick_stop_note_label.setText("当前未设置自动停机条件，任务将持续运行直到手动停止。")
            return

        self.advanced_stop_section.set_summary(f"{op} · {total} 条规则")
        extra_types = [c for c in self._stop_conditions if c.type not in ("duration_seconds", "max_battles")]
        parts: list[str] = []
        if op == "ALL":
            parts.append("当前保留高阶组合规则 ALL（需全部条件同时满足才会停止）")
        else:
            parts.append("当前为 ANY（任一条件满足即自动停止）")
        if extra_types:
            parts.append(f"含 {len(extra_types)} 项高阶条件（金币/经验/任务/定时）")
        self.quick_stop_note_label.setText("；".join(parts) + "。")

    # ------------------------------------------------------------------
    # Custom steps editor
    # ------------------------------------------------------------------
    def _on_step_action_changed(self) -> None:
        act = str(self.step_action_combo.currentData() or "wait_scene")
        is_roi = act == "click_roi"
        self.step_target_edit.setVisible(not is_roi)
        self.roi_widget.setVisible(is_roi)
        placeholders = {
            "wait_scene": "输入目标场景名，如 LOBBY / BATTLE_SETTLEMENT",
            "press_key": "输入白名单按键，如 SPACE / ENTER / W",
            "sleep_ms": "输入等待毫秒数，如 500",
        }
        self.step_target_edit.setPlaceholderText(placeholders.get(act, "输入目标"))

    def _on_add_custom_step(self) -> None:
        act = str(self.step_action_combo.currentData() or "wait_scene")
        timeout_ms = int(self.step_timeout_spin.value())
        try:
            if act == "click_roi":
                target: str | list[float] = [round(sp.value(), 4) for sp in self.roi_spins]
            else:
                target = self.step_target_edit.text().strip()
            step = CustomStep(action=act, target=target, timeout_ms=timeout_ms).validate()  # type: ignore[arg-type]
            self._custom_steps.append(step)
            self._render_custom_steps()
            self._set_dirty(True)
            self.config_status_label.setText(f"已添加自定义步骤: {step.action}")
        except Exception as exc:
            self.config_status_label.setText(f"自定义步骤无效: {exc}")
            self.controller.toast_requested.emit(f"自定义步骤无效: {exc}", "warning")

    def _on_remove_custom_step(self) -> None:
        row = self.steps_table.currentRow()
        if 0 <= row < len(self._custom_steps):
            self._custom_steps.pop(row)
            self._render_custom_steps()
            self._set_dirty(True)

    def _move_custom_step(self, delta: int) -> None:
        row = self.steps_table.currentRow()
        new_row = row + delta
        if 0 <= row < len(self._custom_steps) and 0 <= new_row < len(self._custom_steps):
            self._custom_steps[row], self._custom_steps[new_row] = (
                self._custom_steps[new_row],
                self._custom_steps[row],
            )
            self._render_custom_steps()
            self.steps_table.selectRow(new_row)
            self._set_dirty(True)

    def _render_custom_steps(self) -> None:
        self.steps_table.setRowCount(len(self._custom_steps))
        for idx, step in enumerate(self._custom_steps):
            target_str = (
                f"[{', '.join(f'{v:.3f}' for v in step.target)}]"
                if isinstance(step.target, list)
                else str(step.target)
            )
            for col_idx, val in enumerate(
                [str(idx + 1), step.action, target_str, str(step.timeout_ms)]
            ):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.steps_table.setItem(idx, col_idx, item)
        self.custom_section.set_summary(
            f"已配置 {len(self._custom_steps)} 个步骤" if self._custom_steps else "未配置步骤"
        )

    def build_task_config(self) -> TaskConfig:
        mode = str(self.mode_combo.currentData() or "comprehensive")
        if mode not in VALID_TASK_MODES:
            raise ValueError(f"不支持的任务模式: {mode}")
        src = str(self.source_mode_combo.currentData() or "mock")
        widgets = self._mode_param_widgets[mode]

        target_gold = (
            int(widgets["target_gold_delta"].value())
            if "target_gold_delta" in widgets
            else 0
        )
        target_exp = (
            int(widgets["target_exp_delta"].value())
            if "target_exp_delta" in widgets
            else 0
        )

        stop_cfg = StopConditionsConfig(
            operator=str(self._stop_operator or self.stop_operator_combo.currentData() or "ANY"),  # type: ignore[arg-type]
            conditions=list(self._stop_conditions),
        ).validate()

        sched_cfg = ScheduledStartConfig(
            enabled=self.sched_enabled_chk.isChecked(),
            target_time_hhmm=self.sched_time_edit.text().strip() or "08:00",
        ).validate()

        notif_cfg = EndNotificationConfig(
            desktop_toast=self.notif_desktop_chk.isChecked(),
            in_app_banner=self.notif_banner_chk.isChecked(),
            sound_enabled=self.notif_sound_chk.isChecked(),
        )

        return TaskConfig(
            mode=mode,  # type: ignore[arg-type]
            source_mode=src,  # type: ignore[arg-type]
            stop_conditions=stop_cfg,
            scheduled_start=sched_cfg,
            close_game_on_finish=self.close_game_chk.isChecked(),
            end_notification=notif_cfg,
            steps=list(self._custom_steps),
            target_gold_delta=target_gold,
            target_exp_delta=target_exp,
            max_retries_per_fault=int(self.max_retries_spin.value()),
            consecutive_failure_limit=int(self.consecutive_failure_spin.value()),
            no_progress_timeout_seconds=float(self.no_progress_spin.value()),
            action_delay_ms=int(self.action_delay_spin.value()),
        ).validate()

    def _on_apply_config_clicked(self) -> None:
        try:
            cfg = self.build_task_config()
        except Exception as exc:
            self.config_status_label.setText(f"配置无效: {exc}")
            self.controller.toast_requested.emit(f"配置无效: {exc}", "error")
            return
        prev_dirty = self._dirty
        self._dirty = False
        ok, msg = self.controller.update_task_config(cfg)
        self.config_status_label.setText(msg)
        if ok:
            self._set_dirty(False)
            self.controller.toast_requested.emit("任务与模式配置已应用", "success")
        else:
            self._set_dirty(prev_dirty)
            self.controller.toast_requested.emit(msg, "error")


__all__ = ["TasksConfigPage"]

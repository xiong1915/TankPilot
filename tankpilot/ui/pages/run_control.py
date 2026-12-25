"""Run Control page: window picker, run controls, plain-Chinese live progress, and collapsible diagnostics."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tankpilot.capture.window_finder import WindowInfo
from tankpilot.engine.metrics import MetricsSample
from tankpilot.engine.runner import RunnerStatusSnapshot
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets.common import (
    BadgeVariant,
    Card,
    CollapsibleSection,
    EmptyStateWidget,
    SourceModeBadge,
    StatusBadge,
)

_STATE_MAP: dict[str, tuple[str, BadgeVariant]] = {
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

_SCENE_LABELS: dict[str, str] = {
    "UNKNOWN": "等待识别",
    "LOBBY": "游戏大厅",
    "MODE_SELECT": "模式选择",
    "MATCHMAKING": "匹配等待",
    "LOADING": "加载中",
    "IN_BATTLE": "战斗画面",
    "BATTLE_SETTLEMENT": "战后结算",
    "REWARDS": "奖励领取",
    "POPUP": "提示弹窗",
}

_STOP_TYPE_LABELS: dict[str, str] = {
    "duration_seconds": "运行时长",
    "max_battles": "最多局数",
    "gold_delta": "金币增量",
    "exp_delta": "经验增量",
    "tasks_completed": "完成任务",
    "end_time_hhmm": "定时结束",
}


def _format_stop_condition(ctype: str, value: Any) -> str:
    label = _STOP_TYPE_LABELS.get(ctype, ctype)
    if ctype == "duration_seconds":
        mins = max(1, int(round(int(value) / 60.0)))
        return f"{label} {mins} 分钟"
    if ctype == "max_battles":
        return f"{label} {value} 局"
    return f"{label} {value}"


class RunControlPage(QWidget):
    """运行详情与控制页：实时状态、窗口选择与可折叠技术诊断。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("RunControlPage")
        self._windows_by_hwnd: dict[int, WindowInfo] = {}
        self._license_summary: dict[str, Any] = {}

        self._build_ui()
        self._connect_signals()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(2, 2, 6, 16)
        root.setSpacing(12)
        scroll.setWidget(container)

        # 1. Primary Run Controls + Plain-Chinese Live Progress
        ctrl_card = Card("实时运行控制", "所有启动操作均经过授权与安全门禁校验")
        if ctrl_card.header_layout is not None:
            self.source_badge = SourceModeBadge(self.controller.get_source_mode())
            ctrl_card.header_layout.addWidget(self.source_badge)
            self.fsm_badge = StatusBadge("空闲", "neutral")
            ctrl_card.header_layout.addWidget(self.fsm_badge)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.start_btn = QPushButton("启动任务")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.clicked.connect(self._on_start_clicked)
        ctrl_row.addWidget(self.start_btn)

        self.pause_resume_btn = QPushButton("暂停")
        self.pause_resume_btn.clicked.connect(self._on_pause_resume_clicked)
        ctrl_row.addWidget(self.pause_resume_btn)

        self.stop_btn = QPushButton("正常停止")
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        ctrl_row.addWidget(self.stop_btn)

        self.emergency_stop_btn = QPushButton("紧急停止")
        self.emergency_stop_btn.setObjectName("DangerButton")
        self.emergency_stop_btn.setToolTip("立即中断全部挂起动作并释放按键/鼠标状态")
        self.emergency_stop_btn.clicked.connect(self._on_emergency_stop_clicked)
        ctrl_row.addWidget(self.emergency_stop_btn)

        self.reload_templates_btn = QPushButton("重载模板")
        self.reload_templates_btn.clicked.connect(self.controller.reload_templates)
        ctrl_row.addWidget(self.reload_templates_btn)

        ctrl_row.addStretch(1)

        self.low_resource_chk = QCheckBox("低资源模式")
        self.low_resource_chk.setChecked(self.controller.app_config.low_resource_mode)
        self.low_resource_chk.toggled.connect(self.controller.set_low_resource_mode)
        ctrl_row.addWidget(self.low_resource_chk)
        ctrl_card.body_layout().addLayout(ctrl_row)

        self.control_hint_label = QLabel("")
        self.control_hint_label.setObjectName("MutedLabel")
        self.control_hint_label.setWordWrap(True)
        ctrl_card.body_layout().addWidget(self.control_hint_label)

        live_grid = QGridLayout()
        live_grid.setSpacing(8)
        self.mode_label = QLabel("当前方案: -")
        self.scene_label = QLabel("当前画面阶段: 等待识别 (0.00)")
        self.duration_label = QLabel("运行时长: 00:00:00")
        self.progress_label = QLabel("对局进度: 0 场 (胜 0 / 负 0) · 金币 +0 · 经验 +0 · 任务 0")
        self.progress_label.setWordWrap(True)
        self.stop_cond_label = QLabel("停机条件: 不限")
        self.stop_cond_label.setObjectName("MutedLabel")
        self.stop_cond_label.setWordWrap(True)

        live_grid.addWidget(self.mode_label, 0, 0)
        live_grid.addWidget(self.scene_label, 0, 1)
        live_grid.addWidget(self.duration_label, 0, 2)
        live_grid.addWidget(self.progress_label, 1, 0, 1, 3)
        live_grid.addWidget(self.stop_cond_label, 2, 0, 1, 3)
        ctrl_card.body_layout().addLayout(live_grid)
        root.addWidget(ctrl_card)

        # 2. Target Window Binding Card
        win_card = Card("目标窗口选择", "选择《巅峰坦克》或 Mock 游戏窗口；未指定时启动会自动查找")
        pick_row = QHBoxLayout()
        pick_row.setSpacing(8)
        self.window_combo = QComboBox()
        self.window_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.window_combo.setMinimumContentsLength(22)
        self.window_combo.currentIndexChanged.connect(self._on_window_selected)
        pick_row.addWidget(self.window_combo, 1)

        self.refresh_windows_btn = QPushButton("刷新窗口")
        self.refresh_windows_btn.clicked.connect(self._on_refresh_windows_clicked)
        pick_row.addWidget(self.refresh_windows_btn)

        self.auto_find_btn = QPushButton("自动查找游戏窗口")
        self.auto_find_btn.setObjectName("PrimaryButton")
        self.auto_find_btn.clicked.connect(self._on_auto_find_clicked)
        pick_row.addWidget(self.auto_find_btn)
        win_card.body_layout().addLayout(pick_row)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(8)
        self.window_summary_label = QLabel("当前绑定：自动查找（未指定特定窗口）")
        self.window_summary_label.setObjectName("MutedLabel")
        self.window_summary_label.setWordWrap(True)
        tools_row.addWidget(self.window_summary_label, 1)

        self.launch_mock_btn = QPushButton("启动 Mock 游戏")
        self.launch_mock_btn.clicked.connect(self.controller.launch_mock_game)
        tools_row.addWidget(self.launch_mock_btn)

        self.launch_capture_btn = QPushButton("启动 TankPilot Capture")
        self.launch_capture_btn.clicked.connect(self.controller.launch_capture_tool)
        tools_row.addWidget(self.launch_capture_btn)
        win_card.body_layout().addLayout(tools_row)
        root.addWidget(win_card)

        # 3. Collapsible Window Technical Diagnostics (HWND / DPI / UIPI / Backend)
        self.window_tech_section = CollapsibleSection(
            "窗口底层技术参数（HWND / DPI / UIPI / 捕获后端）",
            "排障时展开查看窗口句柄、DPI 缩放与权限隔离状态",
            expanded=False,
        )
        info_grid = QGridLayout()
        info_grid.setSpacing(8)
        self.hwnd_label = QLabel("HWND: 未绑定（自动匹配）")
        self.res_label = QLabel("客户区分辨率: 不可用")
        self.dpi_label = QLabel("DPI / 缩放: 不可用")
        self.backend_label = QLabel(f"捕获后端: {self.controller.app_config.capture_backend}")
        self.uipi_label = QLabel("UIPI 权限状态: 未知")
        for lbl in (self.hwnd_label, self.res_label, self.dpi_label, self.backend_label, self.uipi_label):
            lbl.setObjectName("MonoLabel")
        info_grid.addWidget(self.hwnd_label, 0, 0)
        info_grid.addWidget(self.res_label, 0, 1)
        info_grid.addWidget(self.dpi_label, 0, 2)
        info_grid.addWidget(self.backend_label, 1, 0)
        info_grid.addWidget(self.uipi_label, 1, 1, 1, 2)
        self.window_tech_section.body_layout().addLayout(info_grid)
        root.addWidget(self.window_tech_section)

        # 4. Collapsible Performance Telemetry
        self.telemetry_section = CollapsibleSection(
            "实时性能遥测（CPU / 内存 / GPU / OCR 延迟）",
            "采样数据来自真实系统接口，不可用时绝不伪造",
            expanded=False,
        )
        self.telemetry_label = QLabel("CPU: 不可用 | RSS: 不可用 | GPU: 不可用 | FPS: 不可用 | OCR: 不可用")
        self.telemetry_label.setObjectName("MonoLabel")
        self.telemetry_label.setWordWrap(True)
        self.telemetry_section.body_layout().addWidget(self.telemetry_label)
        root.addWidget(self.telemetry_section)

        # 5. Collapsible Diagnostic Screenshots List
        self.diag_section = CollapsibleSection(
            "异常诊断记录与截图",
            "仅在异常暂停或故障停止且开启诊断截图时落盘，受本地配额限制",
            expanded=False,
        )
        self.diag_table = QTableWidget(0, 5)
        self.diag_table.setHorizontalHeaderLabels(["时间", "错误码", "诊断信息", "截图路径", "大小"])
        self.diag_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.diag_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.diag_table.verticalHeader().setVisible(False)
        self.diag_table.setMinimumHeight(170)
        hdr = self.diag_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.diag_section.body_layout().addWidget(self.diag_table)

        self.diag_empty = EmptyStateWidget(
            "暂无数据",
            "尚未产生任何异常诊断记录或故障截图。",
        )
        self.diag_section.body_layout().addWidget(self.diag_empty)
        root.addWidget(self.diag_section)
        root.addStretch(1)

    def _connect_signals(self) -> None:
        self.controller.windows_refreshed.connect(self._on_windows_refreshed)
        self.controller.state_changed.connect(self._on_state_changed)
        self.controller.metrics_updated.connect(self._on_metrics_updated)
        self.controller.license_changed.connect(self._on_license_changed)
        self.controller.source_mode_changed.connect(self.source_badge.set_source_mode)
        self.controller.pages_refresh_requested.connect(self.refresh)

    def _on_license_changed(self, summary: dict[str, Any]) -> None:
        self._license_summary = dict(summary or {})
        self._update_controls()

    def apply_theme(self, theme_mode: str) -> None:
        _ = theme_mode

    def refresh(self) -> None:
        self.source_badge.set_source_mode(self.controller.get_source_mode())
        self.backend_label.setText(f"捕获后端: {self.controller.app_config.capture_backend}")
        self.low_resource_chk.blockSignals(True)
        self.low_resource_chk.setChecked(self.controller.app_config.low_resource_mode)
        self.low_resource_chk.blockSignals(False)

        self._on_windows_refreshed(self.controller.get_cached_windows())
        self._license_summary = self.controller.get_license_status()
        self._on_state_changed(self.controller.get_runner_snapshot())
        metrics = self.controller.get_latest_metrics()
        if metrics is not None:
            self._on_metrics_updated(metrics)
        self._refresh_diagnostics()
        self._refresh_stop_conditions_text()

    def _on_refresh_windows_clicked(self) -> None:
        self.refresh_windows_btn.setEnabled(False)
        self.controller.refresh_windows_async()

    def _on_auto_find_clicked(self) -> None:
        win = self.controller.auto_find_game_window()
        if win is None:
            self.controller.toast_requested.emit("未自动检测到匹配的游戏或 Mock 窗口", "warning")
            return
        self._on_windows_refreshed(self.controller.get_cached_windows() or [win])
        idx = self.window_combo.findData(win.hwnd)
        if idx >= 0:
            self.window_combo.setCurrentIndex(idx)
        self._apply_window_info(win)
        self.controller.toast_requested.emit(f"已绑定目标窗口: {win.title} (HWND={win.hwnd})", "success")

    def _on_windows_refreshed(self, windows: list[Any]) -> None:
        self.refresh_windows_btn.setEnabled(True)
        selected = self.controller.get_selected_hwnd()
        self._windows_by_hwnd.clear()

        self.window_combo.blockSignals(True)
        self.window_combo.clear()
        self.window_combo.addItem("自动查找目标窗口", 0)
        for win in windows:
            if isinstance(win, WindowInfo):
                self._windows_by_hwnd[win.hwnd] = win
                pct = int(round(win.scaling * 100))
                self.window_combo.addItem(
                    f"[{win.hwnd}] {win.title} ({win.client_width}x{win.client_height} @ {pct}%)",
                    win.hwnd,
                )
        idx = self.window_combo.findData(selected)
        if idx >= 0:
            self.window_combo.setCurrentIndex(idx)
        self.window_combo.blockSignals(False)
        self._apply_window_info(self._windows_by_hwnd.get(selected))

    def _on_window_selected(self) -> None:
        hwnd = int(self.window_combo.currentData() or 0)
        self.controller.set_selected_hwnd(hwnd)
        self._apply_window_info(self._windows_by_hwnd.get(hwnd))

    def _apply_window_info(self, win: WindowInfo | None) -> None:
        if win is None:
            hwnd = self.controller.get_selected_hwnd()
            self.window_summary_label.setText(
                f"当前绑定：HWND {hwnd}" if hwnd > 0 else "当前绑定：自动查找（未指定特定窗口）"
            )
            self.hwnd_label.setText(f"HWND: {hwnd if hwnd > 0 else '自动匹配'}")
            self.res_label.setText("客户区分辨率: 不可用")
            self.dpi_label.setText("DPI / 缩放: 不可用")
            self.uipi_label.setText("UIPI 权限状态: 待检测")
            self.window_tech_section.set_summary("自动匹配")
            return

        uipi_txt = "权限正常" if win.uipi_accessible else "权限受限"
        self.window_summary_label.setText(
            f"当前绑定：{win.title} ({win.client_width}x{win.client_height} · {uipi_txt})"
        )
        self.hwnd_label.setText(f"HWND: {win.hwnd} ({win.process_name})")
        self.res_label.setText(f"客户区分辨率: {win.client_width}x{win.client_height}")
        self.dpi_label.setText(f"DPI / 缩放: {win.dpi} ({win.scaling * 100:.0f}%)")
        if win.uipi_accessible:
            self.uipi_label.setText("UIPI 权限状态: 可正常发送输入")
        else:
            self.uipi_label.setText(f"UIPI 受限: {win.uipi_error}")
        self.window_tech_section.set_summary(
            f"HWND {win.hwnd} · {win.client_width}x{win.client_height} · {uipi_txt}"
        )

    def _refresh_stop_conditions_text(self) -> None:
        sc = self.controller.get_task_config().stop_conditions
        if not sc.conditions:
            self.stop_cond_label.setText("停机条件: 不限（持续运行直到手动停止或达成模式目标）")
        else:
            op_label = "满足全部" if sc.operator == "ALL" else "满足任一"
            parts = [_format_stop_condition(c.type, c.value) for c in sc.conditions]
            self.stop_cond_label.setText(f"停机条件（{op_label}）: " + "；".join(parts))

    def _on_state_changed(self, snapshot: object) -> None:
        if not isinstance(snapshot, RunnerStatusSnapshot):
            return
        label, variant = _STATE_MAP.get(snapshot.state, (snapshot.state, "neutral"))
        if snapshot.is_waiting_schedule:
            label = f"定时等待 ({int(snapshot.scheduled_remaining_s)}s)"
            variant = "info"
        self.fsm_badge.set_status(label, variant)
        self.mode_label.setText(f"当前方案: {_MODE_LABELS.get(snapshot.mode, snapshot.mode)}")
        scene_cn = _SCENE_LABELS.get(snapshot.current_scene, snapshot.current_scene)
        self.scene_label.setText(
            f"当前画面阶段: {scene_cn} ({snapshot.scene_confidence:.2f})"
        )
        self.progress_label.setText(
            f"对局进度: {snapshot.battles_total} 场 (胜 {snapshot.battles_win} / 负 {snapshot.battles_loss}) · "
            f"金币 {snapshot.gold_delta:+d} · 经验 {snapshot.exp_delta:+d} · 任务 {snapshot.tasks_completed}"
        )
        total = max(0, int(round(snapshot.duration_seconds)))
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        self.duration_label.setText(f"运行时长: {h:02d}:{m:02d}:{s:02d}")
        self._refresh_stop_conditions_text()
        self._update_controls(snapshot)

    def _update_controls(self, snap: RunnerStatusSnapshot | None = None) -> None:
        snapshot = snap or self.controller.get_runner_snapshot()
        lic = self._license_summary or {"valid": False, "code": "UNLICENSED", "message": "未激活"}
        valid = bool(lic.get("valid", False))

        self.start_btn.setEnabled(valid and not snapshot.is_running)
        if not valid:
            self.start_btn.setToolTip(f"授权无效 ({lic.get('code', 'UNLICENSED')})，无法启动任务")
        elif snapshot.is_running:
            self.start_btn.setToolTip("任务正在运行中")
        else:
            self.start_btn.setToolTip("启动当前配置的任务")

        self.pause_resume_btn.setEnabled(snapshot.is_running)
        self.pause_resume_btn.setText("恢复" if snapshot.is_paused else "暂停")
        self.pause_resume_btn.setToolTip(
            "恢复或暂停当前任务" if snapshot.is_running else "当前没有运行中的任务"
        )

        self.stop_btn.setEnabled(snapshot.is_running)
        self.stop_btn.setToolTip(
            "安全停止当前任务并落库" if snapshot.is_running else "当前没有运行中的任务"
        )

        if not valid:
            self.control_hint_label.setText(f"核心启动已锁定：{lic.get('message', '未激活有效授权')}")
        elif snapshot.last_error:
            self.control_hint_label.setText(f"最近提示/异常: {snapshot.last_error}")
        elif snapshot.stop_reason:
            self.control_hint_label.setText(f"最近停止原因: {snapshot.stop_reason}")
        else:
            self.control_hint_label.setText("")

    def _on_metrics_updated(self, sample: object) -> None:
        if not isinstance(sample, MetricsSample):
            return
        gpu_str = f"{sample.gpu_usage_percent:.1f}%" if sample.gpu_usage_percent is not None else "不可用"
        self.telemetry_label.setText(
            f"CPU: {sample.cpu_percent:.1f}% | RSS: {sample.memory_rss_mb:.1f} MB | "
            f"GPU: {gpu_str} | 捕获 FPS: {sample.capture_fps:.1f} | "
            f"OCR 延迟: {sample.ocr_latency_ms:.1f} ms | 识别: {sample.recognize_latency_ms:.1f} ms"
        )
        self.telemetry_section.set_summary(
            f"CPU {sample.cpu_percent:.1f}% · RSS {sample.memory_rss_mb:.0f} MB · {sample.capture_fps:.1f} FPS"
        )

    def _refresh_diagnostics(self) -> None:
        records = self.controller.list_diagnostic_records(limit=30)
        has_rows = len(records) > 0
        self.diag_table.setVisible(has_rows)
        self.diag_empty.setVisible(not has_rows)
        self.diag_section.set_summary(f"{len(records)} 条记录" if has_rows else "无异常")
        if not has_rows:
            self.diag_table.setRowCount(0)
            return
        self.diag_table.setRowCount(len(records))
        for idx, rec in enumerate(records):
            size_kb = f"{rec.size_bytes / 1024.0:.1f} KB" if rec.size_bytes > 0 else "-"
            vals = [
                rec.created_at,
                rec.error_code,
                rec.message,
                rec.screenshot_path or "无截图",
                size_kb,
            ]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                self.diag_table.setItem(idx, col, item)

    def _on_start_clicked(self) -> None:
        hwnd = int(self.window_combo.currentData() or 0)
        self.controller.start_task(hwnd=hwnd)

    def _on_pause_resume_clicked(self) -> None:
        snap = self.controller.get_runner_snapshot()
        if snap.is_paused:
            self.controller.resume_task()
        else:
            self.controller.pause_task()

    def _on_stop_clicked(self) -> None:
        self.controller.stop_task("run_control_stop")

    def _on_emergency_stop_clicked(self) -> None:
        self.controller.emergency_stop("run_control_emergency_stop")


__all__ = ["RunControlPage"]

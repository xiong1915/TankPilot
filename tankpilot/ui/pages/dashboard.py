"""Dashboard overview page showing live state, SQLite KPIs, quick actions, and recent sessions."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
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

from tankpilot.core.models import RunSession
from tankpilot.engine.metrics import MetricsSample
from tankpilot.engine.runner import RunnerStatusSnapshot
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets.common import (
    BadgeVariant,
    Card,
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


def _format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class DashboardPage(QWidget):
    """总览仪表盘页面：聚合状态机、授权、SQLite 收益与系统遥测。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("DashboardPage")
        self._license_summary: dict[str, Any] = {}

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
        root.setSpacing(14)
        scroll.setWidget(container)

        # Row 1 KPI cards: FSM/License, Duration, Battles, Gold/Exp
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(12)

        self.state_card = MetricStatCard(
            "运行状态与授权",
            "空闲",
            "授权状态检查中",
            badge_text="空闲",
            badge_variant="neutral",
        )
        self.duration_card = MetricStatCard("累计运行时长", "暂无数据", "尚未产生运行记录")
        self.battles_card = MetricStatCard("累计对局 (胜/负)", "暂无数据", "暂无对局记录")
        self.yield_card = MetricStatCard("金币 / 经验增量", "暂无数据", "暂无时均收益数据")

        # Row 2 Telemetry cards: CPU, RSS, GPU, FPS/OCR
        self.cpu_card = MetricStatCard("CPU 占用", "不可用", "等待遥测采样")
        self.mem_card = MetricStatCard("内存占用 (RSS)", "不可用", "等待遥测采样")
        self.gpu_card = MetricStatCard("GPU 占用", "不可用", "仅在可用时读取，绝不伪造")
        self.perf_card = MetricStatCard("捕获 FPS / OCR 延迟", "不可用", "等待视觉管线采样")

        kpi_grid.addWidget(self.state_card, 0, 0)
        kpi_grid.addWidget(self.duration_card, 0, 1)
        kpi_grid.addWidget(self.battles_card, 0, 2)
        kpi_grid.addWidget(self.yield_card, 0, 3)
        kpi_grid.addWidget(self.cpu_card, 1, 0)
        kpi_grid.addWidget(self.mem_card, 1, 1)
        kpi_grid.addWidget(self.gpu_card, 1, 2)
        kpi_grid.addWidget(self.perf_card, 1, 3)
        for col in range(4):
            kpi_grid.setColumnStretch(col, 1)
        root.addLayout(kpi_grid)

        # Quick Actions Card
        actions_card = Card("快捷操作", "一键启停、紧急中断与本地模拟/采集工具入口")
        if actions_card.header_layout is not None:
            self.source_badge = SourceModeBadge(self.controller.get_source_mode())
            actions_card.header_layout.addWidget(self.source_badge)
            self.template_badge = StatusBadge("模板检查中", "neutral")
            actions_card.header_layout.addWidget(self.template_badge)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.start_pause_btn = QPushButton("一键启动")
        self.start_pause_btn.setObjectName("PrimaryButton")
        self.start_pause_btn.clicked.connect(self._on_start_pause_clicked)
        btn_row.addWidget(self.start_pause_btn)

        self.emergency_stop_btn = QPushButton("紧急停止")
        self.emergency_stop_btn.setObjectName("DangerButton")
        self.emergency_stop_btn.setToolTip("立即中断全部待执行操作并释放输入控制状态")
        self.emergency_stop_btn.clicked.connect(self._on_emergency_stop_clicked)
        btn_row.addWidget(self.emergency_stop_btn)

        self.launch_mock_btn = QPushButton("启动 Mock 游戏")
        self.launch_mock_btn.setToolTip("启动独立模拟游戏窗口用于联调与测试")
        self.launch_mock_btn.clicked.connect(self.controller.launch_mock_game)
        btn_row.addWidget(self.launch_mock_btn)

        self.launch_capture_btn = QPushButton("启动 TankPilot Capture")
        self.launch_capture_btn.setToolTip("启动独立素材采集工具以采集真实客户端截图")
        self.launch_capture_btn.clicked.connect(self.controller.launch_capture_tool)
        btn_row.addWidget(self.launch_capture_btn)

        btn_row.addStretch(1)

        self.refresh_btn = QPushButton("刷新数据")
        self.refresh_btn.clicked.connect(self.refresh)
        btn_row.addWidget(self.refresh_btn)

        actions_card.body_layout().addLayout(btn_row)

        self.action_hint_label = QLabel("")
        self.action_hint_label.setObjectName("MutedLabel")
        self.action_hint_label.setWordWrap(True)
        actions_card.body_layout().addWidget(self.action_hint_label)
        root.addWidget(actions_card)

        # Recent Sessions Table Card
        sessions_card = Card("近期运行会话", "来自本地 SQLite run_sessions（区分 MOCK / REAL 素材来源）")
        self.sessions_table = QTableWidget(0, 9)
        self.sessions_table.setHorizontalHeaderLabels(
            ["会话 ID", "模式", "素材源", "状态", "场次 (胜/负)", "金币变化", "经验变化", "时长", "开始时间"]
        )
        self.sessions_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sessions_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.sessions_table.setAlternatingRowColors(True)
        self.sessions_table.verticalHeader().setVisible(False)
        self.sessions_table.setMinimumHeight(240)
        header = self.sessions_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        sessions_card.body_layout().addWidget(self.sessions_table)

        self.sessions_empty = EmptyStateWidget(
            "暂无数据",
            "本地 SQLite 尚无运行记录。激活授权并启动任务后，将在此展示真实统计与会话历史。",
        )
        sessions_card.body_layout().addWidget(self.sessions_empty)
        root.addWidget(sessions_card, 1)

    def _connect_signals(self) -> None:
        self.controller.state_changed.connect(self._on_state_changed)
        self.controller.metrics_updated.connect(self._on_metrics_updated)
        self.controller.license_changed.connect(self._on_license_changed)
        self.controller.source_mode_changed.connect(self._on_source_mode_changed)
        self.controller.pages_refresh_requested.connect(self.refresh)

    def apply_theme(self, theme_mode: str) -> None:
        # Standard QSS widgets auto-refresh on MainWindow stylesheet update.
        _ = theme_mode

    def refresh(self) -> None:
        self._refresh_sqlite_summary()
        self._refresh_recent_sessions()
        self._license_summary = self.controller.get_license_status()
        self._on_state_changed(self.controller.get_runner_snapshot())
        self._on_source_mode_changed(self.controller.get_source_mode())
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
            else ("已授权" if lic.get("valid") else f"未授权 ({lic.get('code', 'UNLICENSED')})")
        )
        self.state_card.set_value(
            label,
            f"授权: {lic_txt} · 模式: {_MODE_LABELS.get(snapshot.mode, snapshot.mode)}",
            badge_text=label,
            badge_variant=variant,
        )
        self._update_action_buttons(snapshot, lic)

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
                "真实素材模板 manifest.json 缺失或处于占位状态，请先使用 TankPilot Capture 采集并配置"
            )

    def _update_action_buttons(self, snap: RunnerStatusSnapshot, lic: dict[str, Any]) -> None:
        valid = bool(lic.get("valid", False))
        if snap.is_running:
            if snap.is_paused:
                self.start_pause_btn.setText("恢复任务")
                self.start_pause_btn.setEnabled(valid)
                self.start_pause_btn.setToolTip(
                    "恢复当前暂停的任务" if valid else "授权无效，无法恢复任务"
                )
            else:
                self.start_pause_btn.setText("暂停任务")
                self.start_pause_btn.setEnabled(True)
                self.start_pause_btn.setToolTip("暂停当前运行中的任务")
        else:
            self.start_pause_btn.setText("一键启动")
            self.start_pause_btn.setEnabled(valid)
            self.start_pause_btn.setToolTip(
                "按当前任务配置启动视觉自动化任务 (Ctrl+Shift+S)"
                if valid
                else f"当前未激活或授权无效 ({lic.get('code', 'UNLICENSED')})，请先在「授权管理」激活后再启动"
            )

        tpl = self.controller.get_template_status()
        hints: list[str] = []
        if not valid:
            hints.append(f"启动已锁定：{lic.get('message', '未激活授权')}。")
        if tpl["source_mode"] == "mock":
            hints.append("当前为 [MOCK 模拟环境]，可点击「启动 Mock 游戏」进行本地闭环测试。")
        elif not tpl["is_ready"]:
            hints.append(
                f"当前为 [REAL 真实环境]，但模板未就绪 ({tpl['status']})，请参考 assets/CAPTURE_CHECKLIST.md。"
            )
        self.action_hint_label.setText(" ".join(hints))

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

    def _on_start_pause_clicked(self) -> None:
        self.controller.toggle_start_pause()

    def _on_emergency_stop_clicked(self) -> None:
        self.controller.emergency_stop("dashboard_emergency_stop")


__all__ = ["DashboardPage"]

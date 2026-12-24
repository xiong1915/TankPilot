"""Statistics page: SQLite period aggregations, line chart, mode breakdown, battles, CSV export."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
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

from tankpilot.core.config import VALID_TASK_MODES
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets.common import (
    Card,
    ChartSeries,
    EmptyStateWidget,
    MetricStatCard,
    SimpleLineChart,
)

_MODE_NAMES: dict[str, str] = {
    "comprehensive": "综合托管",
    "gold_target": "金币目标",
    "exp_target": "经验目标",
    "daily_tasks": "日常任务",
    "custom": "自定义流程",
}


class StatsPage(QWidget):
    """数据统计页：按日/周/月、素材源与模式筛选，展示真实 SQLite 聚合图表与 CSV 导出。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("StatsPage")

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
        root.setSpacing(14)
        scroll.setWidget(container)

        # Filter & Export bar
        filter_card = Card("统计筛选与 CSV 导出", "按粒度、素材源 ([MOCK]/[REAL]) 与任务模式筛选本地历史统计")
        f_row = QHBoxLayout()
        f_row.setSpacing(8)

        f_row.addWidget(QLabel("粒度:"))
        self.granularity_combo = QComboBox()
        self.granularity_combo.addItem("按日 (daily)", "daily")
        self.granularity_combo.addItem("按周 (weekly)", "weekly")
        self.granularity_combo.addItem("按月 (monthly)", "monthly")
        self.granularity_combo.currentIndexChanged.connect(self.refresh)
        f_row.addWidget(self.granularity_combo)

        f_row.addWidget(QLabel("素材源:"))
        self.source_combo = QComboBox()
        self.source_combo.addItem("全部", "")
        self.source_combo.addItem("MOCK 模拟", "mock")
        self.source_combo.addItem("REAL 真实", "real")
        self.source_combo.currentIndexChanged.connect(self.refresh)
        f_row.addWidget(self.source_combo)

        f_row.addWidget(QLabel("任务模式:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("全部模式", "")
        for m in VALID_TASK_MODES:
            self.mode_combo.addItem(f"{_MODE_NAMES.get(m, m)} ({m})", m)
        self.mode_combo.currentIndexChanged.connect(self.refresh)
        f_row.addWidget(self.mode_combo)

        f_row.addStretch(1)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self.refresh)
        f_row.addWidget(self.refresh_btn)

        self.export_sessions_btn = QPushButton("导出会话 CSV")
        self.export_sessions_btn.clicked.connect(self._on_export_sessions_csv)
        f_row.addWidget(self.export_sessions_btn)

        self.export_daily_btn = QPushButton("导出日统计 CSV")
        self.export_daily_btn.clicked.connect(self._on_export_daily_csv)
        f_row.addWidget(self.export_daily_btn)

        filter_card.body_layout().addLayout(f_row)
        root.addWidget(filter_card)

        # Hourly yield & totals KPIs
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(12)
        self.gold_hour_card = MetricStatCard("平均每小时金币", "暂无数据", "基于真实 SQLite 聚合")
        self.exp_hour_card = MetricStatCard("平均每小时经验", "暂无数据", "基于真实 SQLite 聚合")
        self.battles_card = MetricStatCard("总对局 / 胜率", "暂无数据", "筛选范围内累计对局")
        self.duration_card = MetricStatCard("累计时长", "暂无数据", "筛选范围内累计耗时")
        kpi_grid.addWidget(self.gold_hour_card, 0, 0)
        kpi_grid.addWidget(self.exp_hour_card, 0, 1)
        kpi_grid.addWidget(self.battles_card, 0, 2)
        kpi_grid.addWidget(self.duration_card, 0, 3)
        for col in range(4):
            kpi_grid.setColumnStretch(col, 1)
        root.addLayout(kpi_grid)

        # Trend Line Chart
        chart_card = Card("金币与经验收益趋势", "若所选条件暂无历史记录将显示「暂无数据」")
        self.chart = SimpleLineChart(
            title="周期收益走势",
            empty_text="暂无数据",
            theme_mode=self.controller.app_config.theme,
        )
        self.chart.setMinimumHeight(210)
        chart_card.body_layout().addWidget(self.chart)
        root.addWidget(chart_card)

        # Mode Breakdown Table
        breakdown_card = Card("模式收益拆解", "按任务模式与素材源聚合统计")
        self.breakdown_table = QTableWidget(0, 8)
        self.breakdown_table.setHorizontalHeaderLabels(
            ["模式", "素材源", "场次", "胜/负 (胜率)", "金币增量", "经验增量", "时均金币", "时长(秒)"]
        )
        self.breakdown_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.breakdown_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.breakdown_table.verticalHeader().setVisible(False)
        self.breakdown_table.setMinimumHeight(150)
        self.breakdown_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        breakdown_card.body_layout().addWidget(self.breakdown_table)

        self.breakdown_empty = EmptyStateWidget("暂无数据", "尚无按模式聚合的对局统计数据。")
        breakdown_card.body_layout().addWidget(self.breakdown_empty)
        root.addWidget(breakdown_card)

        # Recent Battles Table
        battles_card = Card("近期对局明细", "来自 SQLite battle_records")
        self.battles_table = QTableWidget(0, 7)
        self.battles_table.setHorizontalHeaderLabels(
            ["结束时间", "素材源", "结果", "金币变化", "经验变化", "耗时(秒)", "置信度"]
        )
        self.battles_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.battles_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.battles_table.verticalHeader().setVisible(False)
        self.battles_table.setMinimumHeight(180)
        self.battles_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        battles_card.body_layout().addWidget(self.battles_table)

        self.battles_empty = EmptyStateWidget("暂无数据", "尚无已完成对局记录。")
        battles_card.body_layout().addWidget(self.battles_empty)
        root.addWidget(battles_card, 1)

    def _connect_signals(self) -> None:
        self.controller.pages_refresh_requested.connect(self.refresh)
        self.controller.run_finished.connect(lambda _d: self.refresh())

    def apply_theme(self, theme_mode: str) -> None:
        self.chart.set_theme(theme_mode)

    def _current_filters(self) -> tuple[str, str | None, str | None]:
        gran = str(self.granularity_combo.currentData() or "daily")
        src_raw = str(self.source_combo.currentData() or "")
        mode_raw = str(self.mode_combo.currentData() or "")
        return gran, (src_raw or None), (mode_raw or None)

    def refresh(self) -> None:
        granularity, source_mode, mode = self._current_filters()

        summary = self.controller.get_dashboard_summary(source_mode=source_mode)
        gold_h, exp_h = self.controller.get_hourly_yield(source_mode=source_mode)

        if summary.total_duration_s <= 0 and summary.battles_total == 0:
            self.gold_hour_card.set_value("暂无数据", "尚未积累有效运行耗时")
            self.exp_hour_card.set_value("暂无数据", "尚未积累有效运行耗时")
            self.battles_card.set_value("暂无数据", "暂无对局记录")
            self.duration_card.set_value("暂无数据", "暂无耗时记录")
        else:
            self.gold_hour_card.set_value(f"{gold_h:+.1f}/h", f"累计 {summary.gold_delta:+d}")
            self.exp_hour_card.set_value(f"{exp_h:+.1f}/h", f"累计 {summary.exp_delta:+d}")
            self.battles_card.set_value(
                f"{summary.battles_total} 场",
                f"胜率 {summary.win_rate * 100:.1f}% (胜 {summary.battles_win} / 负 {summary.battles_loss})",
            )
            self.duration_card.set_value(
                f"{summary.total_duration_s / 60.0:.1f} 分钟",
                f"总会话 {summary.sessions_total} 次",
            )

        # Period chart
        period_rows = self.controller.get_period_stats(
            granularity=granularity,
            mode=mode,
            source_mode=source_mode,
            limit=60,
        )
        if not period_rows:
            self.chart.clear()
        else:
            grouped: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
            for row in period_rows:
                grouped[row.period][0] += float(row.gold_delta)
                grouped[row.period][1] += float(row.exp_delta)
            sorted_periods = sorted(grouped.keys())
            gold_series = [grouped[p][0] for p in sorted_periods]
            exp_series = [grouped[p][1] for p in sorted_periods]
            self.chart.set_data(
                sorted_periods,
                [
                    ChartSeries("金币增量", gold_series),
                    ChartSeries("经验增量", exp_series),
                ],
            )

        # Mode breakdown table
        breakdown = self.controller.get_mode_breakdown(source_mode=source_mode)
        if mode is not None:
            breakdown = [r for r in breakdown if r.mode == mode]
        has_bd = len(breakdown) > 0
        self.breakdown_table.setVisible(has_bd)
        self.breakdown_empty.setVisible(not has_bd)
        if has_bd:
            self.breakdown_table.setRowCount(len(breakdown))
            for idx, r in enumerate(breakdown):
                vals = [
                    _MODE_NAMES.get(r.mode, r.mode),
                    "[MOCK]" if r.source_mode == "mock" else "[REAL]",
                    str(r.battles_total),
                    f"{r.battles_win}/{r.battles_loss} ({r.win_rate * 100:.1f}%)",
                    f"{r.gold_delta:+d}",
                    f"{r.exp_delta:+d}",
                    f"{r.gold_per_hour:.1f}",
                    f"{r.total_duration_s:.1f}",
                ]
                for col, v in enumerate(vals):
                    item = QTableWidgetItem(v)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.breakdown_table.setItem(idx, col, item)
        else:
            self.breakdown_table.setRowCount(0)

        # Recent battles table
        battles = self.controller.list_battles(source_mode=source_mode, limit=100)
        has_bt = len(battles) > 0
        self.battles_table.setVisible(has_bt)
        self.battles_empty.setVisible(not has_bt)
        if has_bt:
            self.battles_table.setRowCount(len(battles))
            for idx, b in enumerate(battles):
                vals = [
                    b.ended_at,
                    "[MOCK]" if b.source_mode == "mock" else "[REAL]",
                    b.result.upper(),
                    f"{b.gold_delta:+d}",
                    f"{b.exp_delta:+d}",
                    f"{b.duration_seconds:.1f}",
                    f"{b.confidence:.2f}",
                ]
                for col, v in enumerate(vals):
                    item = QTableWidgetItem(v)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.battles_table.setItem(idx, col, item)
        else:
            self.battles_table.setRowCount(0)

    def _on_export_sessions_csv(self) -> None:
        _, source_mode, mode = self._current_filters()
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "导出运行会话 CSV",
            "tankpilot_sessions.csv",
            "CSV 文件 (*.csv)",
        )
        if path_str:
            self.controller.export_sessions_csv(
                Path(path_str),
                mode=mode,
                source_mode=source_mode,
            )

    def _on_export_daily_csv(self) -> None:
        _, source_mode, mode = self._current_filters()
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "导出日统计 CSV",
            "tankpilot_daily_stats.csv",
            "CSV 文件 (*.csv)",
        )
        if path_str:
            self.controller.export_daily_stats_csv(
                Path(path_str),
                mode=mode,
                source_mode=source_mode,
            )


__all__ = ["StatsPage"]

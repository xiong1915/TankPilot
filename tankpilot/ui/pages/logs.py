"""Live Logs page: streaming redacted logs, level/keyword filters, and diagnostic ZIP export."""

from __future__ import annotations

from collections import deque
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tankpilot.core.logging_setup import LogRecordSnapshot
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets import Card

_LEVEL_RANK: dict[str, int] = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}


class LogsPage(QWidget):
    """实时日志页：展示已脱敏的实时运行日志、支持级别/关键词过滤与脱敏诊断包导出。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("LogsPage")
        self._entries: deque[LogRecordSnapshot] = deque(maxlen=2000)

        self._build_ui()
        self._connect_signals()
        self.load_initial_logs()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 6)
        root.setSpacing(12)

        controls_card = Card(
            "日志筛选与一键排查导出",
            "所有日志均已自动隐藏激活码与私钥；遇到异常时可导出「脱敏诊断包」到本地，方便反馈排查（绝不自动上传）",
        )
        row = QHBoxLayout()
        row.setSpacing(8)

        row.addWidget(QLabel("级别:"))
        self.level_combo = QComboBox()
        self.level_combo.addItem("全部 (ALL)", "ALL")
        self.level_combo.addItem("INFO 及以上", "INFO")
        self.level_combo.addItem("WARNING 及以上", "WARNING")
        self.level_combo.addItem("ERROR 及以上", "ERROR")
        self.level_combo.currentIndexChanged.connect(self._render_filtered_logs)
        row.addWidget(self.level_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("按关键词过滤日志（如报错信息或模块名）...")
        self.search_edit.textChanged.connect(self._render_filtered_logs)
        row.addWidget(self.search_edit, 1)

        self.clear_btn = QPushButton("清空显示")
        self.clear_btn.setToolTip("仅清空当前屏幕视图，不会删除本地日志文件")
        self.clear_btn.clicked.connect(self._on_clear_display)
        row.addWidget(self.clear_btn)

        self.open_dir_btn = QPushButton("打开日志目录")
        self.open_dir_btn.setToolTip("在文件管理器中打开本地日志存放文件夹")
        self.open_dir_btn.clicked.connect(self._on_open_log_dir)
        row.addWidget(self.open_dir_btn)

        self.export_zip_btn = QPushButton("导出脱敏诊断包 (ZIP)")
        self.export_zip_btn.setObjectName("PrimaryButton")
        self.export_zip_btn.setToolTip(
            "将近期已脱敏日志、错误记录与本地异常截图打包为一个本地 ZIP 文件，便于排查问题（不含明文激活码/密钥）"
        )
        self.export_zip_btn.clicked.connect(self._on_export_diagnostics_zip)
        row.addWidget(self.export_zip_btn)
        controls_card.body_layout().addLayout(row)

        self.diag_hint_label = QLabel(
            "「导出脱敏诊断包」会把近期运行日志、异常摘要和诊断截图打包为本地 ZIP 压缩包，"
            "已自动隐藏激活码等敏感信息，仅保存在您指定的位置。"
        )
        self.diag_hint_label.setObjectName("SubtleLabel")
        self.diag_hint_label.setWordWrap(True)
        controls_card.body_layout().addWidget(self.diag_hint_label)

        self.log_path_label = QLabel("")
        self.log_path_label.setObjectName("MonoLabel")
        self.log_path_label.setWordWrap(True)
        controls_card.body_layout().addWidget(self.log_path_label)
        root.addWidget(controls_card)

        viewer_card = Card("实时日志流", "实时接收引擎状态、画面识别与授权校验事件")
        self.log_viewer = QPlainTextEdit()
        self.log_viewer.setObjectName("LiveLogViewer")
        self.log_viewer.setReadOnly(True)
        self.log_viewer.setMaximumBlockCount(2000)
        self.log_viewer.setFont(QFont("Cascadia Mono", 9))
        self.log_viewer.setPlaceholderText("暂无日志记录")
        viewer_card.body_layout().addWidget(self.log_viewer, 1)
        root.addWidget(viewer_card, 1)

    def _connect_signals(self) -> None:
        self.controller.log_received.connect(self._on_log_received)
        self.controller.pages_refresh_requested.connect(self._refresh_log_path)

    def apply_theme(self, theme_mode: str) -> None:
        _ = theme_mode

    def _refresh_log_path(self) -> None:
        log_file = self.controller.get_log_file_path()
        if log_file is not None:
            self.log_path_label.setText(f"当前日志文件: {log_file}")
        else:
            self.log_path_label.setText(f"日志目录: {self.controller.paths.logs_dir}（当前未激活文件日志句柄）")

    def load_initial_logs(self) -> None:
        self._refresh_log_path()
        self._entries.clear()
        for entry in self.controller.get_log_entries(limit=500):
            self._entries.append(entry)
        self._render_filtered_logs()

    def _matches_filter(self, entry: LogRecordSnapshot) -> bool:
        min_level = str(self.level_combo.currentData() or "ALL")
        if min_level != "ALL":
            min_rank = _LEVEL_RANK.get(min_level, 0)
            entry_rank = _LEVEL_RANK.get(entry.level.upper(), 0)
            if entry_rank < min_rank:
                return False
        kw = self.search_edit.text().strip().lower()
        if kw and kw not in entry.formatted.lower() and kw not in entry.logger.lower():
            return False
        return True

    def _render_filtered_logs(self) -> None:
        lines = [e.formatted for e in self._entries if self._matches_filter(e)]
        self.log_viewer.setPlainText("\n".join(lines))
        sb = self.log_viewer.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_log_received(self, snapshot: object) -> None:
        if not isinstance(snapshot, LogRecordSnapshot):
            return
        self._entries.append(snapshot)
        if self._matches_filter(snapshot):
            self.log_viewer.appendPlainText(snapshot.formatted)

    def _on_clear_display(self) -> None:
        self._entries.clear()
        self.log_viewer.clear()

    def _on_open_log_dir(self) -> None:
        log_file = self.controller.get_log_file_path()
        target_dir = log_file.parent if log_file is not None else self.controller.paths.logs_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target_dir)))

    def _on_export_diagnostics_zip(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "导出脱敏诊断包",
            "tankpilot_diagnostics.zip",
            "ZIP 归档 (*.zip)",
        )
        if path_str:
            self.controller.export_diagnostics_zip(Path(path_str))


__all__ = ["LogsPage"]

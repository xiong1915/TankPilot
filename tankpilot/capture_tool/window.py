"""PySide6 standalone TankPilot Capture window (Linear/Raycast minimal aesthetic)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCloseEvent, QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from tankpilot.capture.base import CaptureAccessDeniedError, CaptureError, CaptureStats, FramePacket
from tankpilot.capture.manager import BackendMode, CaptureManager
from tankpilot.capture.window_finder import (
    UIPI_ELEVATION_MESSAGE,
    WindowInfo,
    find_game_window,
    list_windows,
)
from tankpilot.capture_tool.service import CAPTURE_CATEGORIES, CaptureService, SaveResult

_DARK_QSS = """
QMainWindow, QWidget#RootWidget {
    background-color: #0b0d12;
    color: #e6eaf2;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #13161f;
    border: 1px solid #232838;
    border-radius: 10px;
}
QLabel#TitleLabel {
    font-size: 16px;
    font-weight: 600;
    color: #f8fafc;
}
QLabel#MutedLabel {
    color: #94a3b8;
    font-size: 12px;
}
QLabel#BadgeLocal {
    background-color: #132a23;
    color: #34d399;
    border: 1px solid #1e463a;
    border-radius: 6px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#PreviewLabel {
    background-color: #080a0f;
    border: 1px solid #232838;
    border-radius: 8px;
    color: #64748b;
}
QPushButton {
    background-color: #1b2030;
    color: #e2e8f0;
    border: 1px solid #2b3248;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #23293d;
    border-color: #3b4666;
}
QPushButton:disabled {
    color: #64748b;
    background-color: #141822;
}
QPushButton#PrimaryButton {
    background-color: #5e6ad2;
    color: #ffffff;
    border: 1px solid #6f7be0;
}
QPushButton#PrimaryButton:hover {
    background-color: #6b77de;
}
QPushButton#ActiveDangerButton {
    background-color: #b91c1c;
    color: #ffffff;
    border: 1px solid #dc2626;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #0f121a;
    color: #e2e8f0;
    border: 1px solid #262c3f;
    border-radius: 6px;
    padding: 5px 8px;
}
QCheckBox {
    spacing: 6px;
}
"""

_LIGHT_QSS = """
QMainWindow, QWidget#RootWidget {
    background-color: #f4f6fa;
    color: #0f172a;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
}
QLabel#TitleLabel {
    font-size: 16px;
    font-weight: 600;
    color: #0f172a;
}
QLabel#MutedLabel {
    color: #64748b;
    font-size: 12px;
}
QLabel#BadgeLocal {
    background-color: #ecfdf5;
    color: #059669;
    border: 1px solid #a7f3d0;
    border-radius: 6px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#PreviewLabel {
    background-color: #e9eef5;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    color: #64748b;
}
QPushButton {
    background-color: #f8fafc;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #f1f5f9;
}
QPushButton:disabled {
    color: #94a3b8;
    background-color: #f8fafc;
}
QPushButton#PrimaryButton {
    background-color: #4f46e5;
    color: #ffffff;
    border: 1px solid #4338ca;
}
QPushButton#PrimaryButton:hover {
    background-color: #4338ca;
}
QPushButton#ActiveDangerButton {
    background-color: #dc2626;
    color: #ffffff;
    border: 1px solid #b91c1c;
}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5px 8px;
}
QCheckBox {
    spacing: 6px;
}
"""


def _scene_hint(image) -> str:
    """Only a preview hint. Never supplies coordinates or decisions to the controller."""
    import cv2
    from tankpilot.vision.ocr_winrt import WinrtOcrEngine, compact_text

    from tankpilot.vision.regular import (
        match_phase,
        regular_entry,
        regular_lobby,
        settlement_return,
        solo_entry,
        transition_phase,
    )

    phase = match_phase(image)
    if phase == "MATCHMAKING":
        return "匹配中 · 等待入场"
    if phase == "IN_BATTLE":
        return "战斗界面 · 请手动操作 WASD 移动、左键开火"
    if settlement_return(image):
        return "奖励结算 · 已定位右侧「返回」"
    trans = transition_phase(image)
    if trans == "BATTLE_LOADING":
        return "战前加载 · 队伍载入中"
    if trans == "BATTLE_LOADOUT":
        return "作战装置选择 · 等待自动关闭"
    if trans == "LOBBY_LOADING":
        return "返回大厅 · 场景加载中"
    if regular_entry(image):
        return "模式选择 · 已定位左侧常规模式「进入游戏」"
    h, w = image.shape[:2]
    engine = WinrtOcrEngine()

    def read(x, y, right, bottom, width):
        crop = image[int(h*y):int(h*bottom), int(w*x):int(w*right)]
        scaled = cv2.resize(crop, None, fx=width/w, fy=width/w)
        return compact_text(engine.recognize(scaled).text)

    bar = read(0, .89, .43, .94, 3600)
    if sum(word in bar for word in ("研发", "仓库", "任务", "战备", "载具", "商店")) < 3:
        return "未识别场景"
    if solo_entry(image):
        return "组队方式 · 已定位右侧「单人模式」"
    if regular_lobby(image):
        return "大厅 · 右下角已确认常规战斗「进入」"
    return "大厅底栏已识别"


class _PreviewBridge(QObject):
    hint_ready = Signal(str)
    frame_ready = Signal(object, object)  # FramePacket, CaptureStats
    error_occurred = Signal(str)


class CaptureWindow(QMainWindow):
    """Standalone local screenshot & dataset capture application."""

    def __init__(
        self,
        *,
        service: Optional[CaptureService] = None,
        manager: Optional[CaptureManager] = None,
        theme: str = "dark",
        auto_refresh_windows: bool = True,
    ) -> None:
        super().__init__()
        self.setWindowTitle("TankPilot Capture — 本地素材采集工具")
        self.resize(1140, 740)

        self._service = service or CaptureService()
        self._manager = manager or CaptureManager(backend_mode="auto", fps_idle=5.0, fps_active=15.0)
        self._theme = "light" if theme == "light" else "dark"

        self._windows: list[WindowInfo] = []
        self._selected_window: WindowInfo | None = None
        self._latest_packet: FramePacket | None = None

        self._bridge = _PreviewBridge()
        self._bridge.frame_ready.connect(self._on_frame_ready)
        self._bridge.error_occurred.connect(self._on_capture_error)

        self._worker_stop = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._worker_lock = threading.Lock()
        self._capture_running = False

        self._timed_capture_timer = QTimer(self)
        self._timed_capture_timer.timeout.connect(self._on_timed_capture_tick)

        self._build_ui()
        self._bridge.hint_ready.connect(self.scene_label.setText)
        self.apply_theme(self._theme)

        if auto_refresh_windows:
            self.refresh_windows()

    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("RootWidget")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        # Header bar
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel("TankPilot Capture")
        title_lbl.setObjectName("TitleLabel")
        subtitle_lbl = QLabel("原始客户区分辨率无损采集 · 去重过滤 · 分类标签管理")
        subtitle_lbl.setObjectName("MutedLabel")
        title_col.addWidget(title_lbl)
        title_col.addWidget(subtitle_lbl)
        header.addLayout(title_col)
        header.addStretch(1)

        local_badge = QLabel("仅本地存储 · 严禁上传")
        local_badge.setObjectName("BadgeLocal")
        header.addWidget(local_badge)

        self.theme_btn = QPushButton("切换浅色" if self._theme == "dark" else "切换深色")
        self.theme_btn.clicked.connect(self.toggle_theme)
        header.addWidget(self.theme_btn)
        outer.addLayout(header)

        # Main split area
        body = QHBoxLayout()
        body.setSpacing(12)
        outer.addLayout(body, 1)

        # Left column: window selection + preview + capture controls
        left_card = QFrame()
        left_card.setObjectName("Card")
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(14, 14, 14, 14)
        left_layout.setSpacing(10)

        win_row = QHBoxLayout()
        win_row.setSpacing(8)
        self.window_combo = QComboBox()
        self.window_combo.currentIndexChanged.connect(self._on_window_selected)
        win_row.addWidget(self.window_combo, 1)

        self.auto_find_btn = QPushButton("自动发现游戏")
        self.auto_find_btn.clicked.connect(self.auto_discover_window)
        win_row.addWidget(self.auto_find_btn)

        self.refresh_btn = QPushButton("刷新列表")
        self.refresh_btn.clicked.connect(self.refresh_windows)
        win_row.addWidget(self.refresh_btn)

        self.backend_combo = QComboBox()
        self.backend_combo.addItems(["auto", "wgc", "bitblt"])
        self.backend_combo.currentTextChanged.connect(self._on_backend_changed)
        win_row.addWidget(self.backend_combo)
        left_layout.addLayout(win_row)

        self.status_label = QLabel("状态：请选择目标游戏窗口")
        self.status_label.setObjectName("MutedLabel")
        left_layout.addWidget(self.status_label)
        self.scene_label = QLabel("开始预览后自动识别游戏场景")
        left_layout.addWidget(self.scene_label)

        self.preview_label = QLabel("暂无画面预览\n请选择窗口后点击“开始预览”或“立即截图”")
        self.preview_label.setObjectName("PreviewLabel")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumSize(640, 380)
        left_layout.addWidget(self.preview_label, 1)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self.preview_btn = QPushButton("开始预览")
        self.preview_btn.clicked.connect(self.toggle_preview)
        ctrl_row.addWidget(self.preview_btn)

        self.capture_now_btn = QPushButton("立即截图")
        self.capture_now_btn.setObjectName("PrimaryButton")
        self.capture_now_btn.clicked.connect(self.capture_once)
        ctrl_row.addWidget(self.capture_now_btn)

        ctrl_row.addWidget(QLabel("定时间隔(秒):"))
        self.interval_spin = QDoubleSpinBox()
        self.interval_spin.setRange(0.5, 60.0)
        self.interval_spin.setSingleStep(0.5)
        self.interval_spin.setValue(2.0)
        ctrl_row.addWidget(self.interval_spin)

        self.timed_btn = QPushButton("开始定时采集")
        self.timed_btn.clicked.connect(self.toggle_timed_capture)
        ctrl_row.addWidget(self.timed_btn)

        left_layout.addLayout(ctrl_row)
        body.addWidget(left_card, 3)

        # Right column: metadata, output directory, stats
        right_col = QVBoxLayout()
        right_col.setSpacing(12)
        body.addLayout(right_col, 2)

        # Metadata card
        meta_card = QFrame()
        meta_card.setObjectName("Card")
        meta_form = QFormLayout(meta_card)
        meta_form.setContentsMargins(14, 14, 14, 14)
        meta_form.setSpacing(10)

        self.category_combo = QComboBox()
        self.category_combo.addItems(list(CAPTURE_CATEGORIES))
        meta_form.addRow("画面分类:", self.category_combo)

        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("例如: 1080p, 125dpi, 静态锚点")
        meta_form.addRow("标签(逗号分隔):", self.tags_edit)

        self.source_mode_combo = QComboBox()
        self.source_mode_combo.addItems(["mock", "real"])
        meta_form.addRow("素材来源:", self.source_mode_combo)

        self.dedup_checkbox = QCheckBox("启用 dHash 重复帧自动跳过")
        self.dedup_checkbox.setChecked(True)
        meta_form.addRow("去重开关:", self.dedup_checkbox)

        self.dedup_threshold_spin = QSpinBox()
        self.dedup_threshold_spin.setRange(0, 16)
        self.dedup_threshold_spin.setValue(4)
        meta_form.addRow("dHash 阈值:", self.dedup_threshold_spin)

        right_col.addWidget(meta_card)

        # Storage & Diagnostics card
        dir_card = QFrame()
        dir_card.setObjectName("Card")
        dir_layout = QVBoxLayout(dir_card)
        dir_layout.setContentsMargins(14, 14, 14, 14)
        dir_layout.setSpacing(8)

        dir_title = QLabel("本地保存目录与诊断")
        dir_title.setStyleSheet("font-weight: 600;")
        dir_layout.addWidget(dir_title)

        self.output_dir_edit = QLineEdit(str(self._service.output_dir))
        self.output_dir_edit.setReadOnly(True)
        dir_layout.addWidget(self.output_dir_edit)

        dir_btns = QHBoxLayout()
        self.choose_dir_btn = QPushButton("更改目录")
        self.choose_dir_btn.clicked.connect(self.choose_output_dir)
        dir_btns.addWidget(self.choose_dir_btn)

        self.open_dir_btn = QPushButton("打开目录")
        self.open_dir_btn.clicked.connect(self.open_output_dir)
        dir_btns.addWidget(self.open_dir_btn)

        self.export_diag_btn = QPushButton("导出诊断包")
        self.export_diag_btn.clicked.connect(self.export_diagnostics_bundle)
        dir_btns.addWidget(self.export_diag_btn)
        dir_layout.addLayout(dir_btns)

        right_col.addWidget(dir_card)

        # Telemetry card
        stats_card = QFrame()
        stats_card.setObjectName("Card")
        stats_form = QFormLayout(stats_card)
        stats_form.setContentsMargins(14, 14, 14, 14)
        stats_form.setSpacing(8)

        self.stat_backend_val = QLabel("none")
        self.stat_res_val = QLabel("-")
        self.stat_fps_val = QLabel("0.0")
        self.stat_latency_val = QLabel("0.0 ms")
        self.stat_saved_val = QLabel("0")
        self.stat_dedup_val = QLabel("0")
        self.stat_pure_val = QLabel("0")

        stats_form.addRow("当前后端:", self.stat_backend_val)
        stats_form.addRow("窗口分辨率 / DPI:", self.stat_res_val)
        stats_form.addRow("实时 FPS:", self.stat_fps_val)
        stats_form.addRow("平均捕获延迟:", self.stat_latency_val)
        stats_form.addRow("已保存截图:", self.stat_saved_val)
        stats_form.addRow("去重跳过:", self.stat_dedup_val)
        stats_form.addRow("黑屏/纯色跳过:", self.stat_pure_val)

        right_col.addWidget(stats_card)
        right_col.addStretch(1)

    def apply_theme(self, theme: str) -> None:
        self._theme = "light" if theme == "light" else "dark"
        self.setStyleSheet(_LIGHT_QSS if self._theme == "light" else _DARK_QSS)
        self.theme_btn.setText("切换浅色" if self._theme == "dark" else "切换深色")

    def toggle_theme(self) -> None:
        self.apply_theme("light" if self._theme == "dark" else "dark")

    def refresh_windows(self) -> list[WindowInfo]:
        prev_hwnd = self._selected_window.hwnd if self._selected_window else 0
        self._windows = list_windows(visible_only=True, include_untitled=False)
        self.window_combo.blockSignals(True)
        self.window_combo.clear()
        selected_idx = -1
        for idx, win in enumerate(self._windows):
            uipi_tag = " [UIPI受限]" if not win.uipi_accessible else ""
            label = f"{win.title} ({win.client_width}x{win.client_height} @ {win.dpi}dpi){uipi_tag}"
            self.window_combo.addItem(label, win.hwnd)
            if win.hwnd == prev_hwnd:
                selected_idx = idx
        if selected_idx >= 0:
            self.window_combo.setCurrentIndex(selected_idx)
        else:
            self.window_combo.setCurrentIndex(-1)
        self.window_combo.blockSignals(False)
        self._on_window_selected(self.window_combo.currentIndex())
        return self._windows

    def auto_discover_window(self) -> WindowInfo | None:
        self.refresh_windows()
        match = next((w for w in self._windows if w.title == "巅峰坦克" and not w.minimized), None) or find_game_window()
        if match is None:
            self.status_label.setText("状态：未自动发现匹配的游戏窗口，请手动选择或启动 Mock 游戏")
            return None
        for idx, win in enumerate(self._windows):
            if win.hwnd == match.hwnd:
                self.window_combo.setCurrentIndex(idx)
                break
        self.status_label.setText(f"状态：已自动选中「{match.title}」")
        return match

    def _on_window_selected(self, index: int) -> None:
        if index < 0 or index >= len(self._windows):
            self._selected_window = None
            self.stat_res_val.setText("-")
            return
        win = self._windows[index]
        self._selected_window = None
        if win.title == "巅峰坦克" or win.process_name.lower() in ("dftk_game", "dftk_game.exe"):
            self.source_mode_combo.setCurrentText("real")
        elif win.title.startswith("TankPilot Mock Game"):
            self.source_mode_combo.setCurrentText("mock")
        self.stat_res_val.setText(f"{win.client_width}x{win.client_height} / {win.dpi}dpi ({win.scaling:.2f}x)")
        if not win.uipi_accessible:
            self.status_label.setText(f"警告：{UIPI_ELEVATION_MESSAGE}")
            return
        try:
            backend = self._manager.attach(win.hwnd)
            self._selected_window = win
            self.stat_backend_val.setText(backend)
            self.status_label.setText(f"状态：已连接「{win.title}」(后端: {backend})")
        except CaptureAccessDeniedError as exc:
            self.status_label.setText(f"权限受限：{exc}")
        except CaptureError as exc:
            self.status_label.setText(f"状态：{exc}")

    def _on_backend_changed(self, mode: str) -> None:
        try:
            self._manager.set_backend_mode(mode)  # type: ignore[arg-type]
            self.stat_backend_val.setText(self._manager.stats.active_backend)
        except Exception as exc:
            self.status_label.setText(f"切换后端失败：{exc}")

    def toggle_preview(self) -> None:
        if self._capture_running:
            self.stop_preview()
        else:
            self.start_preview()

    def start_preview(self) -> None:
        if self._selected_window is None:
            self.status_label.setText("状态：请先选择目标窗口")
            return
        if not self._selected_window.uipi_accessible:
            self.status_label.setText(f"权限受限：{UIPI_ELEVATION_MESSAGE}")
            return
        with self._worker_lock:
            if self._capture_running:
                return
            self._capture_running = True
            self._worker_stop.clear()
            self._worker_thread = threading.Thread(
                target=self._preview_loop,
                name="tankpilot-capture-preview",
                daemon=True,
            )
            self._worker_thread.start()
        self.preview_btn.setText("停止预览")

    def stop_preview(self) -> None:
        with self._worker_lock:
            self._capture_running = False
            self._worker_stop.set()
            thread = self._worker_thread
            self._worker_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        self.preview_btn.setText("开始预览")

    def _preview_loop(self) -> None:
        next_hint = 0.0
        while not self._worker_stop.is_set():
            try:
                packet = self._manager.capture_frame(respect_fps=False)
                if packet is not None:
                    self._bridge.frame_ready.emit(packet, self._manager.stats)
                    if time.monotonic() >= next_hint:
                        try:
                            hint = _scene_hint(packet.image)
                        except Exception:
                            hint = "场景识别不可用，仍可手动采集"
                        self._bridge.hint_ready.emit(hint)
                        next_hint = time.monotonic() + 2
            except CaptureAccessDeniedError as exc:
                self._bridge.error_occurred.emit(str(exc))
                break
            except Exception as exc:
                self._bridge.error_occurred.emit(str(exc))
            self._worker_stop.wait(0.15)

    def _sync_live_window_state(self, packet: FramePacket) -> None:
        self.stat_res_val.setText(
            f"{packet.width}x{packet.height} / {packet.dpi}dpi ({packet.scaling:.2f}x)"
        )
        live_info = self._manager.target_window_info
        if live_info is not None and (
            self._selected_window is None or live_info.hwnd != self._selected_window.hwnd
        ):
            self._selected_window = live_info
            self.status_label.setText(
                f"状态：已自动重绑「{live_info.title}」({packet.width}x{packet.height}, 后端: {packet.backend})"
            )

    def _on_frame_ready(self, packet: FramePacket, cstats: CaptureStats) -> None:
        self._latest_packet = packet
        self._service.update_capture_telemetry(cstats)
        self._sync_live_window_state(packet)
        self._render_preview(packet)
        self._refresh_stats_labels()

    def _on_capture_error(self, message: str) -> None:
        self.status_label.setText(f"捕获提示：{message}")
        self._refresh_stats_labels()

    def _render_preview(self, packet: FramePacket) -> None:
        img = packet.image
        if img is None or img.size == 0:
            return
        h, w = img.shape[:2]
        bytes_per_line = int(img.strides[0])
        qimg = QImage(img.data, w, h, bytes_per_line, QImage.Format.Format_BGR888).copy()
        pix = QPixmap.fromImage(qimg)
        target_size = self.preview_label.size()
        if target_size.width() > 20 and target_size.height() > 20:
            pix = pix.scaled(
                target_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self.preview_label.setPixmap(pix)

    def _refresh_stats_labels(self) -> None:
        st = self._service.stats
        cst = self._manager.stats
        self.stat_backend_val.setText(cst.active_backend)
        self.stat_fps_val.setText(f"{cst.fps:.1f}")
        self.stat_latency_val.setText(f"{cst.avg_latency_ms:.1f} ms")
        self.stat_saved_val.setText(str(st.saved_count))
        self.stat_dedup_val.setText(str(st.skipped_duplicates))
        self.stat_pure_val.setText(str(st.pure_color_count))

    def _current_tags(self) -> list[str]:
        raw = self.tags_edit.text().replace("，", ",")
        return [t.strip() for t in raw.split(",") if t.strip()]

    def capture_once(self) -> SaveResult | None:
        if self._selected_window is None:
            self.status_label.setText("状态：请先选择目标窗口")
            return None
        try:
            packet = self._manager.capture_frame(respect_fps=False)
        except CaptureAccessDeniedError as exc:
            self.status_label.setText(f"权限受限：{exc}")
            return None
        except CaptureError as exc:
            self.status_label.setText(f"截图失败：{exc}")
            return None

        if packet is None:
            self.status_label.setText("状态：未获取到有效帧")
            return None

        self._latest_packet = packet
        self._service.update_capture_telemetry(self._manager.stats)
        self._sync_live_window_state(packet)
        self._render_preview(packet)

        res = self._service.save_frame(
            packet,
            category=self.category_combo.currentText(),
            tags=self._current_tags(),
            window_title=self._selected_window.title,
            source_mode=self.source_mode_combo.currentText(),
            dedup_enabled=self.dedup_checkbox.isChecked(),
            dedup_threshold=self.dedup_threshold_spin.value(),
        )
        self._refresh_stats_labels()
        if res.saved and res.image_path is not None:
            self.status_label.setText(f"已保存：{res.image_path.name}")
        else:
            self.status_label.setText(f"已跳过保存（原因: {res.skipped_reason}）")
        return res

    def toggle_timed_capture(self) -> None:
        if self._timed_capture_timer.isActive():
            self.stop_timed_capture()
        else:
            self.start_timed_capture()

    def start_timed_capture(self) -> None:
        if self._selected_window is None:
            self.status_label.setText("状态：请先选择目标窗口")
            return
        interval_ms = max(200, int(self.interval_spin.value() * 1000))
        self._timed_capture_timer.start(interval_ms)
        self.timed_btn.setText("停止定时采集")
        self.timed_btn.setObjectName("ActiveDangerButton")
        self.apply_theme(self._theme)
        self.status_label.setText(f"定时采集中（每 {self.interval_spin.value():.1f} 秒）")

    def stop_timed_capture(self) -> None:
        self._timed_capture_timer.stop()
        self.timed_btn.setText("开始定时采集")
        self.timed_btn.setObjectName("")
        self.apply_theme(self._theme)
        self.status_label.setText("状态：已停止定时采集")

    def _on_timed_capture_tick(self) -> None:
        self.capture_once()

    def choose_output_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "选择本地截图保存目录",
            str(self._service.output_dir),
        )
        if selected:
            path = self._service.set_output_dir(Path(selected))
            self.output_dir_edit.setText(str(path))
            self.status_label.setText(f"保存目录已切换：{path}")

    def open_output_dir(self) -> None:
        target = self._service.output_dir
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def export_diagnostics_bundle(self) -> Path | None:
        try:
            bundle_path = self._service.export_diagnostics(capture_stats=self._manager.stats)
            self.status_label.setText(f"诊断包已导出（仅本地）：{bundle_path}")
            return bundle_path
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", f"导出诊断包失败：{exc}")
            return None

    def closeEvent(self, event: QCloseEvent) -> None:
        self.stop_timed_capture()
        self.stop_preview()
        try:
            self._manager.close()
        except Exception:
            pass
        super().closeEvent(event)


__all__ = ["CaptureWindow"]

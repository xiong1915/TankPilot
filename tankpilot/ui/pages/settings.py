"""Settings page: common preferences on top + collapsible technical parameters + dirty guard."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from tankpilot.core.config import (
    AppConfig,
    VALID_CAPTURE_BACKENDS,
    VALID_THEMES,
    VALID_UPDATE_CHANNELS,
)
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets import Card, CollapsibleSection, ConfirmDialog, StatusBadge


class SettingsPage(QWidget):
    """软件设置页：常用外观与提示设置前置，网络/捕获/FPS/日志等技术参数折叠收纳。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("SettingsPage")
        self._dirty: bool = False
        self._loading: bool = False

        self._build_ui()
        self._connect_signals()
        self.load_from_controller()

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
        root.setSpacing(14)
        scroll.setWidget(container)

        # 1. Common Settings (Always visible)
        common_card = Card("常用设置", "外观主题、目标窗口匹配、低资源运行与任务结束提醒")
        common_form = QFormLayout()
        common_form.setSpacing(10)

        self.theme_combo = QComboBox()
        for t in VALID_THEMES:
            self.theme_combo.addItem("深色模式 (Dark)" if t == "dark" else "浅色模式 (Light)", t)
        self.theme_combo.currentIndexChanged.connect(self._on_user_edited)
        common_form.addRow("界面主题:", self.theme_combo)

        self.window_hint_edit = QLineEdit()
        self.window_hint_edit.setPlaceholderText("留空使用默认匹配规则（巅峰坦克 / TankPilot Mock Game）")
        self.window_hint_edit.textEdited.connect(self._on_user_edited)
        common_form.addRow("目标窗口标题提示:", self.window_hint_edit)

        self.low_resource_chk = QCheckBox("默认启用低资源模式（降低后台识别帧率占用）")
        self.low_resource_chk.toggled.connect(self._on_user_edited)
        common_form.addRow("低资源模式:", self.low_resource_chk)

        notif_row = QHBoxLayout()
        notif_row.setSpacing(14)
        self.end_notif_chk = QCheckBox("任务结束时弹出通知")
        self.end_notif_chk.toggled.connect(self._on_user_edited)
        self.end_sound_chk = QCheckBox("播放系统提示音")
        self.end_sound_chk.toggled.connect(self._on_user_edited)
        notif_row.addWidget(self.end_notif_chk)
        notif_row.addWidget(self.end_sound_chk)
        notif_row.addStretch(1)
        common_form.addRow("结束通知与提示音:", notif_row)

        common_card.body_layout().addLayout(common_form)
        root.addWidget(common_card)

        # 2. Advanced & Technical Parameters (Collapsed by default)
        self.advanced_section = CollapsibleSection(
            "高级与技术参数",
            "服务端地址、更新渠道、捕获后端、自定义 FPS 档位、诊断配额与日志轮转参数",
            expanded=False,
        )
        adv_form = QFormLayout()
        adv_form.setSpacing(10)

        self.server_url_edit = QLineEdit()
        self.server_url_edit.setPlaceholderText("https://api.tankpilot.example 或 http://127.0.0.1:8787")
        self.server_url_edit.textEdited.connect(self._on_user_edited)
        adv_form.addRow("服务端 URL:", self.server_url_edit)

        self.update_channel_combo = QComboBox()
        for ch in VALID_UPDATE_CHANNELS:
            self.update_channel_combo.addItem("稳定版 (stable)" if ch == "stable" else "测试版 (beta)", ch)
        self.update_channel_combo.currentIndexChanged.connect(self._on_user_edited)
        adv_form.addRow("更新渠道:", self.update_channel_combo)

        self.capture_backend_combo = QComboBox()
        backend_labels = {
            "auto": "自动选择 (WGC 优先，失败回退 BitBlt)",
            "wgc": "Windows Graphics Capture (WGC)",
            "bitblt": "Win32 BitBlt / PrintWindow",
        }
        for bk in VALID_CAPTURE_BACKENDS:
            self.capture_backend_combo.addItem(backend_labels.get(bk, bk), bk)
        self.capture_backend_combo.currentIndexChanged.connect(self._on_user_edited)
        adv_form.addRow("捕获后端:", self.capture_backend_combo)

        self.fps_idle_spin = QDoubleSpinBox()
        self.fps_idle_spin.setRange(0.5, 60.0)
        self.fps_idle_spin.setSingleStep(0.5)
        self.fps_idle_spin.valueChanged.connect(self._on_user_edited)
        adv_form.addRow("空闲帧率 (FPS):", self.fps_idle_spin)

        self.fps_active_spin = QDoubleSpinBox()
        self.fps_active_spin.setRange(1.0, 60.0)
        self.fps_active_spin.setSingleStep(1.0)
        self.fps_active_spin.valueChanged.connect(self._on_user_edited)
        adv_form.addRow("战斗活跃帧率 (FPS):", self.fps_active_spin)

        self.fps_low_spin = QDoubleSpinBox()
        self.fps_low_spin.setRange(0.5, 30.0)
        self.fps_low_spin.setSingleStep(0.5)
        self.fps_low_spin.valueChanged.connect(self._on_user_edited)
        adv_form.addRow("低资源模式帧率 (FPS):", self.fps_low_spin)

        self.diag_enabled_chk = QCheckBox("发生异常暂停/故障时保存本地诊断截图（绝不自动上传）")
        self.diag_enabled_chk.toggled.connect(self._on_user_edited)
        adv_form.addRow("故障诊断截图:", self.diag_enabled_chk)

        self.diag_quota_spin = QSpinBox()
        self.diag_quota_spin.setRange(1, 4096)
        self.diag_quota_spin.setSuffix(" MB")
        self.diag_quota_spin.valueChanged.connect(self._on_user_edited)
        adv_form.addRow("诊断截图本地配额:", self.diag_quota_spin)

        self.log_level_combo = QComboBox()
        for lvl in ("INFO", "DEBUG", "WARNING", "ERROR"):
            self.log_level_combo.addItem(lvl, lvl)
        self.log_level_combo.currentIndexChanged.connect(self._on_user_edited)
        adv_form.addRow("日志级别:", self.log_level_combo)

        self.log_max_mb_spin = QSpinBox()
        self.log_max_mb_spin.setRange(1, 100)
        self.log_max_mb_spin.setSuffix(" MB")
        self.log_max_mb_spin.valueChanged.connect(self._on_user_edited)
        adv_form.addRow("单日志文件轮转上限:", self.log_max_mb_spin)

        self.log_backup_spin = QSpinBox()
        self.log_backup_spin.setRange(1, 30)
        self.log_backup_spin.valueChanged.connect(self._on_user_edited)
        adv_form.addRow("保留轮转备份数:", self.log_backup_spin)

        self.log_retention_spin = QSpinBox()
        self.log_retention_spin.setRange(1, 365)
        self.log_retention_spin.setSuffix(" 天")
        self.log_retention_spin.valueChanged.connect(self._on_user_edited)
        adv_form.addRow("日志保留天数:", self.log_retention_spin)

        self.advanced_section.body_layout().addLayout(adv_form)
        root.addWidget(self.advanced_section)
        root.addStretch(1)

        # Pinned Save / Reset footer (always accessible)
        footer_card = Card()
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.dirty_badge = StatusBadge("未保存修改", "warning")
        self.dirty_badge.setVisible(False)
        footer.addWidget(self.dirty_badge)

        self.status_label = QLabel("")
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setWordWrap(True)
        footer.addWidget(self.status_label, 1)

        self.reset_btn = QPushButton("恢复默认设置")
        self.reset_btn.setObjectName("DangerOutlineButton")
        self.reset_btn.clicked.connect(self._on_reset_defaults_clicked)
        footer.addWidget(self.reset_btn)

        self.save_btn = QPushButton("保存并应用设置")
        self.save_btn.setObjectName("PrimaryButton")
        self.save_btn.clicked.connect(self._on_save_clicked)
        footer.addWidget(self.save_btn)

        footer_card.body_layout().addLayout(footer)
        outer.addWidget(footer_card)

    def _connect_signals(self) -> None:
        self.controller.theme_changed.connect(self._sync_theme_combo)
        self.controller.pages_refresh_requested.connect(self._on_pages_refresh_requested)

    def apply_theme(self, theme_mode: str) -> None:
        self._sync_theme_combo(theme_mode)

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = bool(dirty)
        self.dirty_badge.setVisible(self._dirty)

    def _on_user_edited(self, *_args: object) -> None:
        if not self._loading:
            self._set_dirty(True)

    def _on_pages_refresh_requested(self) -> None:
        if self._dirty:
            self.status_label.setText(
                "后台设置已变更；当前有未保存修改，已保留您的表单输入"
            )
            return
        self.load_from_controller()

    def _sync_theme_combo(self, theme_mode: str) -> None:
        idx = self.theme_combo.findData(theme_mode)
        if idx >= 0:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(idx)
            self.theme_combo.blockSignals(False)

    def load_from_controller(self) -> None:
        cfg = self.controller.get_app_config()
        self._apply_config_to_widgets(cfg)
        self._set_dirty(False)

    def _apply_config_to_widgets(self, cfg: AppConfig) -> None:
        self._loading = True
        try:
            self._sync_theme_combo(cfg.theme)

            self.window_hint_edit.blockSignals(True)
            self.window_hint_edit.setText(cfg.window_title_hint)
            self.window_hint_edit.blockSignals(False)

            self.low_resource_chk.blockSignals(True)
            self.low_resource_chk.setChecked(bool(cfg.low_resource_mode))
            self.low_resource_chk.blockSignals(False)

            self.end_notif_chk.blockSignals(True)
            self.end_notif_chk.setChecked(bool(cfg.end_notification_enabled))
            self.end_notif_chk.blockSignals(False)

            self.end_sound_chk.blockSignals(True)
            self.end_sound_chk.setChecked(bool(cfg.end_sound_enabled))
            self.end_sound_chk.blockSignals(False)

            self.server_url_edit.blockSignals(True)
            self.server_url_edit.setText(cfg.server_url)
            self.server_url_edit.blockSignals(False)

            idx_ch = self.update_channel_combo.findData(cfg.update_channel)
            if idx_ch >= 0:
                self.update_channel_combo.blockSignals(True)
                self.update_channel_combo.setCurrentIndex(idx_ch)
                self.update_channel_combo.blockSignals(False)

            idx_bk = self.capture_backend_combo.findData(cfg.capture_backend)
            if idx_bk >= 0:
                self.capture_backend_combo.blockSignals(True)
                self.capture_backend_combo.setCurrentIndex(idx_bk)
                self.capture_backend_combo.blockSignals(False)

            for sp, val in (
                (self.fps_idle_spin, float(cfg.fps_idle)),
                (self.fps_active_spin, float(cfg.fps_active)),
                (self.fps_low_spin, float(cfg.fps_low_resource)),
            ):
                sp.blockSignals(True)
                sp.setValue(val)
                sp.blockSignals(False)

            self.diag_enabled_chk.blockSignals(True)
            self.diag_enabled_chk.setChecked(bool(cfg.diagnostic_screenshot_enabled))
            self.diag_enabled_chk.blockSignals(False)

            self.diag_quota_spin.blockSignals(True)
            self.diag_quota_spin.setValue(int(cfg.diagnostic_quota_mb))
            self.diag_quota_spin.blockSignals(False)

            idx_lvl = self.log_level_combo.findData(cfg.log_level.upper())
            if idx_lvl >= 0:
                self.log_level_combo.blockSignals(True)
                self.log_level_combo.setCurrentIndex(idx_lvl)
                self.log_level_combo.blockSignals(False)

            for sp, val in (
                (self.log_max_mb_spin, max(1, int(round(cfg.log_max_bytes / (1024 * 1024))))),
                (self.log_backup_spin, int(cfg.log_backup_count)),
                (self.log_retention_spin, int(cfg.log_retention_days)),
            ):
                sp.blockSignals(True)
                sp.setValue(val)
                sp.blockSignals(False)

            self.advanced_section.set_summary(
                f"{cfg.capture_backend.upper()} · {cfg.update_channel} · 日志 {cfg.log_level.upper()}"
            )
        finally:
            self._loading = False

    def build_app_config(self) -> AppConfig:
        current = self.controller.get_app_config()
        return AppConfig(
            schema_version=current.schema_version,
            theme=str(self.theme_combo.currentData() or "dark"),  # type: ignore[arg-type]
            capture_backend=str(self.capture_backend_combo.currentData() or "auto"),  # type: ignore[arg-type]
            fps_idle=float(self.fps_idle_spin.value()),
            fps_active=float(self.fps_active_spin.value()),
            fps_low_resource=float(self.fps_low_spin.value()),
            low_resource_mode=self.low_resource_chk.isChecked(),
            diagnostic_screenshot_enabled=self.diag_enabled_chk.isChecked(),
            diagnostic_quota_mb=int(self.diag_quota_spin.value()),
            log_max_bytes=int(self.log_max_mb_spin.value()) * 1024 * 1024,
            log_backup_count=int(self.log_backup_spin.value()),
            log_retention_days=int(self.log_retention_spin.value()),
            log_level=str(self.log_level_combo.currentData() or "INFO"),
            server_url=self.server_url_edit.text().strip(),
            update_channel=str(self.update_channel_combo.currentData() or "stable"),  # type: ignore[arg-type]
            source_mode=current.source_mode,
            active_preset=current.active_preset,
            window_title_hint=self.window_hint_edit.text().strip(),
            end_notification_enabled=self.end_notif_chk.isChecked(),
            end_sound_enabled=self.end_sound_chk.isChecked(),
        ).validate()

    def _on_save_clicked(self) -> None:
        try:
            cfg = self.build_app_config()
        except Exception as exc:
            self.status_label.setText(f"设置校验失败: {exc}")
            self.controller.toast_requested.emit(f"设置校验失败: {exc}", "error")
            return
        prev_dirty = self._dirty
        self._dirty = False
        ok, msg = self.controller.save_app_config(cfg)
        self.status_label.setText(msg)
        if ok:
            self._set_dirty(False)
        else:
            self._set_dirty(prev_dirty)

    def _on_reset_defaults_clicked(self) -> None:
        if not ConfirmDialog.ask(
            self,
            "确认恢复默认设置",
            "确定将所有软件设置恢复为出厂默认值并保存吗？（当前预设与本地统计数据不会丢失）",
            confirm_text="恢复默认",
            danger=True,
        ):
            return
        defaults = AppConfig()
        self._apply_config_to_widgets(defaults)
        self._dirty = False
        ok, msg = self.controller.save_app_config(defaults)
        self.status_label.setText("已恢复默认设置" if ok else msg)
        if ok:
            self._set_dirty(False)


__all__ = ["SettingsPage"]

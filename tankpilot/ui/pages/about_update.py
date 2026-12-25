"""About & Update page: action-first version/updates/EULA + compact collapsible notices."""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from tankpilot import BUILD_CHANNEL, VERSION_CODE, __version__
from tankpilot.licensing.terms_service import TermsDocument
from tankpilot.licensing.updater import StagedUpdate, UpdateManifest
from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets import Card, CollapsibleSection, ConfirmDialog, StatusBadge


class AboutUpdatePage(QWidget):
    """关于与更新页：版本状态与安全更新、用户协议前置，SmartScreen 与采集清单紧凑折叠收纳。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("AboutUpdatePage")
        self._latest_manifest: UpdateManifest | None = None
        self._staged_update: StagedUpdate | None = None
        self._has_update: bool = False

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

        # 1. Version Status & Ed25519 Update Workflow (Action-First at Top)
        upd_card = Card(
            "版本信息与安全更新",
            "严禁静默更新或版本降级；更新前需完成 Ed25519 验签与 SHA-256 校验，15 秒健康检查失败自动回滚",
        )
        if upd_card.header_layout is not None:
            self.update_badge = StatusBadge("未检查", "neutral")
            upd_card.header_layout.addWidget(self.update_badge)

        ver_form = QFormLayout()
        ver_form.setSpacing(6)
        self.version_label = QLabel(f"v{__version__} (Version Code: {VERSION_CODE})")
        self.version_label.setObjectName("MonoLabel")
        self.channel_label = QLabel("")
        self.channel_label.setObjectName("MonoLabel")
        ver_form.addRow("当前版本:", self.version_label)
        ver_form.addRow("构建与渠道:", self.channel_label)
        upd_card.body_layout().addLayout(ver_form)

        u_btn_row = QHBoxLayout()
        u_btn_row.setSpacing(10)

        self.check_update_btn = QPushButton("检查更新")
        self.check_update_btn.setObjectName("PrimaryButton")
        self.check_update_btn.clicked.connect(self._on_check_update_clicked)
        u_btn_row.addWidget(self.check_update_btn)

        self.download_update_btn = QPushButton("下载更新")
        self.download_update_btn.setEnabled(False)
        self.download_update_btn.clicked.connect(self._on_download_update_clicked)
        u_btn_row.addWidget(self.download_update_btn)

        self.install_update_btn = QPushButton("安装并重启")
        self.install_update_btn.setObjectName("DangerButton")
        self.install_update_btn.setEnabled(False)
        self.install_update_btn.clicked.connect(self._on_install_update_clicked)
        u_btn_row.addWidget(self.install_update_btn)

        u_btn_row.addStretch(1)
        upd_card.body_layout().addLayout(u_btn_row)

        self.update_detail_label = QLabel("尚未检查远端更新")
        self.update_detail_label.setObjectName("MutedLabel")
        self.update_detail_label.setWordWrap(True)
        upd_card.body_layout().addWidget(self.update_detail_label)

        self.changelog_edit = QPlainTextEdit()
        self.changelog_edit.setReadOnly(True)
        self.changelog_edit.setMaximumHeight(150)
        self.changelog_edit.setFont(QFont("Microsoft YaHei UI", 9))
        self.changelog_edit.setPlaceholderText("检查更新后将在此显示远端版本与更新日志（纯文本安全显示）")
        upd_card.body_layout().addWidget(self.changelog_edit)
        root.addWidget(upd_card)

        # 2. Terms / EULA Card
        terms_card = Card("用户服务协议与免责声明", "仅以纯文本展示并校验 Ed25519 签名与 SHA-256，绝不执行远程 HTML/JS")
        if terms_card.header_layout is not None:
            self.terms_badge = StatusBadge("内置默认条款", "warning")
            terms_card.header_layout.addWidget(self.terms_badge)

        self.terms_summary_label = QLabel("")
        self.terms_summary_label.setObjectName("MonoLabel")
        self.terms_summary_label.setWordWrap(True)
        terms_card.body_layout().addWidget(self.terms_summary_label)

        t_btn_row = QHBoxLayout()
        t_btn_row.setSpacing(10)
        self.view_terms_btn = QPushButton("查看用户协议")
        self.view_terms_btn.clicked.connect(self._on_view_full_terms)
        t_btn_row.addWidget(self.view_terms_btn)

        self.refresh_terms_btn = QPushButton("刷新远端条款")
        self.refresh_terms_btn.clicked.connect(self.controller.refresh_terms_async)
        t_btn_row.addWidget(self.refresh_terms_btn)
        t_btn_row.addStretch(1)
        terms_card.body_layout().addLayout(t_btn_row)
        root.addWidget(terms_card)

        # 3. Compact Collapsible Guidance: SmartScreen & Real Capture Checklist
        self.guidance_section = CollapsibleSection(
            "SmartScreen 说明与真实素材采集指引",
            "便携与安装版均不含自启服务或强制后台常驻；展开查看签名校验与采集规范",
            expanded=False,
        )
        info_form = QFormLayout()
        info_form.setSpacing(8)

        self.smartscreen_label = QLabel(
            "当前测试/便携构建未购买商业 EV/OV 代码签名证书，Windows SmartScreen 首次启动可能出现未知发布者提示；"
            "请核对随包提供的 SHA256SUMS.txt 与 Ed25519 更新清单签名。"
        )
        self.smartscreen_label.setObjectName("MutedLabel")
        self.smartscreen_label.setWordWrap(True)

        self.checklist_label = QLabel(
            "真实客户端接入请阅读 assets/CAPTURE_CHECKLIST.md 与 assets/templates/real/schema_readme.md，"
            "使用 TankPilot Capture 在 1920x1080 / 2560x1440 / 3840x2160 窗口化或无边框模式下采集。"
        )
        self.checklist_label.setObjectName("MutedLabel")
        self.checklist_label.setWordWrap(True)

        info_form.addRow("SmartScreen 说明:", self.smartscreen_label)
        info_form.addRow("真实素材清单:", self.checklist_label)
        self.guidance_section.body_layout().addLayout(info_form)
        root.addWidget(self.guidance_section)
        root.addStretch(1)

    def _connect_signals(self) -> None:
        self.controller.terms_loaded.connect(self._apply_terms_doc)
        self.controller.update_checked.connect(self._on_update_checked)
        self.controller.pages_refresh_requested.connect(self.refresh)

    def apply_theme(self, theme_mode: str) -> None:
        _ = theme_mode

    def refresh(self) -> None:
        if getattr(self.controller, "_is_shutting_down", False):
            return
        self.channel_label.setText(
            f"构建标识: {BUILD_CHANNEL} | 订阅渠道: {self.controller.app_config.update_channel}"
        )
        self._apply_terms_doc(self.controller.get_current_terms())

        ust = self.controller.get_update_status()
        self._latest_manifest = ust.get("latest_manifest")
        self._staged_update = ust.get("staged_update")
        self._has_update = bool(
            self._latest_manifest is not None
            and self._latest_manifest.version_code > VERSION_CODE
        )
        self._refresh_update_buttons(ust)

    def _apply_terms_doc(self, doc: object) -> None:
        if not isinstance(doc, TermsDocument):
            return
        source_map = {
            "remote_verified": ("远端已验签", "success"),
            "cached_verified": ("本地已验签缓存", "info"),
            "embedded_default": ("内置默认条款", "warning"),
        }
        s_txt, s_var = source_map.get(doc.source, ("内置默认条款", "warning"))
        self.terms_badge.set_status(s_txt, s_var)  # type: ignore[arg-type]
        self.terms_summary_label.setText(
            f"标题: {doc.title} | 版本: {doc.version} (code={doc.version_code}) | "
            f"生效时间: {doc.effective_at} | SHA-256: {doc.content_sha256[:16]}..."
        )

    def _on_view_full_terms(self) -> None:
        doc = self.controller.get_current_terms()
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{doc.title} — v{doc.version}")
        dlg.setModal(True)
        dlg.resize(700, 520)

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        header = QLabel(f"版本: {doc.version} | 来源: {doc.source} | SHA-256: {doc.content_sha256[:24]}...")
        header.setObjectName("MutedLabel")
        layout.addWidget(header)

        viewer = QPlainTextEdit()
        viewer.setReadOnly(True)
        viewer.setPlainText(doc.content_text)
        viewer.setFont(QFont("Microsoft YaHei UI", 10))
        layout.addWidget(viewer, 1)

        close_btn = QPushButton("关闭")
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(dlg.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        dlg.exec()

    def _refresh_update_buttons(self, ust: dict[str, Any] | None = None) -> None:
        status = ust or self.controller.get_update_status()
        client_ok = bool(status.get("client_available", False))
        mgr_ok = bool(status.get("update_manager_available", False))

        self.check_update_btn.setEnabled(client_ok and mgr_ok)
        if not client_ok:
            self.check_update_btn.setToolTip("服务端客户端不可用，请检查服务器 URL 设置")
        elif not mgr_ok:
            self.check_update_btn.setToolTip("更新验签公钥未配置，无法验证更新清单")
        else:
            self.check_update_btn.setToolTip("从远端拉取并验证 Ed25519 更新清单")

        can_download = client_ok and mgr_ok and self._has_update and self._latest_manifest is not None
        self.download_update_btn.setEnabled(can_download)
        self.download_update_btn.setToolTip(
            "下载更新包并校验 SHA-256 完整性"
            if can_download
            else "请先检查更新并确认存在更高版本的已验签更新清单"
        )

        can_install = mgr_ok and self._staged_update is not None
        self.install_update_btn.setEnabled(can_install)
        self.install_update_btn.setToolTip(
            "弹出确认框后启动独立安全换包程序并重启应用"
            if can_install
            else "请先下载并校验完成更新包后再安装"
        )

    def _on_check_update_clicked(self) -> None:
        self.check_update_btn.setEnabled(False)
        self.update_badge.set_status("检查中", "info")
        self.update_detail_label.setText("正在获取并校验远端更新清单...")
        self.controller.check_for_updates_async()

    def _on_update_checked(self, payload: dict[str, Any]) -> None:
        if getattr(self.controller, "_is_shutting_down", False):
            return
        ok = bool(payload.get("ok", False))
        has_update = bool(payload.get("has_update", False))
        manifest = payload.get("manifest")
        staged = payload.get("staged")
        error = str(payload.get("error", ""))

        if isinstance(manifest, UpdateManifest):
            self._latest_manifest = manifest
        if isinstance(staged, StagedUpdate):
            self._staged_update = staged
        self._has_update = has_update

        if not ok:
            self.update_badge.set_status("检查失败", "danger")
            self.update_detail_label.setText(f"检查更新失败: {error}")
        elif self._staged_update is not None:
            m = self._staged_update.manifest
            self.update_badge.set_status("已就绪待安装", "success")
            self.update_detail_label.setText(
                f"更新包 v{m.version} (code={m.version_code}, 渠道={m.channel}) "
                f"已通过 Ed25519 签名与 SHA-256 ({m.sha256[:16]}...) 校验，等待您确认安装。"
            )
            self.changelog_edit.setPlainText(m.changelog_md)
        elif has_update and isinstance(manifest, UpdateManifest):
            self.update_badge.set_status("发现新版本", "accent")
            self.update_detail_label.setText(
                f"远端版本: v{manifest.version} (code={manifest.version_code}, 渠道={manifest.channel}) | "
                f"Ed25519 已验签 | SHA-256: {manifest.sha256[:16]}... | 大小: {manifest.size_bytes} 字节"
            )
            self.changelog_edit.setPlainText(manifest.changelog_md)
        else:
            self.update_badge.set_status("已是最新", "success")
            self.update_detail_label.setText(
                f"当前 v{__version__} (code={VERSION_CODE}) 已是当前渠道最新已验签版本。"
            )
            if isinstance(manifest, UpdateManifest):
                self.changelog_edit.setPlainText(manifest.changelog_md)

        self._refresh_update_buttons()

    def _on_download_update_clicked(self) -> None:
        if self._latest_manifest is None:
            return
        self.download_update_btn.setEnabled(False)
        self.update_badge.set_status("下载校验中", "info")
        self.update_detail_label.setText("正在下载更新包并核验 SHA-256 摘要...")
        self.controller.download_update_async(self._latest_manifest)

    def _on_install_update_clicked(self) -> None:
        if self._staged_update is None or getattr(self.controller, "_is_shutting_down", False):
            return
        m = self._staged_update.manifest
        confirmed = ConfirmDialog.ask(
            self,
            "确认安装更新并重启",
            f"即将升级至 v{m.version} (code={m.version_code})。\n"
            "主程序将退出并启动安全换包程序；若 15 秒内启动健康检查失败将自动回滚至当前版本。\n"
            "本地配置与数据库全程保留。",
            confirm_text="立即安装并重启",
            cancel_text="暂不安装",
            danger=True,
        )
        if not confirmed:
            return
        self.install_update_btn.setEnabled(False)
        self.download_update_btn.setEnabled(False)
        self.check_update_btn.setEnabled(False)
        self.update_badge.set_status("正在退出换包", "info")
        self.update_detail_label.setText("正在启动安全换包程序并准备退出主进程...")
        ok, msg = self.controller.apply_staged_update(self._staged_update, user_confirmed=True)
        if not getattr(self.controller, "_is_shutting_down", False):
            self.update_detail_label.setText(msg)
            if not ok:
                self.update_badge.set_status("安装启动失败", "danger")
                self._refresh_update_buttons()


__all__ = ["AboutUpdatePage"]

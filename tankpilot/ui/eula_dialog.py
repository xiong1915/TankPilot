"""Mandatory cold-start EULA & Disclaimer modal dialog for TankPilot."""

from __future__ import annotations

import logging
import weakref

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tankpilot import __version__
from tankpilot.core.models import ConsentRecord, ConsentSource
from tankpilot.licensing.terms_service import TermsDocument, TermsService
from tankpilot.ui.theme import apply_theme, load_app_icon
from tankpilot.ui.widgets.common import BadgeVariant, StatusBadge

logger = logging.getLogger(__name__)

CONSENT_CHECKBOX_TEXT = "我已阅读并理解上述全部风险，自愿承担由此产生的一切后果"

_SOURCE_LABELS: dict[ConsentSource, tuple[str, BadgeVariant]] = {
    "remote_verified": ("远端已验签", "success"),
    "cached_verified": ("本地已验签缓存", "info"),
    "embedded_default": ("内置默认条款", "warning"),
}


class _TermsFetchBridge(QObject):
    fetched = Signal(object, str)  # TermsDocument | None, error_message


class _TermsFetchRunnable(QRunnable):
    def __init__(self, service: TermsService, bridge: _TermsFetchBridge) -> None:
        super().__init__()
        self._service = service
        self._bridge_ref = weakref.ref(bridge)

    def run(self) -> None:
        doc: TermsDocument | None = None
        err = ""
        try:
            doc = self._service.get_latest_terms(timeout=3.0)
        except Exception as exc:
            err = str(exc)
        bridge = self._bridge_ref()
        if bridge is not None:
            try:
                bridge.fetched.emit(doc, err)
            except RuntimeError:
                pass


class EulaDialog(QDialog):
    """Mandatory cold-start EULA modal requiring scroll-to-bottom and explicit consent."""

    def __init__(
        self,
        terms_service: TermsService,
        *,
        app_version: str = __version__,
        theme_mode: str = "dark",
        fetch_remote: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._terms_service = terms_service
        self._app_version = app_version
        self._theme_mode = theme_mode
        self._fetch_remote = bool(fetch_remote)
        self._fetch_started = False
        self._scrolled_to_bottom = False
        self._is_shown = False
        self._current_terms: TermsDocument = self._load_initial_fallback()
        self.accepted_consent: ConsentRecord | None = None

        self.setObjectName("EulaDialog")
        self.setWindowTitle("用户服务协议与全面免责声明 — TankPilot")
        self.setModal(True)
        self.setMinimumSize(700, 560)
        self.resize(760, 620)
        icon = load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        self._bridge = _TermsFetchBridge(self)
        self._bridge.fetched.connect(self._on_remote_terms_fetched)

        self._build_ui()
        apply_theme(self, self._theme_mode)
        self._apply_terms_document(self._current_terms, reset_scroll=True)
        self._update_accept_enabled()

    @property
    def current_terms(self) -> TermsDocument:
        return self._current_terms

    @property
    def scrolled_to_bottom(self) -> bool:
        return self._scrolled_to_bottom

    def _load_initial_fallback(self) -> TermsDocument:
        cached = self._terms_service.load_cached_terms()
        if cached is not None:
            return cached
        return self._terms_service.load_embedded_default_terms()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Header
        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        self.title_label = QLabel("《TankPilot 用户服务协议与全面免责声明》")
        self.title_label.setObjectName("PageTitle")
        title_col.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("MutedLabel")
        title_col.addWidget(self.meta_label)
        header_row.addLayout(title_col, 1)

        self.source_badge = StatusBadge("内置默认条款", "warning")
        header_row.addWidget(self.source_badge)
        root.addLayout(header_row)

        # Plain text terms viewer (NEVER HTML/JS)
        viewer_card = QFrame()
        viewer_card.setObjectName("Card")
        viewer_layout = QVBoxLayout(viewer_card)
        viewer_layout.setContentsMargins(10, 10, 10, 10)
        viewer_layout.setSpacing(6)

        self.terms_edit = QPlainTextEdit()
        self.terms_edit.setObjectName("EulaPlainText")
        self.terms_edit.setReadOnly(True)
        self.terms_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        font = QFont("Microsoft YaHei UI", 10)
        self.terms_edit.setFont(font)
        self.terms_edit.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        self.terms_edit.verticalScrollBar().rangeChanged.connect(self._on_scroll_range_changed)
        viewer_layout.addWidget(self.terms_edit, 1)

        self.scroll_hint_label = QLabel("请向下滚动阅读完整协议正文至底部后，方可勾选同意并继续。")
        self.scroll_hint_label.setObjectName("SubtleLabel")
        viewer_layout.addWidget(self.scroll_hint_label)
        root.addWidget(viewer_card, 1)

        # Mandatory verbatim checkbox (strictly NO "不再提示" option)
        self.agree_checkbox = QCheckBox(CONSENT_CHECKBOX_TEXT)
        self.agree_checkbox.setObjectName("EulaAgreeCheckBox")
        self.agree_checkbox.toggled.connect(self._on_checkbox_toggled)
        root.addWidget(self.agree_checkbox)

        # Footer action buttons
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.fetch_status_label = QLabel("")
        self.fetch_status_label.setObjectName("SubtleLabel")
        footer.addWidget(self.fetch_status_label, 1)

        self.reject_btn = QPushButton("不同意并退出")
        self.reject_btn.setObjectName("DangerOutlineButton")
        self.reject_btn.clicked.connect(self.reject)
        footer.addWidget(self.reject_btn)

        self.accept_btn = QPushButton("同意并继续")
        self.accept_btn.setObjectName("PrimaryButton")
        self.accept_btn.setEnabled(False)
        self.accept_btn.clicked.connect(self._on_accept_clicked)
        footer.addWidget(self.accept_btn)

        root.addLayout(footer)

    def _apply_terms_document(self, doc: TermsDocument, *, reset_scroll: bool) -> None:
        self._current_terms = doc
        self.title_label.setText(doc.title)
        source_text, badge_variant = _SOURCE_LABELS.get(doc.source, ("内置默认条款", "warning"))
        self.source_badge.set_status(source_text, badge_variant)
        sha_prefix = doc.content_sha256[:16]
        self.meta_label.setText(
            f"版本: {doc.version}  |  生效时间: {doc.effective_at}  |  SHA-256: {sha_prefix}..."
        )
        self.terms_edit.setPlainText(doc.content_text)
        if reset_scroll:
            self._scrolled_to_bottom = False
            self.terms_edit.verticalScrollBar().setValue(0)
            self.scroll_hint_label.setText("请向下滚动阅读完整协议正文至底部后，方可勾选同意并继续。")
        self._update_accept_enabled()

    def _start_nonblocking_fetch(self) -> None:
        self.fetch_status_label.setText("正在后台核验最新远程协议...")
        runnable = _TermsFetchRunnable(self._terms_service, self._bridge)
        QThreadPool.globalInstance().start(runnable)

    def _on_remote_terms_fetched(self, doc: object, error_msg: str) -> None:
        if not isinstance(doc, TermsDocument):
            if error_msg:
                logger.warning("Background terms fetch failed: %s", error_msg)
            self.fetch_status_label.setText("离线模式：已回退至本地已验证/默认条款")
            return

        if doc.source == "remote_verified":
            self.fetch_status_label.setText("已同步并完成 Ed25519 签名校验")
        elif doc.source == "cached_verified":
            self.fetch_status_label.setText("远程不可用，已使用本地已验签缓存")
        else:
            self.fetch_status_label.setText("远程不可用，已使用内置默认条款")

        changed = (
            doc.content_sha256 != self._current_terms.content_sha256
            or doc.version != self._current_terms.version
            or doc.source != self._current_terms.source
        )
        if changed:
            content_changed = doc.content_sha256 != self._current_terms.content_sha256
            self._apply_terms_document(doc, reset_scroll=content_changed)
            if content_changed and self._is_shown:
                QTimer.singleShot(0, self._check_scroll_position)

    def _check_scroll_position(self) -> None:
        sb = self.terms_edit.verticalScrollBar()
        max_val = sb.maximum()
        val = sb.value()
        if max_val > 0:
            if val >= max_val - 4:
                self._scrolled_to_bottom = True
        elif self._is_shown and self.terms_edit.viewport().height() > 20:
            # Content fits completely within viewport without overflow
            self._scrolled_to_bottom = True

        if self._scrolled_to_bottom:
            self.scroll_hint_label.setText("已阅读至协议底部。")
        self._update_accept_enabled()

    def _on_scroll_changed(self, _value: int) -> None:
        self._check_scroll_position()

    def _on_scroll_range_changed(self, _min_val: int, _max_val: int) -> None:
        if self._is_shown:
            self._check_scroll_position()

    def _on_checkbox_toggled(self, _checked: bool) -> None:
        self._update_accept_enabled()

    def _update_accept_enabled(self) -> None:
        can_accept = self._scrolled_to_bottom and self.agree_checkbox.isChecked()
        self.accept_btn.setEnabled(can_accept)

    def showEvent(self, event: object) -> None:  # noqa: N802
        super().showEvent(event)  # type: ignore[arg-type]
        self._is_shown = True
        if self._fetch_remote and not self._fetch_started and self._terms_service.client is not None:
            self._fetch_started = True
            self._start_nonblocking_fetch()
        QTimer.singleShot(0, self._check_scroll_position)

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)  # type: ignore[arg-type]
        if self._is_shown:
            self._check_scroll_position()

    def _on_accept_clicked(self) -> None:
        if not (self._scrolled_to_bottom and self.agree_checkbox.isChecked()):
            self._update_accept_enabled()
            return
        self.accepted_consent = self._terms_service.record_user_consent(
            self._current_terms,
            app_version=self._app_version,
        )
        self.accept()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.reject()
        super().closeEvent(event)


__all__ = ["CONSENT_CHECKBOX_TEXT", "EulaDialog"]

"""License Management page: action-first activation/refresh + collapsible technical details."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any

from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from tankpilot.ui.viewmodels import TankPilotController
from tankpilot.ui.widgets import Card, CollapsibleSection, StatusBadge


def _format_grace_countdown(grace_iso: str | None) -> str:
    if not grace_iso:
        return "暂无数据"
    try:
        target = datetime.fromisoformat(grace_iso.replace("Z", "+00:00"))
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        delta_s = int((target - now).total_seconds())
        if delta_s <= 0:
            return f"{grace_iso} (已到期)"
        hours, rem = divmod(delta_s, 3600)
        mins = rem // 60
        return f"{grace_iso} (剩余 {hours} 小时 {mins} 分钟)"
    except Exception:
        return grace_iso


class LicensePage(QWidget):
    """授权管理页：激活操作与核心状态前置，设备绑定与安全技术详情折叠收纳。"""

    def __init__(
        self,
        controller: TankPilotController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("LicensePage")
        self._submitting_op: str | None = None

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

        # 1. Action-First Card: Activation & Status Refresh
        act_card = Card("激活与在线刷新", "输入激活码完成设备授权；激活码仅通过 HTTPS + PoP 签名提交，绝不写入本地日志")
        if act_card.header_layout is not None:
            self.status_badge = StatusBadge("未激活", "danger")
            act_card.header_layout.addWidget(self.status_badge)

        code_row = QHBoxLayout()
        code_row.setSpacing(8)
        self.code_edit = QLineEdit()
        self.code_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.code_edit.setPlaceholderText("请输入激活码 (如 TP-XXXXX-XXXXX-XXXXX-XXXXX-XXXXX-XXX)")
        code_row.addWidget(self.code_edit, 1)

        self.toggle_echo_btn = QPushButton("显示")
        self.toggle_echo_btn.setCheckable(True)
        self.toggle_echo_btn.toggled.connect(self._on_toggle_echo)
        code_row.addWidget(self.toggle_echo_btn)

        self.clear_code_btn = QPushButton("清空")
        self.clear_code_btn.clicked.connect(self.code_edit.clear)
        code_row.addWidget(self.clear_code_btn)
        act_card.body_layout().addLayout(code_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.activate_btn = QPushButton("激活")
        self.activate_btn.setObjectName("PrimaryButton")
        self.activate_btn.clicked.connect(self._on_activate_clicked)
        btn_row.addWidget(self.activate_btn)

        self.refresh_btn = QPushButton("刷新状态 / 立即心跳")
        self.refresh_btn.clicked.connect(self._on_refresh_clicked)
        btn_row.addWidget(self.refresh_btn)

        btn_row.addStretch(1)
        act_card.body_layout().addLayout(btn_row)

        self.op_status_label = QLabel("")
        self.op_status_label.setObjectName("MutedLabel")
        self.op_status_label.setWordWrap(True)
        act_card.body_layout().addWidget(self.op_status_label)
        root.addWidget(act_card)

        # 2. Core License Summary Card (Always visible at top)
        lic_card = Card("当前授权摘要", "展示授权状态、类型、有效期与离线宽限时间")
        lic_form = QFormLayout()
        lic_form.setSpacing(8)
        self.license_type_label = QLabel("暂无数据")
        self.expires_at_label = QLabel("暂无数据")
        self.grace_label = QLabel("暂无数据")
        self.status_msg_label = QLabel("")
        self.status_msg_label.setWordWrap(True)

        for lbl in (
            self.license_type_label,
            self.expires_at_label,
            self.grace_label,
        ):
            lbl.setObjectName("MonoLabel")

        lic_form.addRow("授权类型:", self.license_type_label)
        lic_form.addRow("到期时间:", self.expires_at_label)
        lic_form.addRow("离线宽限:", self.grace_label)
        lic_form.addRow("状态说明:", self.status_msg_label)
        lic_card.body_layout().addLayout(lic_form)
        root.addWidget(lic_card)

        # 3. Collapsible Technical Details (Default collapsed)
        self.tech_section = CollapsibleSection(
            "设备绑定与安全技术详情",
            "本地设备标识、凭证版本号、公钥摘要与 DPAPI 保护状态（不读取硬盘/主板/BIOS 原始序列号）",
            expanded=False,
        )
        tech_form = QFormLayout()
        tech_form.setSpacing(8)

        self.license_id_label = QLabel("暂无数据")
        self.issued_at_label = QLabel("暂无数据")
        self.last_check_label = QLabel("暂无数据")
        self.version_label = QLabel("暂无数据")
        self.device_id_label = QLabel("-")
        self.pubkey_hash_label = QLabel("-")
        self.fp_hash_label = QLabel("-")
        self.device_label_lbl = QLabel("-")
        self.dpapi_status_label = QLabel("-")

        for lbl in (
            self.license_id_label,
            self.issued_at_label,
            self.last_check_label,
            self.version_label,
            self.device_id_label,
            self.pubkey_hash_label,
            self.fp_hash_label,
            self.device_label_lbl,
            self.dpapi_status_label,
        ):
            lbl.setObjectName("MonoLabel")

        tech_form.addRow("授权 ID:", self.license_id_label)
        tech_form.addRow("签发时间:", self.issued_at_label)
        tech_form.addRow("最近校验时间:", self.last_check_label)
        tech_form.addRow("凭证版本号:", self.version_label)
        tech_form.addRow("Device ID:", self.device_id_label)
        tech_form.addRow("设备公钥 SHA-256:", self.pubkey_hash_label)
        tech_form.addRow("设备指纹摘要:", self.fp_hash_label)
        tech_form.addRow("设备标签:", self.device_label_lbl)
        tech_form.addRow("DPAPI 保护状态:", self.dpapi_status_label)

        self.tech_section.body_layout().addLayout(tech_form)
        root.addWidget(self.tech_section)
        root.addStretch(1)

    def _connect_signals(self) -> None:
        self.controller.license_changed.connect(self._on_license_changed)
        self.controller.operation_completed.connect(self._on_operation_completed)
        self.controller.pages_refresh_requested.connect(self.refresh)

    def _on_license_changed(self, summary: dict[str, Any]) -> None:
        self.refresh(summary)

    def apply_theme(self, theme_mode: str) -> None:
        _ = theme_mode

    def refresh(self, license_summary: dict[str, Any] | None = None) -> None:
        lic = dict(license_summary) if license_summary is not None else self.controller.get_license_status()
        cache = self.controller.db.get_license_cache()
        valid = bool(lic.get("valid", False))
        offline = bool(lic.get("offline_mode", False))
        code = str(lic.get("code", "UNLICENSED"))

        if valid:
            if offline:
                self.status_badge.set_status("离线宽限中", "warning")
            else:
                self.status_badge.set_status("已授权", "success")
        elif code == "UNLICENSED":
            self.status_badge.set_status("未激活", "danger")
        else:
            self.status_badge.set_status(f"授权受限 ({code})", "danger")

        self.status_msg_label.setText(str(lic.get("message", "")))

        if cache is not None:
            issued_at = "暂无数据"
            try:
                cred = json.loads(cache.credential_json)
                issued_at = str(cred.get("payload", {}).get("issued_at", "暂无数据"))
            except Exception:
                pass
            self.license_type_label.setText(cache.license_type)
            self.license_id_label.setText(cache.license_id)
            self.issued_at_label.setText(issued_at)
            self.expires_at_label.setText(cache.expires_at or "永久有效")
            self.grace_label.setText(_format_grace_countdown(cache.offline_grace_until))
            self.last_check_label.setText(
                f"服务端: {cache.last_verified_server_at} | 本地检查: {lic.get('checked_at', '-')}"
            )
            self.version_label.setText(f"v{cache.license_version}")
        elif valid:
            self.license_type_label.setText(str(lic.get("license_type") or "test"))
            self.license_id_label.setText(str(lic.get("license_id") or "暂无数据"))
            self.issued_at_label.setText("暂无数据")
            self.expires_at_label.setText(str(lic.get("expires_at") or "暂无数据"))
            self.grace_label.setText("暂无数据")
            self.last_check_label.setText(str(lic.get("checked_at") or "暂无数据"))
            self.version_label.setText("暂无数据")
        else:
            for lbl in (
                self.license_type_label,
                self.license_id_label,
                self.issued_at_label,
                self.expires_at_label,
                self.grace_label,
                self.version_label,
            ):
                lbl.setText("暂无数据")
            self.last_check_label.setText(str(lic.get("checked_at") or "暂无数据"))

        # Device info (updated even while tech_section is collapsed)
        dev = self.controller.get_device_info()
        self.device_id_label.setText(dev["device_id"])
        self.pubkey_hash_label.setText(dev["public_key_sha256"][:24] + "...")
        self.fp_hash_label.setText(dev["fingerprint_prefix"])
        self.device_label_lbl.setText(dev["device_label"])
        dpapi_exists = self.controller.paths.device_dpapi_file.is_file()
        clock_exists = self.controller.paths.clock_state_dpapi_file.is_file()
        if sys.platform == "win32" and dpapi_exists:
            clock_note = "已写入防回拨时钟" if clock_exists else "待首次校准时钟"
            self.dpapi_status_label.setText(f"Windows DPAPI 已密封 ({clock_note})")
        else:
            self.dpapi_status_label.setText("不可用")

        self.tech_section.set_summary(f"Device {dev['device_id'][:10]}...")

        # Button enablement with double-submit protection
        is_busy = self._submitting_op is not None
        client_ok = bool(lic.get("client_available", False))
        client_err = str(lic.get("client_error") or "授权服务端客户端不可用，请检查服务器 URL 设置")
        self.activate_btn.setEnabled(client_ok and not is_busy)
        self.activate_btn.setToolTip(
            "向授权服务端提交设备 PoP 签名与激活码完成绑定" if client_ok else client_err
        )

        has_cached_id = cache is not None or bool(
            self.controller.license_gate and self.controller.license_gate.current_license_id()
        )
        self.refresh_btn.setEnabled(client_ok and has_cached_id and not is_busy)
        if not client_ok:
            self.refresh_btn.setToolTip(client_err)
        elif not has_cached_id:
            self.refresh_btn.setToolTip("当前尚未激活，无授权记录可刷新")
        else:
            self.refresh_btn.setToolTip("向服务端发送心跳同步最新授权状态与离线宽限时间")

    def _on_toggle_echo(self, checked: bool) -> None:
        self.code_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )
        self.toggle_echo_btn.setText("隐藏" if checked else "显示")

    def _on_activate_clicked(self) -> None:
        if self._submitting_op is not None:
            return
        code = self.code_edit.text().strip()
        if not code:
            self.op_status_label.setText("请输入激活码")
            return
        self._submitting_op = "activate"
        self.activate_btn.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        self.op_status_label.setText("正在校验激活码并绑定设备...")
        self.controller.activate_license_async(code)

    def _on_refresh_clicked(self) -> None:
        if self._submitting_op is not None:
            return
        self._submitting_op = "heartbeat"
        self.activate_btn.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        self.op_status_label.setText("正在同步授权心跳...")
        self.controller.refresh_license_async()

    def _on_operation_completed(self, op_name: str, ok: bool, message: str) -> None:
        if op_name not in ("activate", "heartbeat"):
            return
        if self._submitting_op == op_name:
            self._submitting_op = None
        self.op_status_label.setText(message)
        if op_name == "activate" and ok:
            self.code_edit.clear()
        self.refresh()


__all__ = ["LicensePage"]

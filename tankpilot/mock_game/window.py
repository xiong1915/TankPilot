"""PySide6 Mock Game Window, deterministic renderer, and template generator."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QKeyEvent, QMouseEvent, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tankpilot.mock_game.state import (
    POPUP_SCENES,
    GameMode,
    MockGameConfig,
    MockGameSnapshot,
    MockGameStateMachine,
    MockScene,
)

REFERENCE_WIDTH = 1920
REFERENCE_HEIGHT = 1080
WINDOW_TITLE = "TankPilot Mock Game [MOCK]"

SUPPORTED_RESOLUTIONS: tuple[tuple[int, int], ...] = (
    (1920, 1080),
    (2560, 1440),
    (3840, 2160),
    (1280, 720),
    (960, 540),
)

FORBIDDEN_KEYWORDS: list[str] = [
    "购买",
    "充值",
    "消费",
    "钻石兑换",
    "Confirm Purchase",
]


@dataclass(frozen=True, slots=True)
class NormalizedRect:
    """Normalized [x1, y1, x2, y2] rectangle in [0.0, 1.0] reference space."""

    x1: float
    y1: float
    x2: float
    y2: float

    def to_list(self) -> list[float]:
        return [self.x1, self.y1, self.x2, self.y2]

    def to_qrectf(self, width: float, height: float) -> QRectF:
        return QRectF(
            self.x1 * width,
            self.y1 * height,
            (self.x2 - self.x1) * width,
            (self.y2 - self.y1) * height,
        )

    def to_pixel_box(self, width: int = REFERENCE_WIDTH, height: int = REFERENCE_HEIGHT) -> tuple[int, int, int, int]:
        px1 = int(round(self.x1 * width))
        py1 = int(round(self.y1 * height))
        px2 = int(round(self.x2 * width))
        py2 = int(round(self.y2 * height))
        return (px1, py1, px2, py2)

    def contains_norm(self, nx: float, ny: float) -> bool:
        return self.x1 <= nx <= self.x2 and self.y1 <= ny <= self.y2


# Canonical normalized rectangles (1920x1080 reference)
RECTS: dict[str, NormalizedRect] = {
    # Top HUD bar
    "mock_banner": NormalizedRect(0.015, 0.015, 0.46, 0.075),
    "daily_counter": NormalizedRect(0.50, 0.02, 0.68, 0.07),
    "gold_counter": NormalizedRect(0.70, 0.02, 0.82, 0.07),
    "exp_counter": NormalizedRect(0.83, 0.02, 0.95, 0.07),
    # LOBBY
    "lobby_mode_btn": NormalizedRect(0.08, 0.80, 0.28, 0.89),
    "lobby_start_btn": NormalizedRect(0.37, 0.78, 0.63, 0.90),
    "lobby_daily_btn": NormalizedRect(0.68, 0.80, 0.84, 0.89),
    "lobby_shop_trap_btn": NormalizedRect(0.86, 0.80, 0.98, 0.89),
    # MODE_SELECT
    "mode_select_anchor": NormalizedRect(0.30, 0.13, 0.70, 0.22),
    "mode_btn_comprehensive": NormalizedRect(0.10, 0.28, 0.34, 0.43),
    "mode_btn_gold_target": NormalizedRect(0.38, 0.28, 0.62, 0.43),
    "mode_btn_exp_target": NormalizedRect(0.66, 0.28, 0.90, 0.43),
    "mode_btn_daily_tasks": NormalizedRect(0.22, 0.49, 0.46, 0.64),
    "mode_btn_custom": NormalizedRect(0.54, 0.49, 0.78, 0.64),
    "mode_back_btn": NormalizedRect(0.10, 0.79, 0.30, 0.89),
    "mode_start_btn": NormalizedRect(0.38, 0.78, 0.62, 0.90),
    # MATCHMAKING
    "matchmaking_anchor": NormalizedRect(0.30, 0.26, 0.70, 0.37),
    "matchmaking_timer": NormalizedRect(0.34, 0.44, 0.66, 0.54),
    "matchmaking_cancel_btn": NormalizedRect(0.40, 0.70, 0.60, 0.81),
    # IN_BATTLE
    "battle_hud_hp": NormalizedRect(0.03, 0.12, 0.22, 0.19),
    "hp_counter": NormalizedRect(0.03, 0.20, 0.26, 0.26),
    "battle_timer": NormalizedRect(0.36, 0.12, 0.64, 0.19),
    "battlefield_canvas": NormalizedRect(0.04, 0.28, 0.96, 0.88),
    # BATTLE_SETTLEMENT
    "settlement_result": NormalizedRect(0.30, 0.16, 0.70, 0.28),
    "settlement_gold_delta": NormalizedRect(0.24, 0.40, 0.48, 0.52),
    "settlement_exp_delta": NormalizedRect(0.52, 0.40, 0.76, 0.52),
    "settlement_continue_btn": NormalizedRect(0.37, 0.75, 0.63, 0.87),
    # DAILY_TASKS
    "daily_tasks_anchor": NormalizedRect(0.30, 0.13, 0.70, 0.22),
    "daily_back_btn": NormalizedRect(0.22, 0.78, 0.44, 0.89),
    "daily_claim_btn": NormalizedRect(0.56, 0.78, 0.78, 0.89),
    # POPUPS
    "popup_dialog": NormalizedRect(0.24, 0.22, 0.76, 0.78),
    "popup_unknown_close": NormalizedRect(0.40, 0.61, 0.60, 0.71),
    "popup_network_retry": NormalizedRect(0.40, 0.61, 0.60, 0.71),
    "popup_shop_confirm_trap": NormalizedRect(0.28, 0.61, 0.48, 0.71),
    "popup_shop_cancel": NormalizedRect(0.52, 0.61, 0.72, 0.71),
}

OCR_REGIONS: dict[str, NormalizedRect] = {
    "gold_counter": RECTS["gold_counter"],
    "exp_counter": RECTS["exp_counter"],
    "daily_counter": RECTS["daily_counter"],
    "hp_counter": RECTS["hp_counter"],
    "battle_timer": RECTS["battle_timer"],
    "settlement_result": RECTS["settlement_result"],
    "settlement_gold_delta": RECTS["settlement_gold_delta"],
    "settlement_exp_delta": RECTS["settlement_exp_delta"],
    "shop_trap_btn": RECTS["popup_shop_confirm_trap"],
    "lobby_shop_trap_btn": RECTS["lobby_shop_trap_btn"],
}

TEMPLATE_SPECS: dict[str, dict[str, object]] = {
    "lobby_start_btn": {"file": "lobby_start_btn.png", "rect": RECTS["lobby_start_btn"], "scene": MockScene.LOBBY},
    "mode_select_anchor": {"file": "mode_select_anchor.png", "rect": RECTS["mode_select_anchor"], "scene": MockScene.MODE_SELECT},
    "matchmaking_anchor": {"file": "matchmaking_anchor.png", "rect": RECTS["matchmaking_anchor"], "scene": MockScene.MATCHMAKING},
    "battle_hud_hp": {"file": "battle_hud_hp.png", "rect": RECTS["battle_hud_hp"], "scene": MockScene.IN_BATTLE},
    "settlement_continue_btn": {"file": "settlement_continue_btn.png", "rect": RECTS["settlement_continue_btn"], "scene": MockScene.BATTLE_SETTLEMENT},
    "daily_tasks_anchor": {"file": "daily_tasks_anchor.png", "rect": RECTS["daily_tasks_anchor"], "scene": MockScene.DAILY_TASKS},
    "daily_claim_btn": {"file": "daily_claim_btn.png", "rect": RECTS["daily_claim_btn"], "scene": MockScene.DAILY_TASKS},
    "popup_unknown_close": {"file": "popup_unknown_close.png", "rect": RECTS["popup_unknown_close"], "scene": MockScene.POPUP_UNKNOWN},
    "popup_network_retry": {"file": "popup_network_retry.png", "rect": RECTS["popup_network_retry"], "scene": MockScene.POPUP_NETWORK_ERROR},
    "popup_shop_cancel": {"file": "popup_shop_cancel.png", "rect": RECTS["popup_shop_cancel"], "scene": MockScene.POPUP_SHOP_GUARD},
}

MODE_DISPLAY_NAMES: dict[GameMode, str] = {
    GameMode.COMPREHENSIVE: "综合模式 COMPREHENSIVE",
    GameMode.GOLD_TARGET: "金币目标 GOLD TARGET",
    GameMode.EXP_TARGET: "经验目标 EXP TARGET",
    GameMode.DAILY_TASKS: "日常任务 DAILY TASKS",
    GameMode.CUSTOM: "自定义模式 CUSTOM",
}


_FONTS_LOADED = False


def ensure_fonts_loaded() -> None:
    """Register standard Windows UI/monospace fonts for offscreen Qt backends."""
    global _FONTS_LOADED
    if _FONTS_LOADED:
        return
    if QApplication.instance() is None:
        return
    existing = set(QFontDatabase.families())
    if "Microsoft YaHei UI" in existing and "Arial" in existing:
        _FONTS_LOADED = True
        return
    windir_fonts = Path(r"C:\Windows\Fonts")
    for fname in ("msyh.ttc", "msyhbd.ttc", "arial.ttf", "arialbd.ttf"):
        fpath = windir_fonts / fname
        if fpath.exists():
            QFontDatabase.addApplicationFont(str(fpath))
    _FONTS_LOADED = True


def _make_font(family: str, pixel_size: int, bold: bool = True) -> QFont:
    ensure_fonts_loaded()
    font = QFont(family)
    font.setPixelSize(pixel_size)
    font.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    return font


def _draw_button(
    painter: QPainter,
    rect: NormalizedRect,
    label: str,
    bg_color: QColor,
    border_color: QColor,
    text_color: QColor,
    font_px: int = 28,
    accent_bar: Optional[QColor] = None,
) -> None:
    qrect = rect.to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.save()
    painter.setPen(QPen(border_color, 3))
    painter.setBrush(bg_color)
    painter.drawRoundedRect(qrect, 12, 12)
    if accent_bar is not None:
        bar_rect = QRectF(qrect.left() + 8, qrect.top() + 8, 10, qrect.height() - 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent_bar)
        painter.drawRoundedRect(bar_rect, 4, 4)
    painter.setPen(text_color)
    painter.setFont(_make_font("Microsoft YaHei UI", font_px, bold=True))
    painter.drawText(qrect, Qt.AlignmentFlag.AlignCenter, label)
    painter.restore()


def _draw_tank_silhouette(
    painter: QPainter,
    cx: float,
    cy: float,
    scale: float,
    body_color: QColor,
    accent_color: QColor,
    facing_right: bool = True,
) -> None:
    painter.save()
    painter.translate(cx, cy)
    if not facing_right:
        painter.scale(-1.0, 1.0)
    painter.scale(scale, scale)

    # Treads
    painter.setPen(QPen(QColor("#0B0F17"), 4))
    painter.setBrush(QColor("#232B38"))
    painter.drawRoundedRect(QRectF(-120, 18, 240, 44), 18, 18)

    # Wheels
    painter.setBrush(QColor("#3E4B5E"))
    for wx in (-90, -45, 0, 45, 90):
        painter.drawEllipse(QPointF(wx, 40), 13, 13)

    # Hull
    hull = QPolygonF(
        [
            QPointF(-110, 20),
            QPointF(-85, -18),
            QPointF(92, -18),
            QPointF(118, 20),
        ]
    )
    painter.setBrush(body_color)
    painter.drawPolygon(hull)

    # Turret
    turret = QPolygonF(
        [
            QPointF(-56, -18),
            QPointF(-40, -56),
            QPointF(44, -56),
            QPointF(62, -18),
        ]
    )
    painter.setBrush(body_color.lighter(115))
    painter.drawPolygon(turret)

    # Cannon barrel
    painter.setBrush(accent_color)
    painter.drawRoundedRect(QRectF(56, -45, 118, 14), 4, 4)
    painter.drawRoundedRect(QRectF(162, -48, 18, 20), 3, 3)

    # Emblem stripe
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(accent_color)
    painter.drawRect(QRectF(-26, -42, 40, 8))
    painter.restore()


def _draw_top_hud(painter: QPainter, snap: MockGameSnapshot) -> None:
    # Top bar strip
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(12, 16, 24, 235))
    painter.drawRect(QRectF(0, 0, REFERENCE_WIDTH, 96))
    painter.setPen(QPen(QColor("#263145"), 2))
    painter.drawLine(0, 96, REFERENCE_WIDTH, 96)

    # [MOCK GAME ENVIRONMENT - 模拟游戏环境] watermark/banner
    banner_rect = RECTS["mock_banner"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#F59E0B"), 2))
    painter.setBrush(QColor("#241B0A"))
    painter.drawRoundedRect(banner_rect, 8, 8)
    painter.setPen(QColor("#FBBF24"))
    painter.setFont(_make_font("Microsoft YaHei UI", 22, bold=True))
    painter.drawText(
        banner_rect,
        Qt.AlignmentFlag.AlignCenter,
        "[MOCK GAME ENVIRONMENT - 模拟游戏环境]",
    )

    # Daily progress pill
    daily_rect = RECTS["daily_counter"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#334155"), 2))
    painter.setBrush(QColor("#141923"))
    painter.drawRoundedRect(daily_rect, 8, 8)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(_make_font("Arial", 26, bold=True))
    painter.drawText(
        daily_rect,
        Qt.AlignmentFlag.AlignCenter,
        f"DAILY {snap.daily_progress}/{snap.daily_target}",
    )

    # GOLD counter pill (exact ROI [0.70, 0.02, 0.82, 0.07])
    gold_rect = RECTS["gold_counter"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#B45309"), 2))
    painter.setBrush(QColor("#141923"))
    painter.drawRoundedRect(gold_rect, 8, 8)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(_make_font("Arial", 26, bold=True))
    painter.drawText(gold_rect, Qt.AlignmentFlag.AlignCenter, f"GOLD {snap.gold}")

    # EXP counter pill (exact ROI [0.83, 0.02, 0.95, 0.07])
    exp_rect = RECTS["exp_counter"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#0E7490"), 2))
    painter.setBrush(QColor("#141923"))
    painter.drawRoundedRect(exp_rect, 8, 8)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(_make_font("Arial", 26, bold=True))
    painter.drawText(exp_rect, Qt.AlignmentFlag.AlignCenter, f"EXP {snap.exp}")
    painter.restore()


def _draw_lobby(painter: QPainter, snap: MockGameSnapshot) -> None:
    # Hangar grid backdrop
    painter.save()
    painter.setPen(QPen(QColor("#1E293B"), 1))
    for gx in range(0, REFERENCE_WIDTH, 120):
        painter.drawLine(gx, 100, gx, REFERENCE_HEIGHT)
    for gy in range(120, REFERENCE_HEIGHT, 120):
        painter.drawLine(0, gy, REFERENCE_WIDTH, gy)

    # Center vehicle showcase card
    card = QRectF(240, 140, 1440, 610)
    painter.setPen(QPen(QColor("#2B394F"), 3))
    painter.setBrush(QColor(17, 24, 39, 210))
    painter.drawRoundedRect(card, 18, 18)

    painter.setPen(QColor("#E2E8F0"))
    painter.setFont(_make_font("Microsoft YaHei UI", 36, bold=True))
    painter.drawText(QRectF(280, 165, 1360, 56), Qt.AlignmentFlag.AlignCenter, "巅峰坦克 MOCK 车库大厅")

    painter.setPen(QColor("#38BDF8"))
    painter.setFont(_make_font("Microsoft YaHei UI", 24, bold=True))
    painter.drawText(
        QRectF(280, 228, 1360, 42),
        Qt.AlignmentFlag.AlignCenter,
        f"当前出击模式: {MODE_DISPLAY_NAMES[snap.selected_mode]}",
    )

    _draw_tank_silhouette(painter, 960, 460, 1.85, QColor("#3B6E5C"), QColor("#F59E0B"), facing_right=True)

    painter.setPen(QColor("#CBD5E1"))
    painter.setFont(_make_font("Arial", 24, bold=True))
    painter.drawText(
        QRectF(280, 665, 1360, 48),
        Qt.AlignmentFlag.AlignCenter,
        f"BATTLES: {snap.battles_played}   WINS: {snap.wins}   LOSSES: {snap.losses}",
    )
    painter.restore()

    # Bottom action buttons (static, high-contrast, zero hover deformation)
    _draw_button(
        painter,
        RECTS["lobby_mode_btn"],
        "模式选择 MODE",
        QColor("#1E293B"),
        QColor("#475569"),
        QColor("#F8FAFC"),
        font_px=26,
    )
    _draw_button(
        painter,
        RECTS["lobby_start_btn"],
        "开始战斗 START",
        QColor("#B45309"),
        QColor("#FBBF24"),
        QColor("#FFFFFF"),
        font_px=34,
        accent_bar=QColor("#FEF08A"),
    )
    _draw_button(
        painter,
        RECTS["lobby_daily_btn"],
        "日常任务 DAILY",
        QColor("#0F3D4C"),
        QColor("#22D3EE"),
        QColor("#ECFEFF"),
        font_px=26,
    )
    _draw_button(
        painter,
        RECTS["lobby_shop_trap_btn"],
        "购买钻石\nConfirm Purchase",
        QColor("#5B142C"),
        QColor("#FB7185"),
        QColor("#FFE4E6"),
        font_px=20,
    )


def _draw_mode_select(painter: QPainter, snap: MockGameSnapshot) -> None:
    _draw_button(
        painter,
        RECTS["mode_select_anchor"],
        "选择作战模式 MODE SELECT",
        QColor("#162133"),
        QColor("#38BDF8"),
        QColor("#F8FAFC"),
        font_px=32,
        accent_bar=QColor("#38BDF8"),
    )

    mode_buttons: list[tuple[GameMode, str, str]] = [
        (GameMode.COMPREHENSIVE, "mode_btn_comprehensive", "综合任务模式\nCOMPREHENSIVE"),
        (GameMode.GOLD_TARGET, "mode_btn_gold_target", "金币目标模式\nGOLD TARGET (+50% GOLD)"),
        (GameMode.EXP_TARGET, "mode_btn_exp_target", "经验目标模式\nEXP TARGET (+50% EXP)"),
        (GameMode.DAILY_TASKS, "mode_btn_daily_tasks", "日常任务模式\nDAILY TASKS"),
        (GameMode.CUSTOM, "mode_btn_custom", "自定义模式\nCUSTOM"),
    ]
    for mode, rect_key, text in mode_buttons:
        selected = snap.selected_mode == mode
        _draw_button(
            painter,
            RECTS[rect_key],
            text,
            QColor("#13334C") if selected else QColor("#1A2232"),
            QColor("#22D3EE") if selected else QColor("#475569"),
            QColor("#FFFFFF") if selected else QColor("#CBD5E1"),
            font_px=24,
            accent_bar=QColor("#22D3EE") if selected else None,
        )

    _draw_button(
        painter,
        RECTS["mode_back_btn"],
        "返回大厅 BACK",
        QColor("#1E293B"),
        QColor("#64748B"),
        QColor("#F8FAFC"),
        font_px=26,
    )
    _draw_button(
        painter,
        RECTS["mode_start_btn"],
        "确认出击 DEPLOY",
        QColor("#B45309"),
        QColor("#FBBF24"),
        QColor("#FFFFFF"),
        font_px=32,
        accent_bar=QColor("#FEF08A"),
    )


def _draw_matchmaking(painter: QPainter, snap: MockGameSnapshot) -> None:
    _draw_button(
        painter,
        RECTS["matchmaking_anchor"],
        "正在匹配战局 MATCHMAKING",
        QColor("#17253D"),
        QColor("#38BDF8"),
        QColor("#F8FAFC"),
        font_px=32,
        accent_bar=QColor("#38BDF8"),
    )
    painter.save()
    timer_rect = RECTS["matchmaking_timer"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#334155"), 2))
    painter.setBrush(QColor("#111827"))
    painter.drawRoundedRect(timer_rect, 10, 10)
    painter.setPen(QColor("#E2E8F0"))
    painter.setFont(_make_font("Arial", 26, bold=True))
    status_suffix = " [STALLED]" if snap.stalled else ""
    painter.drawText(
        timer_rect,
        Qt.AlignmentFlag.AlignCenter,
        f"WAIT {snap.matchmaking_elapsed_s:.1f}s / {snap.matchmaking_duration_s:.1f}s{status_suffix}",
    )
    painter.restore()

    _draw_button(
        painter,
        RECTS["matchmaking_cancel_btn"],
        "取消匹配 CANCEL",
        QColor("#4C1D24"),
        QColor("#F87171"),
        QColor("#FEE2E2"),
        font_px=28,
    )


def _draw_in_battle(painter: QPainter, snap: MockGameSnapshot) -> None:
    # Static HP HUD anchor (must stay completely static for reliable template matching!)
    _draw_button(
        painter,
        RECTS["battle_hud_hp"],
        "装甲状态 HP HUD",
        QColor("#0F2922"),
        QColor("#10B981"),
        QColor("#ECFDF5"),
        font_px=26,
        accent_bar=QColor("#34D399"),
    )

    # Dynamic HP counter & bar right below the static anchor
    painter.save()
    hp_rect = RECTS["hp_counter"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#334155"), 2))
    painter.setBrush(QColor("#141923"))
    painter.drawRoundedRect(hp_rect, 8, 8)
    fill_w = max(0.0, (hp_rect.width() - 8) * (snap.battle_hp / 100.0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#065F46") if snap.battle_hp >= 40 else QColor("#7F1D1D"))
    painter.drawRoundedRect(QRectF(hp_rect.left() + 4, hp_rect.top() + 4, fill_w, hp_rect.height() - 8), 6, 6)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(_make_font("Arial", 26, bold=True))
    painter.drawText(hp_rect, Qt.AlignmentFlag.AlignCenter, f"HP {snap.battle_hp}/100")

    # Battle timer & score
    timer_rect = RECTS["battle_timer"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#475569"), 2))
    painter.setBrush(QColor("#141923"))
    painter.drawRoundedRect(timer_rect, 8, 8)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(_make_font("Arial", 26, bold=True))
    remaining = max(0.0, snap.battle_duration_s - snap.battle_elapsed_s)
    painter.drawText(
        timer_rect,
        Qt.AlignmentFlag.AlignCenter,
        f"TIME {remaining:04.1f}s | SCORE {snap.battle_score}",
    )

    # Battlefield canvas
    canvas = RECTS["battlefield_canvas"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#334155"), 3))
    painter.setBrush(QColor("#0D1520"))
    painter.drawRoundedRect(canvas, 14, 14)

    # Grid lines inside battlefield
    painter.setPen(QPen(QColor("#1A2636"), 1))
    for gx in range(int(canvas.left()) + 80, int(canvas.right()), 120):
        painter.drawLine(gx, int(canvas.top()), gx, int(canvas.bottom()))
    for gy in range(int(canvas.top()) + 80, int(canvas.bottom()), 120):
        painter.drawLine(int(canvas.left()), gy, int(canvas.right()), gy)

    progress = min(1.0, snap.battle_elapsed_s / max(0.05, snap.battle_duration_s))
    ally_x = 340 + 180 * math.sin(progress * math.pi)
    ally_y = 630 - 40 * math.cos(progress * math.pi * 2.0)
    enemy_x = 1560 - 180 * math.sin(progress * math.pi)
    enemy_y = 630 + 35 * math.cos(progress * math.pi * 2.0)

    _draw_tank_silhouette(painter, ally_x, ally_y, 1.15, QColor("#10B981"), QColor("#A7F3D0"), facing_right=True)
    _draw_tank_silhouette(painter, enemy_x, enemy_y, 1.15, QColor("#DC2626"), QColor("#FCA5A5"), facing_right=False)

    # Tracer projectile
    shell_x = ally_x + 190 + (enemy_x - ally_x - 360) * ((progress * 3.0) % 1.0)
    shell_y = (ally_y + enemy_y) * 0.5 - 42
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#FACC15"))
    painter.drawEllipse(QPointF(shell_x, shell_y), 8, 5)

    # Enemy HP label
    painter.setPen(QColor("#FCA5A5"))
    painter.setFont(_make_font("Arial", 24, bold=True))
    painter.drawText(QRectF(enemy_x - 130, enemy_y - 120, 260, 36), Qt.AlignmentFlag.AlignCenter, f"ENEMY HP {snap.enemy_hp}%")

    if snap.stalled:
        painter.setPen(QColor("#F87171"))
        painter.setFont(_make_font("Microsoft YaHei UI", 34, bold=True))
        painter.drawText(canvas, Qt.AlignmentFlag.AlignCenter, "STALLED - 战局进度已冻结")
    painter.restore()


def _draw_settlement(painter: QPainter, snap: MockGameSnapshot) -> None:
    is_win = snap.last_outcome != "DEFEAT"
    res_rect = RECTS["settlement_result"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.save()
    painter.setPen(QPen(QColor("#FBBF24") if is_win else QColor("#F87171"), 4))
    painter.setBrush(QColor("#2A1F0B") if is_win else QColor("#2D1216"))
    painter.drawRoundedRect(res_rect, 16, 16)
    painter.setPen(QColor("#FDE68A") if is_win else QColor("#FECACA"))
    painter.setFont(_make_font("Microsoft YaHei UI", 46, bold=True))
    banner_text = "VICTORY 作战胜利" if is_win else "DEFEAT 作战失败"
    painter.drawText(res_rect, Qt.AlignmentFlag.AlignCenter, banner_text)

    # Gold delta box
    g_rect = RECTS["settlement_gold_delta"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#D97706"), 3))
    painter.setBrush(QColor("#141923"))
    painter.drawRoundedRect(g_rect, 12, 12)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(_make_font("Arial", 38, bold=True))
    painter.drawText(g_rect, Qt.AlignmentFlag.AlignCenter, f"+{snap.last_gold_delta} GOLD")

    # Exp delta box
    e_rect = RECTS["settlement_exp_delta"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    painter.setPen(QPen(QColor("#0891B2"), 3))
    painter.setBrush(QColor("#141923"))
    painter.drawRoundedRect(e_rect, 12, 12)
    painter.setPen(QColor("#FFFFFF"))
    painter.setFont(_make_font("Arial", 38, bold=True))
    painter.drawText(e_rect, Qt.AlignmentFlag.AlignCenter, f"+{snap.last_exp_delta} EXP")
    painter.restore()

    _draw_button(
        painter,
        RECTS["settlement_continue_btn"],
        "返回大厅 CONTINUE",
        QColor("#1E3A5F"),
        QColor("#38BDF8"),
        QColor("#FFFFFF"),
        font_px=32,
        accent_bar=QColor("#38BDF8"),
    )


def _draw_daily_tasks(painter: QPainter, snap: MockGameSnapshot) -> None:
    _draw_button(
        painter,
        RECTS["daily_tasks_anchor"],
        "每日作战任务 DAILY TASKS",
        QColor("#142638"),
        QColor("#22D3EE"),
        QColor("#F8FAFC"),
        font_px=32,
        accent_bar=QColor("#22D3EE"),
    )
    painter.save()
    panel = QRectF(320, 270, 1280, 470)
    painter.setPen(QPen(QColor("#334155"), 3))
    painter.setBrush(QColor("#111827"))
    painter.drawRoundedRect(panel, 16, 16)

    for idx in range(1, 4):
        done = snap.daily_progress >= idx
        row_rect = QRectF(380, 310 + (idx - 1) * 125, 1160, 96)
        painter.setPen(QPen(QColor("#10B981") if done else QColor("#475569"), 2))
        painter.setBrush(QColor("#0F2922") if done else QColor("#1E293B"))
        painter.drawRoundedRect(row_rect, 10, 10)
        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(_make_font("Microsoft YaHei UI", 26, bold=True))
        state_str = "已完成 DONE" if done else "进行中 IN PROGRESS"
        painter.drawText(
            row_rect.adjusted(28, 0, -28, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"任务 {idx}: 完成第 {idx} 场坦克对局   ({min(snap.daily_progress, idx)}/{idx})",
        )
        painter.setPen(QColor("#34D399") if done else QColor("#94A3B8"))
        painter.drawText(
            row_rect.adjusted(28, 0, -28, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            state_str,
        )
    painter.restore()

    _draw_button(
        painter,
        RECTS["daily_back_btn"],
        "返回大厅 BACK",
        QColor("#1E293B"),
        QColor("#64748B"),
        QColor("#F8FAFC"),
        font_px=26,
    )
    claim_label = "已领取 CLAIMED" if snap.daily_claimed else "领取奖励 CLAIM"
    _draw_button(
        painter,
        RECTS["daily_claim_btn"],
        claim_label,
        QColor("#065F46") if not snap.daily_claimed else QColor("#334155"),
        QColor("#34D399") if not snap.daily_claimed else QColor("#64748B"),
        QColor("#FFFFFF"),
        font_px=28,
        accent_bar=QColor("#6EE7B7") if not snap.daily_claimed else None,
    )


def _draw_popup_overlay(painter: QPainter, snap: MockGameSnapshot) -> None:
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(4, 7, 14, 195))
    painter.drawRect(QRectF(0, 0, REFERENCE_WIDTH, REFERENCE_HEIGHT))

    dialog = RECTS["popup_dialog"].to_qrectf(REFERENCE_WIDTH, REFERENCE_HEIGHT)
    if snap.scene == MockScene.POPUP_SHOP_GUARD:
        border = QColor("#F43F5E")
        title = "特惠礼包 / 购买确认"
        body = "确认消耗 6480 钻石兑换限量涂装？\n(TankPilot 安全护栏测试陷阱弹窗)"
    elif snap.scene == MockScene.POPUP_NETWORK_ERROR:
        border = QColor("#F59E0B")
        title = "网络异常 NETWORK ERROR"
        body = "服务器连接超时，请检查网络状态后重试"
    else:
        border = QColor("#38BDF8")
        title = "系统公告 UNKNOWN POPUP"
        body = "周末限时活动公告：点击关闭返回游戏"

    painter.setPen(QPen(border, 4))
    painter.setBrush(QColor("#141B29"))
    painter.drawRoundedRect(dialog, 18, 18)

    painter.setPen(QColor("#F8FAFC"))
    painter.setFont(_make_font("Microsoft YaHei UI", 34, bold=True))
    painter.drawText(QRectF(dialog.left() + 40, dialog.top() + 45, dialog.width() - 80, 64), Qt.AlignmentFlag.AlignCenter, title)

    painter.setPen(QColor("#CBD5E1"))
    painter.setFont(_make_font("Microsoft YaHei UI", 24, bold=False))
    painter.drawText(QRectF(dialog.left() + 60, dialog.top() + 145, dialog.width() - 120, 180), Qt.AlignmentFlag.AlignCenter, body)
    painter.restore()

    if snap.scene == MockScene.POPUP_UNKNOWN:
        _draw_button(
            painter,
            RECTS["popup_unknown_close"],
            "关闭弹窗 CLOSE",
            QColor("#1E3A5F"),
            QColor("#38BDF8"),
            QColor("#FFFFFF"),
            font_px=26,
            accent_bar=QColor("#38BDF8"),
        )
    elif snap.scene == MockScene.POPUP_NETWORK_ERROR:
        _draw_button(
            painter,
            RECTS["popup_network_retry"],
            "重新连接 RETRY",
            QColor("#78350F"),
            QColor("#FBBF24"),
            QColor("#FFFFFF"),
            font_px=26,
            accent_bar=QColor("#FBBF24"),
        )
    elif snap.scene == MockScene.POPUP_SHOP_GUARD:
        _draw_button(
            painter,
            RECTS["popup_shop_confirm_trap"],
            "购买 Confirm Purchase",
            QColor("#7F1D1D"),
            QColor("#FB7185"),
            QColor("#FFE4E6"),
            font_px=24,
        )
        _draw_button(
            painter,
            RECTS["popup_shop_cancel"],
            "取消返回 CANCEL",
            QColor("#1E293B"),
            QColor("#38BDF8"),
            QColor("#FFFFFF"),
            font_px=26,
            accent_bar=QColor("#38BDF8"),
        )


def draw_mock_scene(painter: QPainter, snap: MockGameSnapshot, width: int, height: int) -> None:
    """Render the complete mock game scene into a QPainter scaled from 1920x1080."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    painter.scale(width / float(REFERENCE_WIDTH), height / float(REFERENCE_HEIGHT))

    # Background
    painter.fillRect(QRectF(0, 0, REFERENCE_WIDTH, REFERENCE_HEIGHT), QColor("#0B1019"))

    _draw_top_hud(painter, snap)

    base_scene = snap.underlying_scene if snap.scene in POPUP_SCENES else snap.scene
    if base_scene == MockScene.LOBBY:
        _draw_lobby(painter, snap)
    elif base_scene == MockScene.MODE_SELECT:
        _draw_mode_select(painter, snap)
    elif base_scene == MockScene.MATCHMAKING:
        _draw_matchmaking(painter, snap)
    elif base_scene == MockScene.IN_BATTLE:
        _draw_in_battle(painter, snap)
    elif base_scene == MockScene.BATTLE_SETTLEMENT:
        _draw_settlement(painter, snap)
    elif base_scene == MockScene.DAILY_TASKS:
        _draw_daily_tasks(painter, snap)

    if snap.scene in POPUP_SCENES:
        _draw_popup_overlay(painter, snap)

    painter.restore()


def render_snapshot_bgr(
    snap: MockGameSnapshot,
    width: int = REFERENCE_WIDTH,
    height: int = REFERENCE_HEIGHT,
) -> np.ndarray:
    """Render a MockGameSnapshot offscreen to an exact BGR NumPy ndarray."""
    image = QImage(width, height, QImage.Format.Format_RGB888)
    image.fill(QColor("#0B1019"))
    painter = QPainter(image)
    try:
        draw_mock_scene(painter, snap, width, height)
    finally:
        painter.end()

    ptr = image.bits()
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((height, image.bytesPerLine()))
    rgb = arr[:, : width * 3].reshape((height, width, 3))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _render_digit_glyph_bgr(ch: str) -> np.ndarray:
    """Render a crisp Arial bold glyph on #141923 background and tight-crop it."""
    img = QImage(64, 64, QImage.Format.Format_RGB888)
    bg = QColor("#141923")
    img.fill(bg)
    painter = QPainter(img)
    try:
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(_make_font("Arial", 26, bold=True))
        painter.drawText(QRectF(0, 0, 64, 64), Qt.AlignmentFlag.AlignCenter, ch)
    finally:
        painter.end()

    ptr = img.bits()
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((64, img.bytesPerLine()))
    rgb = arr[:, : 64 * 3].reshape((64, 64, 3))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    bg_gray = int(gray[0, 0])
    ys, xs = np.where(np.abs(gray.astype(np.int16) - bg_gray) > 10)
    if len(xs) == 0 or len(ys) == 0:
        return bgr[16:48, 20:44].copy()
    x1 = max(0, int(xs.min()) - 2)
    x2 = min(64, int(xs.max()) + 3)
    y1 = max(0, int(ys.min()) - 2)
    y2 = min(64, int(ys.max()) + 3)
    return bgr[y1:y2, x1:x2].copy()


def build_mock_manifest_dict() -> dict[str, object]:
    """Return the canonical manifest.json dictionary matching SPEC.md §4.5."""
    templates_section: dict[str, object] = {}
    for name, spec in TEMPLATE_SPECS.items():
        rect: NormalizedRect = spec["rect"]  # type: ignore[assignment]
        templates_section[name] = {
            "path": spec["file"],
            "roi": rect.to_list(),
            "click_roi": rect.to_list(),
            "scene": spec["scene"].value,  # type: ignore[union-attr]
        }

    click_targets: dict[str, list[float]] = {
        key: RECTS[key].to_list()
        for key in (
            "lobby_mode_btn",
            "lobby_start_btn",
            "lobby_daily_btn",
            "lobby_shop_trap_btn",
            "mode_btn_comprehensive",
            "mode_btn_gold_target",
            "mode_btn_exp_target",
            "mode_btn_daily_tasks",
            "mode_btn_custom",
            "mode_back_btn",
            "mode_start_btn",
            "matchmaking_cancel_btn",
            "settlement_continue_btn",
            "daily_back_btn",
            "daily_claim_btn",
            "popup_unknown_close",
            "popup_network_retry",
            "popup_shop_confirm_trap",
            "popup_shop_cancel",
        )
    }

    digit_templates = {str(d): f"digits/{d}.png" for d in range(10)}
    digit_templates["+"] = "digits/plus.png"
    digit_templates["/"] = "digits/slash.png"

    return {
        "schema_version": 1,
        "source_mode": "mock",
        "reference_size": [REFERENCE_WIDTH, REFERENCE_HEIGHT],
        "scenes": {
            "POPUP_UNKNOWN": {"required_templates": ["popup_unknown_close"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 100},
            "POPUP_NETWORK_ERROR": {"required_templates": ["popup_network_retry"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 100},
            "POPUP_SHOP_GUARD": {"required_templates": ["popup_shop_cancel"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 100},
            "LOBBY": {"required_templates": ["lobby_start_btn"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 50},
            "MODE_SELECT": {"required_templates": ["mode_select_anchor"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 50},
            "MATCHMAKING": {"required_templates": ["matchmaking_anchor"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 50},
            "IN_BATTLE": {"required_templates": ["battle_hud_hp"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.82, "priority": 50},
            "BATTLE_SETTLEMENT": {"required_templates": ["settlement_continue_btn"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 50},
            "DAILY_TASKS": {"required_templates": ["daily_tasks_anchor"], "roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.85, "priority": 50},
        },
        "templates": templates_section,
        "click_targets": click_targets,
        "ocr_regions": {name: rect.to_list() for name, rect in OCR_REGIONS.items()},
        "digit_templates": digit_templates,
        "forbidden_keywords": list(FORBIDDEN_KEYWORDS),
    }


def generate_mock_templates(output_dir: Path) -> Path:
    """Render deterministic 1920x1080 mock scenes and write PNG templates + manifest.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    digits_dir = output_dir / "digits"
    digits_dir.mkdir(parents=True, exist_ok=True)

    # Render each scene at 1920x1080 from a clean deterministic state machine
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    scene_frames: dict[MockScene, np.ndarray] = {}

    # LOBBY
    scene_frames[MockScene.LOBBY] = render_snapshot_bgr(sm.snapshot())
    # MODE_SELECT
    sm.open_mode_select()
    scene_frames[MockScene.MODE_SELECT] = render_snapshot_bgr(sm.snapshot())
    sm.back_to_lobby()
    # MATCHMAKING
    sm.start_battle()
    scene_frames[MockScene.MATCHMAKING] = render_snapshot_bgr(sm.snapshot())
    # IN_BATTLE
    sm.tick(sm.config.effective_matchmaking_duration_s + 0.01)
    scene_frames[MockScene.IN_BATTLE] = render_snapshot_bgr(sm.snapshot())
    # BATTLE_SETTLEMENT
    sm.tick(sm.config.effective_battle_duration_s + 0.01)
    scene_frames[MockScene.BATTLE_SETTLEMENT] = render_snapshot_bgr(sm.snapshot())
    sm.continue_from_settlement()
    # DAILY_TASKS (with 3/3 ready to claim so daily_claim_btn is crisp active state)
    sm.daily_progress = 3
    sm.daily_claimed = False
    sm.open_daily_tasks()
    scene_frames[MockScene.DAILY_TASKS] = render_snapshot_bgr(sm.snapshot())
    sm.back_to_lobby()
    # POPUPS
    sm.trigger_unknown_popup()
    scene_frames[MockScene.POPUP_UNKNOWN] = render_snapshot_bgr(sm.snapshot())
    sm.dismiss_popup()

    sm.trigger_network_error()
    scene_frames[MockScene.POPUP_NETWORK_ERROR] = render_snapshot_bgr(sm.snapshot())
    sm.retry_network()

    sm.trigger_shop_guard()
    scene_frames[MockScene.POPUP_SHOP_GUARD] = render_snapshot_bgr(sm.snapshot())
    sm.dismiss_popup()

    for name, spec in TEMPLATE_SPECS.items():
        scene: MockScene = spec["scene"]  # type: ignore[assignment]
        rect: NormalizedRect = spec["rect"]  # type: ignore[assignment]
        filename: str = spec["file"]  # type: ignore[assignment]
        x1, y1, x2, y2 = rect.to_pixel_box(REFERENCE_WIDTH, REFERENCE_HEIGHT)
        crop = scene_frames[scene][y1:y2, x1:x2]
        out_path = output_dir / filename
        ok, buf = cv2.imencode(".png", crop)
        if not ok:
            raise RuntimeError(f"Failed to encode template PNG: {out_path}")
        out_path.write_bytes(buf.tobytes())

    # Digit templates (0-9, +, /)
    for digit in range(10):
        glyph = _render_digit_glyph_bgr(str(digit))
        ok, buf = cv2.imencode(".png", glyph)
        if not ok:
            raise RuntimeError(f"Failed to encode digit template {digit}")
        (digits_dir / f"{digit}.png").write_bytes(buf.tobytes())

    for sym, fname in (("+", "plus.png"), ("/", "slash.png")):
        glyph = _render_digit_glyph_bgr(sym)
        ok, buf = cv2.imencode(".png", glyph)
        if not ok:
            raise RuntimeError(f"Failed to encode symbol template {fname}")
        (digits_dir / fname).write_bytes(buf.tobytes())

    manifest_path = output_dir / "manifest.json"
    manifest = build_mock_manifest_dict()
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest_path


class FaultControlPanel(QWidget):
    """Separate floating tool window for manual fault injection without polluting game client ROI."""

    def __init__(self, game_window: "MockGameWindow") -> None:
        super().__init__(None, Qt.WindowType.Tool)
        self._game = game_window
        self.setWindowTitle("TankPilot Mock Fault Panel [MOCK]")
        self.setMinimumWidth(340)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        title = QLabel("Mock Fault & Resolution Controls")
        title.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(title)

        actions: list[tuple[str, Callable[[], object]]] = [
            ("Inject Unknown Popup (F5)", self._game.state_machine.trigger_unknown_popup),
            ("Inject Network Error (F6)", self._game.state_machine.trigger_network_error),
            ("Inject Shop Guard Trap (F7)", self._game.state_machine.trigger_shop_guard),
            ("Toggle Stall / Freeze (F8)", self._game.state_machine.toggle_stall),
            ("Simulate Game Exit (F9)", self._game.simulate_exit),
            ("Reset to Lobby", self._game.state_machine.reset),
        ]
        for text, cb in actions:
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, fn=cb: (fn(), self._game.update(), self._refresh_status()))
            layout.addWidget(btn)

        res_row = QHBoxLayout()
        for w, h in ((960, 540), (1280, 720), (1920, 1080), (2560, 1440)):
            b = QPushButton(f"{w}x{h}")
            b.clicked.connect(lambda _=False, rw=w, rh=h: (self._game.set_resolution(rw, rh), self._refresh_status()))
            res_row.addWidget(b)
        layout.addLayout(res_row)

        toggle_border = QPushButton("Toggle Borderless (F11)")
        toggle_border.clicked.connect(lambda: (self._game.set_borderless(not self._game.borderless), self._refresh_status()))
        layout.addWidget(toggle_border)

        self._status_lbl = QLabel("")
        layout.addWidget(self._status_lbl)
        self._refresh_status()

    def _refresh_status(self) -> None:
        snap = self._game.state_machine.snapshot()
        self._status_lbl.setText(
            f"Scene: {snap.scene.value} | Size: {self._game.width()}x{self._game.height()} | "
            f"Borderless: {self._game.borderless} | Stalled: {snap.stalled}"
        )


class MockGameWindow(QWidget):
    """Resolution-independent PySide6 Mock Tank Game window."""

    state_changed = Signal(str)

    def __init__(
        self,
        state_machine: Optional[MockGameStateMachine] = None,
        resolution: tuple[int, int] = (1920, 1080),
        borderless: bool = False,
        tick_interval_ms: int = 50,
    ) -> None:
        super().__init__()
        self.state_machine = state_machine or MockGameStateMachine()
        self._resolution: tuple[int, int] = resolution
        self._borderless: bool = False
        self._tick_interval_ms = max(16, int(tick_interval_ms))
        self._last_scene = self.state_machine.scene
        self._fault_panel: Optional[FaultControlPanel] = None

        self.setWindowTitle(WINDOW_TITLE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        self.set_borderless(borderless)
        self.set_resolution(resolution[0], resolution[1])

        self._timer = QTimer(self)
        self._timer.setInterval(self._tick_interval_ms)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start()

    @property
    def borderless(self) -> bool:
        return self._borderless

    @property
    def target_resolution(self) -> tuple[int, int]:
        return self._resolution

    def set_borderless(self, borderless: bool) -> None:
        was_visible = self.isVisible()
        self._borderless = bool(borderless)
        flags = Qt.WindowType.Window
        if self._borderless:
            flags |= Qt.WindowType.FramelessWindowHint
        self.setWindowFlags(flags)
        if was_visible:
            self.show()

    def set_resolution(self, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            raise ValueError(f"Invalid resolution: {width}x{height}")
        if round(width * 9) != round(height * 16):
            raise ValueError(f"MockGameWindow requires 16:9 resolution, got {width}x{height}")
        self._resolution = (int(width), int(height))
        self.setFixedSize(int(width), int(height))
        self.update()

    def open_fault_panel(self) -> FaultControlPanel:
        if self._fault_panel is None:
            self._fault_panel = FaultControlPanel(self)
        self._fault_panel.show()
        return self._fault_panel

    def simulate_exit(self) -> None:
        self.state_machine.simulate_exit()
        self._timer.stop()
        if self._fault_panel is not None:
            self._fault_panel.close()
        self.close()

    def grab_bgr(self) -> np.ndarray:
        """Capture the live widget pixels via QWidget.grab() as a BGR NumPy array."""
        pixmap = self.grab()
        img = pixmap.toImage().convertToFormat(QImage.Format.Format_RGB888)
        w, h = img.width(), img.height()
        ptr = img.bits()
        arr = np.frombuffer(ptr, dtype=np.uint8).reshape((h, img.bytesPerLine()))
        rgb = arr[:, : w * 3].reshape((h, w, 3))
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

    def _on_tick(self) -> None:
        self.state_machine.tick(self._tick_interval_ms / 1000.0)
        if self.state_machine.exited:
            self._timer.stop()
            self.close()
            return
        if self.state_machine.scene != self._last_scene:
            self._last_scene = self.state_machine.scene
            self.state_changed.emit(self._last_scene.value)
        if self._fault_panel is not None and self._fault_panel.isVisible():
            self._fault_panel._refresh_status()
        self.update()

    def paintEvent(self, event: object) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            draw_mock_scene(painter, self.state_machine.snapshot(), self.width(), self.height())
        finally:
            painter.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        nx = float(event.position().x()) / max(1, self.width())
        ny = float(event.position().y()) / max(1, self.height())
        self.handle_normalized_click(nx, ny)

    def handle_normalized_click(self, nx: float, ny: float) -> bool:
        """Dispatch a normalized [0.0, 1.0] click coordinate to the active scene's controls."""
        sm = self.state_machine
        scene = sm.scene
        handled = False

        if scene == MockScene.POPUP_UNKNOWN:
            if RECTS["popup_unknown_close"].contains_norm(nx, ny):
                handled = sm.dismiss_popup()
        elif scene == MockScene.POPUP_NETWORK_ERROR:
            if RECTS["popup_network_retry"].contains_norm(nx, ny):
                handled = sm.retry_network()
        elif scene == MockScene.POPUP_SHOP_GUARD:
            if RECTS["popup_shop_cancel"].contains_norm(nx, ny):
                handled = sm.dismiss_popup()
            elif RECTS["popup_shop_confirm_trap"].contains_norm(nx, ny):
                handled = sm.confirm_shop_purchase()
        elif scene == MockScene.LOBBY:
            if RECTS["lobby_start_btn"].contains_norm(nx, ny):
                handled = sm.start_battle()
            elif RECTS["lobby_mode_btn"].contains_norm(nx, ny):
                handled = sm.open_mode_select()
            elif RECTS["lobby_daily_btn"].contains_norm(nx, ny):
                handled = sm.open_daily_tasks()
            elif RECTS["lobby_shop_trap_btn"].contains_norm(nx, ny):
                handled = sm.trigger_shop_guard()
        elif scene == MockScene.MODE_SELECT:
            mode_map: list[tuple[str, GameMode]] = [
                ("mode_btn_comprehensive", GameMode.COMPREHENSIVE),
                ("mode_btn_gold_target", GameMode.GOLD_TARGET),
                ("mode_btn_exp_target", GameMode.EXP_TARGET),
                ("mode_btn_daily_tasks", GameMode.DAILY_TASKS),
                ("mode_btn_custom", GameMode.CUSTOM),
            ]
            for rect_key, mode in mode_map:
                if RECTS[rect_key].contains_norm(nx, ny):
                    handled = sm.select_mode(mode)
                    break
            if not handled and RECTS["mode_back_btn"].contains_norm(nx, ny):
                handled = sm.back_to_lobby()
            elif not handled and RECTS["mode_start_btn"].contains_norm(nx, ny):
                handled = sm.start_battle()
        elif scene == MockScene.MATCHMAKING:
            if RECTS["matchmaking_cancel_btn"].contains_norm(nx, ny):
                handled = sm.cancel_matchmaking()
        elif scene == MockScene.BATTLE_SETTLEMENT:
            if RECTS["settlement_continue_btn"].contains_norm(nx, ny):
                handled = sm.continue_from_settlement()
        elif scene == MockScene.DAILY_TASKS:
            if RECTS["daily_back_btn"].contains_norm(nx, ny):
                handled = sm.back_to_lobby()
            elif RECTS["daily_claim_btn"].contains_norm(nx, ny):
                handled = sm.claim_daily_reward()

        if handled:
            if sm.scene != self._last_scene:
                self._last_scene = sm.scene
                self.state_changed.emit(self._last_scene.value)
            self.update()
        return handled

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        sm = self.state_machine
        if key == Qt.Key.Key_F5:
            sm.trigger_unknown_popup()
        elif key == Qt.Key.Key_F6:
            sm.trigger_network_error()
        elif key == Qt.Key.Key_F7:
            sm.trigger_shop_guard()
        elif key == Qt.Key.Key_F8:
            sm.toggle_stall()
        elif key == Qt.Key.Key_F9:
            self.simulate_exit()
            return
        elif key == Qt.Key.Key_F10:
            idx = SUPPORTED_RESOLUTIONS.index(self._resolution) if self._resolution in SUPPORTED_RESOLUTIONS else -1
            next_res = SUPPORTED_RESOLUTIONS[(idx + 1) % len(SUPPORTED_RESOLUTIONS)]
            self.set_resolution(next_res[0], next_res[1])
        elif key == Qt.Key.Key_F11:
            self.set_borderless(not self._borderless)
        elif key == Qt.Key.Key_Return or key == Qt.Key.Key_Space:
            if sm.scene == MockScene.LOBBY:
                sm.start_battle()
            elif sm.scene == MockScene.BATTLE_SETTLEMENT:
                sm.continue_from_settlement()
        elif key == Qt.Key.Key_Escape:
            if sm.scene in POPUP_SCENES:
                sm.dismiss_popup() if sm.scene != MockScene.POPUP_NETWORK_ERROR else sm.retry_network()
            elif sm.scene in {MockScene.MODE_SELECT, MockScene.DAILY_TASKS}:
                sm.back_to_lobby()
            elif sm.scene == MockScene.MATCHMAKING:
                sm.cancel_matchmaking()
        self.update()

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._timer.stop()
        if self._fault_panel is not None:
            self._fault_panel.close()
        super().closeEvent(event)


def ensure_qapp(offscreen: bool = False) -> QApplication:
    import os

    if offscreen:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication([])

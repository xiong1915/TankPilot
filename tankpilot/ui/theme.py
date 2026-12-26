"""Linear / Raycast modern minimal design tokens & high-DPI QSS generator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QWidget

from tankpilot.core.paths import get_bundle_root

ThemeMode = Literal["dark", "light"]

FONT_FAMILY = '"Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif'
MONO_FONT_FAMILY = '"Cascadia Mono", "Consolas", "Microsoft YaHei UI", monospace'


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    mode: ThemeMode
    bg_app: str
    bg_sidebar: str
    bg_surface: str
    bg_elevated: str
    bg_input: str
    bg_hover: str
    bg_selected: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    accent_cyan: str
    success: str
    success_bg: str
    success_border: str
    warning: str
    warning_bg: str
    warning_border: str
    danger: str
    danger_hover: str
    danger_bg: str
    danger_border: str
    info: str
    info_bg: str
    info_border: str
    scrollbar_handle: str
    scrollbar_hover: str


DARK_TOKENS = ThemeTokens(
    mode="dark",
    bg_app="#0D0F14",
    bg_sidebar="#10131A",
    bg_surface="#14171F",
    bg_elevated="#1A1E29",
    bg_input="#0B0D12",
    bg_hover="#1E2330",
    bg_selected="#232942",
    border="#232838",
    border_strong="#32394E",
    text_primary="#F1F5F9",
    text_secondary="#94A3B8",
    text_muted="#64748B",
    accent="#5E6AD2",
    accent_hover="#6E7AE2",
    accent_soft="rgba(94, 106, 210, 0.16)",
    accent_text="#A5B4FC",
    accent_cyan="#38BDF8",
    success="#10B981",
    success_bg="#0F2922",
    success_border="#1B4D3E",
    warning="#F59E0B",
    warning_bg="#2A200E",
    warning_border="#594013",
    danger="#EF4444",
    danger_hover="#DC2626",
    danger_bg="#2C1317",
    danger_border="#5E2027",
    info="#38BDF8",
    info_bg="#0E2333",
    info_border="#1B4463",
    scrollbar_handle="#2C3347",
    scrollbar_hover="#3E4763",
)

LIGHT_TOKENS = ThemeTokens(
    mode="light",
    bg_app="#F8FAFC",
    bg_sidebar="#F1F5F9",
    bg_surface="#FFFFFF",
    bg_elevated="#F8FAFC",
    bg_input="#FFFFFF",
    bg_hover="#E2E8F0",
    bg_selected="#E0E7FF",
    border="#E2E8F0",
    border_strong="#CBD5E1",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    accent="#5E6AD2",
    accent_hover="#4F46E5",
    accent_soft="rgba(94, 106, 210, 0.12)",
    accent_text="#4338CA",
    accent_cyan="#0284C7",
    success="#059669",
    success_bg="#ECFDF5",
    success_border="#A7F3D0",
    warning="#D97706",
    warning_bg="#FFFBEB",
    warning_border="#FDE68A",
    danger="#DC2626",
    danger_hover="#B91C1C",
    danger_bg="#FEF2F2",
    danger_border="#FECACA",
    info="#0284C7",
    info_bg="#F0F9FF",
    info_border="#BAE6FD",
    scrollbar_handle="#CBD5E1",
    scrollbar_hover="#94A3B8",
)


def normalize_theme_mode(theme_mode: str) -> ThemeMode:
    return "light" if str(theme_mode).strip().lower() == "light" else "dark"


def get_tokens(theme_mode: str = "dark") -> ThemeTokens:
    return LIGHT_TOKENS if normalize_theme_mode(theme_mode) == "light" else DARK_TOKENS


def tabular_font(point_size: int = 13, *, bold: bool = False, monospace: bool = False) -> QFont:
    font = QFont("Cascadia Mono" if monospace else "Microsoft YaHei UI", point_size)
    font.setStyleHint(QFont.StyleHint.Monospace if monospace else QFont.StyleHint.SansSerif)
    font.setFixedPitch(monospace)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def resolve_app_icon_path() -> Path | None:
    root = get_bundle_root() / "assets" / "icons"
    for candidate in (root / "tankpilot.ico", root / "tankpilot.svg"):
        if candidate.is_file():
            return candidate
    return None


def load_app_icon() -> QIcon:
    path = resolve_app_icon_path()
    if path is None:
        return QIcon()
    return QIcon(str(path))


def build_stylesheet(theme_mode: str = "dark") -> str:
    t = get_tokens(theme_mode)
    return f"""
QMainWindow, QDialog, QWidget#RootWidget, QWidget#DialogRoot {{
    background-color: {t.bg_app};
    color: {t.text_primary};
    font-family: {FONT_FAMILY};
    font-size: 13px;
}}

QStackedWidget, QStackedWidget > QWidget {{
    background-color: {t.bg_app};
}}

QFrame#Card QStackedWidget, QFrame#Card QStackedWidget > QWidget,
QFrame#ElevatedCard QStackedWidget, QFrame#ElevatedCard QStackedWidget > QWidget {{
    background-color: transparent;
}}

QScrollArea {{
    border: none;
    background-color: {t.bg_app};
}}

QScrollArea > QWidget > QWidget {{
    background-color: {t.bg_app};
}}

QTabWidget > QStackedWidget, QTabWidget > QStackedWidget > QWidget {{
    background-color: {t.bg_surface};
}}

QWidget {{
    color: {t.text_primary};
    font-family: {FONT_FAMILY};
}}

QFrame#Sidebar {{
    background-color: {t.bg_sidebar};
    border-right: 1px solid {t.border};
}}

QFrame#TopBar {{
    background-color: {t.bg_surface};
    border-bottom: 1px solid {t.border};
}}

QFrame#Card, QFrame#MetricStatCard, QFrame#EmptyStateWidget {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border};
    border-radius: 10px;
}}

QFrame#ElevatedCard {{
    background-color: {t.bg_elevated};
    border: 1px solid {t.border};
    border-radius: 10px;
}}

QLabel {{
    background-color: transparent;
    border: none;
}}

QLabel#AppBrandTitle {{
    font-size: 15px;
    font-weight: 700;
    color: {t.text_primary};
}}

QLabel#AppBrandSubtitle {{
    font-size: 11px;
    color: {t.text_muted};
}}

QLabel#PageTitle {{
    font-size: 16px;
    font-weight: 600;
    color: {t.text_primary};
}}

QLabel#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: {t.text_primary};
}}

QLabel#CardTitle {{
    font-size: 13px;
    font-weight: 600;
    color: {t.text_primary};
}}

QLabel#MutedLabel {{
    font-size: 12px;
    color: {t.text_secondary};
}}

QLabel#SubtleLabel {{
    font-size: 11px;
    color: {t.text_muted};
}}

QLabel#MetricValue {{
    font-family: {MONO_FONT_FAMILY};
    font-size: 22px;
    font-weight: 700;
    color: {t.text_primary};
}}

QLabel#MonoLabel {{
    font-family: {MONO_FONT_FAMILY};
    font-size: 12px;
    color: {t.text_secondary};
}}

QPushButton {{
    background-color: {t.bg_elevated};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: 7px;
    padding: 6px 14px;
    font-weight: 500;
    min-height: 18px;
}}

QPushButton:hover {{
    background-color: {t.bg_hover};
    border-color: {t.accent};
}}

QPushButton:pressed {{
    background-color: {t.bg_selected};
}}

QPushButton:disabled {{
    background-color: {t.bg_surface};
    color: {t.text_muted};
    border-color: {t.border};
}}

QPushButton#PrimaryButton {{
    background-color: {t.accent};
    color: #FFFFFF;
    border: 1px solid {t.accent};
    font-weight: 600;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {t.accent_hover};
    border-color: {t.accent_hover};
}}

QPushButton#PrimaryButton:disabled {{
    background-color: {t.bg_elevated};
    color: {t.text_muted};
    border-color: {t.border};
}}

QPushButton#DangerButton {{
    background-color: {t.danger};
    color: #FFFFFF;
    border: 1px solid {t.danger};
    font-weight: 600;
}}

QPushButton#DangerButton:hover {{
    background-color: {t.danger_hover};
    border-color: {t.danger_hover};
}}

QPushButton#DangerOutlineButton {{
    background-color: {t.danger_bg};
    color: {t.danger};
    border: 1px solid {t.danger_border};
    font-weight: 600;
}}

QPushButton#DangerOutlineButton:hover {{
    background-color: {t.danger};
    color: #FFFFFF;
}}

QPushButton#GhostButton {{
    background-color: transparent;
    color: {t.text_secondary};
    border: 1px solid transparent;
    padding: 5px 10px;
}}

QPushButton#GhostButton:hover {{
    background-color: {t.bg_hover};
    color: {t.text_primary};
}}

QPushButton#QuickChipButton {{
    background-color: {t.bg_elevated};
    color: {t.text_secondary};
    border: 1px solid {t.border_strong};
    border-radius: 13px;
    padding: 4px 11px;
    font-size: 12px;
    font-weight: 500;
    min-height: 16px;
}}

QPushButton#QuickChipButton:hover {{
    background-color: {t.bg_hover};
    color: {t.text_primary};
    border-color: {t.accent};
}}

QPushButton#NavButton {{
    background-color: transparent;
    color: {t.text_secondary};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 8px 12px;
    text-align: left;
    font-size: 13px;
    font-weight: 500;
}}

QPushButton#NavButton:hover {{
    background-color: {t.bg_hover};
    color: {t.text_primary};
}}

QPushButton#NavButton[active="true"] {{
    background-color: {t.bg_selected};
    color: {t.text_primary};
    border: 1px solid {t.accent};
    font-weight: 600;
}}

QPushButton#PrimaryNavButton {{
    background-color: transparent;
    color: {t.text_secondary};
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 9px 12px;
    text-align: left;
    font-size: 13px;
    font-weight: 600;
}}

QPushButton#PrimaryNavButton:hover {{
    background-color: {t.bg_hover};
    color: {t.text_primary};
}}

QPushButton#PrimaryNavButton[active="true"] {{
    background-color: {t.bg_selected};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-left: 3px solid {t.accent};
}}

QPushButton#MoreToggleButton {{
    background-color: transparent;
    color: {t.text_muted};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 6px 10px;
    text-align: left;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#MoreToggleButton:hover {{
    background-color: {t.bg_hover};
    color: {t.text_primary};
}}

QPushButton#NavSubButton {{
    background-color: transparent;
    color: {t.text_secondary};
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 6px 12px 6px 18px;
    text-align: left;
    font-size: 12px;
    font-weight: 500;
}}

QPushButton#NavSubButton:hover {{
    background-color: {t.bg_hover};
    color: {t.text_primary};
}}

QPushButton#NavSubButton[active="true"] {{
    background-color: {t.bg_selected};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-left: 3px solid {t.accent};
    font-weight: 600;
}}

QFrame#SidebarDivider {{
    background-color: {t.border};
    border: none;
    max-height: 1px;
    min-height: 1px;
    margin: 4px 2px;
}}

/* CollapsibleSection */
QFrame#CollapsibleSection {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border};
    border-radius: 10px;
}}

QPushButton#CollapsibleToggle {{
    background-color: transparent;
    color: {t.text_primary};
    border: none;
    border-radius: 8px;
    padding: 6px 8px;
    text-align: left;
    font-size: 13px;
    font-weight: 600;
}}

QPushButton#CollapsibleToggle:hover {{
    background-color: {t.bg_hover};
}}

QLabel#CollapsibleSummary {{
    font-size: 11px;
    color: {t.text_muted};
    padding-right: 4px;
}}

QWidget#CollapsibleBody {{
    background-color: transparent;
}}

/* Readiness Step Cards & Hero Action Area */
QFrame#ReadinessCard {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border};
    border-radius: 10px;
}}

QFrame#ReadinessCard[ready="true"] {{
    border: 1px solid {t.border};
    border-top: 2px solid {t.success};
}}

QFrame#ReadinessCard[ready="false"] {{
    border: 1px solid {t.border};
    border-top: 2px solid {t.warning};
}}

QFrame#QuickActivateBar {{
    background-color: {t.bg_elevated};
    border: 1px solid {t.border_strong};
    border-left: 3px solid {t.accent};
    border-radius: 10px;
}}

QLabel#ReadinessStepBadge {{
    background-color: {t.bg_elevated};
    color: {t.text_secondary};
    border: 1px solid {t.border_strong};
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
}}

QFrame#HeroActionCard {{
    background-color: {t.bg_surface};
    border: 1px solid {t.border_strong};
    border-radius: 12px;
}}

QFrame#HeroAlertBanner {{
    background-color: {t.bg_elevated};
    border: 1px solid {t.border};
    border-left: 3px solid {t.info};
    border-radius: 8px;
}}
QFrame#HeroAlertBanner[tone="success"] {{
    background-color: {t.success_bg};
    border: 1px solid {t.success_border};
    border-left: 3px solid {t.success};
}}
QFrame#HeroAlertBanner[tone="warning"] {{
    background-color: {t.warning_bg};
    border: 1px solid {t.warning_border};
    border-left: 3px solid {t.warning};
}}
QFrame#HeroAlertBanner[tone="danger"] {{
    background-color: {t.danger_bg};
    border: 1px solid {t.danger_border};
    border-left: 3px solid {t.danger};
}}

QLabel#HeroAlertLabel {{
    font-size: 13px;
    font-weight: 500;
    color: {t.text_primary};
}}

QPushButton#HeroStartButton {{
    background-color: {t.accent};
    color: #FFFFFF;
    border: 1px solid {t.accent};
    border-radius: 8px;
    padding: 10px 26px;
    font-size: 14px;
    font-weight: 700;
    min-width: 136px;
    min-height: 24px;
}}

QPushButton#HeroStartButton:hover {{
    background-color: {t.accent_hover};
    border-color: {t.accent_hover};
}}

QPushButton#HeroStartButton:disabled {{
    background-color: {t.bg_surface};
    color: {t.text_muted};
    border-color: {t.border};
}}

QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{
    background-color: {t.bg_input};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: 7px;
    padding: 6px 10px;
    selection-background-color: {t.accent};
    selection-color: #FFFFFF;
}}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid {t.accent};
}}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: {t.bg_elevated};
    color: {t.text_muted};
    border-color: {t.border};
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox QAbstractItemView {{
    background-color: {t.bg_surface};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    selection-background-color: {t.bg_selected};
    selection-color: {t.text_primary};
    outline: 0;
}}

QCheckBox, QRadioButton {{
    spacing: 8px;
    color: {t.text_primary};
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {t.border_strong};
    background-color: {t.bg_input};
}}

QCheckBox::indicator:checked {{
    background-color: {t.accent};
    border-color: {t.accent};
}}

QTableWidget, QTableView, QListWidget {{
    background-color: {t.bg_surface};
    alternate-background-color: {t.bg_elevated};
    color: {t.text_primary};
    gridline-color: {t.border};
    border: 1px solid {t.border};
    border-radius: 8px;
    selection-background-color: {t.bg_selected};
    selection-color: {t.text_primary};
}}

QHeaderView::section {{
    background-color: {t.bg_elevated};
    color: {t.text_secondary};
    border: none;
    border-bottom: 1px solid {t.border};
    border-right: 1px solid {t.border};
    padding: 6px 10px;
    font-weight: 600;
    font-size: 12px;
}}

QTabWidget::pane {{
    border: 1px solid {t.border};
    border-radius: 8px;
    background-color: {t.bg_surface};
}}

QTabBar::tab {{
    background-color: transparent;
    color: {t.text_secondary};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 14px;
    font-weight: 500;
}}

QTabBar::tab:selected {{
    color: {t.text_primary};
    border-bottom: 2px solid {t.accent};
    font-weight: 600;
}}

QTabBar::tab:hover:!selected {{
    color: {t.text_primary};
}}

QProgressBar {{
    background-color: {t.bg_elevated};
    border: 1px solid {t.border};
    border-radius: 5px;
    text-align: center;
    color: {t.text_primary};
    min-height: 12px;
}}

QProgressBar::chunk {{
    background-color: {t.accent};
    border-radius: 4px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: {t.scrollbar_handle};
    border-radius: 5px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background: {t.scrollbar_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}

QScrollBar::handle:horizontal {{
    background: {t.scrollbar_handle};
    border-radius: 5px;
    min-width: 28px;
}}

QScrollBar::handle:horizontal:hover {{
    background: {t.scrollbar_hover};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}

QToolTip {{
    background-color: {t.bg_elevated};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: 6px;
    padding: 5px 8px;
}}

/* StatusBadge & SourceModeBadge variants */
QLabel#StatusBadge {{
    border-radius: 6px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel#StatusBadge[variant="neutral"] {{
    background-color: {t.bg_elevated};
    color: {t.text_secondary};
    border: 1px solid {t.border_strong};
}}
QLabel#StatusBadge[variant="success"] {{
    background-color: {t.success_bg};
    color: {t.success};
    border: 1px solid {t.success_border};
}}
QLabel#StatusBadge[variant="warning"] {{
    background-color: {t.warning_bg};
    color: {t.warning};
    border: 1px solid {t.warning_border};
}}
QLabel#StatusBadge[variant="danger"] {{
    background-color: {t.danger_bg};
    color: {t.danger};
    border: 1px solid {t.danger_border};
}}
QLabel#StatusBadge[variant="info"] {{
    background-color: {t.info_bg};
    color: {t.info};
    border: 1px solid {t.info_border};
}}
QLabel#StatusBadge[variant="accent"] {{
    background-color: {t.accent_soft};
    color: {t.accent_text};
    border: 1px solid {t.accent};
}}

QFrame#ToastBanner {{
    border-radius: 8px;
    padding: 4px 8px;
}}
QFrame#ToastBanner[level="info"] {{
    background-color: {t.info_bg};
    border: 1px solid {t.info_border};
}}
QFrame#ToastBanner[level="success"] {{
    background-color: {t.success_bg};
    border: 1px solid {t.success_border};
}}
QFrame#ToastBanner[level="warning"] {{
    background-color: {t.warning_bg};
    border: 1px solid {t.warning_border};
}}
QFrame#ToastBanner[level="error"] {{
    background-color: {t.danger_bg};
    border: 1px solid {t.danger_border};
}}
"""


def apply_theme(target: QApplication | QWidget, theme_mode: str = "dark") -> ThemeTokens:
    mode = normalize_theme_mode(theme_mode)
    target.setStyleSheet(build_stylesheet(mode))
    return get_tokens(mode)


__all__ = [
    "DARK_TOKENS",
    "FONT_FAMILY",
    "LIGHT_TOKENS",
    "MONO_FONT_FAMILY",
    "ThemeMode",
    "ThemeTokens",
    "apply_theme",
    "build_stylesheet",
    "get_tokens",
    "load_app_icon",
    "normalize_theme_mode",
    "resolve_app_icon_path",
    "tabular_font",
]

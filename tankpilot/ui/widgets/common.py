"""Reusable Linear/Raycast-styled PySide6 widgets for TankPilot."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from tankpilot.ui.theme import get_tokens, tabular_font

BadgeVariant = Literal["neutral", "success", "warning", "danger", "info", "accent"]
ToastLevel = Literal["info", "success", "warning", "error"]


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class StatusBadge(QLabel):
    """Semantic pill badge styled via QSS `variant` dynamic property."""

    def __init__(
        self,
        text: str = "",
        variant: BadgeVariant = "neutral",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.setObjectName("StatusBadge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._variant: BadgeVariant = variant
        self.setProperty("variant", variant)

    @property
    def variant(self) -> BadgeVariant:
        return self._variant

    def set_status(self, text: str, variant: BadgeVariant = "neutral") -> None:
        self.setText(text)
        if variant != self._variant:
            self._variant = variant
            self.setProperty("variant", variant)
            _repolish(self)


class SourceModeBadge(StatusBadge):
    """Explicit `[MOCK 模拟环境]` vs `[REAL 真实环境]` indicator badge."""

    def __init__(self, source_mode: str = "mock", parent: QWidget | None = None) -> None:
        super().__init__("", "warning", parent)
        self._source_mode = "mock"
        self.set_source_mode(source_mode)

    @property
    def source_mode(self) -> str:
        return self._source_mode

    def set_source_mode(self, source_mode: str) -> None:
        cleaned = "real" if str(source_mode).strip().lower() == "real" else "mock"
        self._source_mode = cleaned
        if cleaned == "mock":
            self.set_status("[MOCK 模拟练习]", "warning")
            self.setToolTip("当前为模拟练习模式（使用内置模拟窗口，不操作真实游戏）")
        else:
            self.set_status("[REAL 真实游戏]", "info")
            self.setToolTip("当前为真实游戏模式（连接《巅峰坦克》客户端）")


class Card(QFrame):
    """Hairline-bordered surface container with optional title & subtitle."""

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        *,
        elevated: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ElevatedCard" if elevated else "Card")
        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(16, 14, 16, 14)
        self._root_layout.setSpacing(10)

        self._header_row: QHBoxLayout | None = None
        self._title_label: QLabel | None = None
        self._subtitle_label: QLabel | None = None
        if title or subtitle:
            self._header_row = QHBoxLayout()
            self._header_row.setContentsMargins(0, 0, 0, 0)
            self._header_row.setSpacing(8)
            title_col = QVBoxLayout()
            title_col.setSpacing(2)
            if title:
                self._title_label = QLabel(title)
                self._title_label.setObjectName("CardTitle")
                title_col.addWidget(self._title_label)
            if subtitle:
                self._subtitle_label = QLabel(subtitle)
                self._subtitle_label.setObjectName("MutedLabel")
                self._subtitle_label.setWordWrap(True)
                title_col.addWidget(self._subtitle_label)
            self._header_row.addLayout(title_col, 1)
            self._root_layout.addLayout(self._header_row)

        self._body_layout = QVBoxLayout()
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(8)
        self._root_layout.addLayout(self._body_layout, 1)

    @property
    def header_layout(self) -> QHBoxLayout | None:
        return self._header_row

    def body_layout(self) -> QVBoxLayout:
        return self._body_layout

    def set_title(self, title: str) -> None:
        if self._title_label is not None:
            self._title_label.setText(title)

    def set_subtitle(self, subtitle: str) -> None:
        if self._subtitle_label is not None:
            self._subtitle_label.setText(subtitle)


class CollapsibleSection(QFrame):
    """Progressive-disclosure container that keeps child widgets alive when collapsed."""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        *,
        expanded: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CollapsibleSection")
        self._title = title
        self._expanded = bool(expanded)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)

        self.toggle_btn = QPushButton()
        self.toggle_btn.setObjectName("CollapsibleToggle")
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.clicked.connect(self._on_toggle_clicked)
        header_row.addWidget(self.toggle_btn, 1)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("CollapsibleSummary")
        self.summary_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.summary_label.setVisible(False)
        header_row.addWidget(self.summary_label)

        root.addLayout(header_row)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("MutedLabel")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setVisible(bool(subtitle))
        root.addWidget(self.subtitle_label)

        self.content_widget = QWidget(self)
        self.content_widget.setObjectName("CollapsibleBody")
        self._body_layout = QVBoxLayout(self.content_widget)
        self._body_layout.setContentsMargins(2, 4, 2, 2)
        self._body_layout.setSpacing(8)
        root.addWidget(self.content_widget)

        self._sync_ui()

    def body_layout(self) -> QVBoxLayout:
        return self._body_layout

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        target = bool(expanded)
        changed = target != self._expanded
        self._expanded = target
        self._sync_ui()
        if changed:
            self.toggled.emit(self._expanded)

    def set_summary(self, text: str) -> None:
        cleaned = str(text or "").strip()
        self.summary_label.setText(cleaned)
        self.summary_label.setVisible(bool(cleaned))

    def set_title(self, title: str) -> None:
        self._title = str(title)
        self._sync_ui()

    def _on_toggle_clicked(self) -> None:
        self.set_expanded(not self._expanded)

    def _sync_ui(self) -> None:
        arrow = "－" if self._expanded else "＋"
        self.toggle_btn.setText(f"{arrow} {self._title}")
        self.content_widget.setVisible(self._expanded)


class MetricStatCard(QFrame):
    """KPI card with tabular-numeral metric value, subtitle, and optional status badge."""

    def __init__(
        self,
        title: str,
        value: str = "-",
        subtitle: str = "",
        *,
        badge_text: str = "",
        badge_variant: BadgeVariant = "neutral",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("MetricStatCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("MutedLabel")
        top.addWidget(self.title_label, 1)

        self.badge = StatusBadge(badge_text, badge_variant)
        self.badge.setVisible(bool(badge_text))
        top.addWidget(self.badge)
        layout.addLayout(top)

        self.value_label = QLabel(value)
        self.value_label.setObjectName("MetricValue")
        self.value_label.setFont(tabular_font(18, bold=True, monospace=True))
        layout.addWidget(self.value_label)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("SubtleLabel")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_label)

    def set_value(
        self,
        value: str,
        subtitle: str | None = None,
        *,
        badge_text: str | None = None,
        badge_variant: BadgeVariant | None = None,
    ) -> None:
        self.value_label.setText(value)
        if subtitle is not None:
            self.subtitle_label.setText(subtitle)
            self.subtitle_label.setVisible(bool(subtitle))
        if badge_text is not None:
            self.badge.set_status(badge_text, badge_variant or self.badge.variant)
            self.badge.setVisible(bool(badge_text))


class SectionHeader(QWidget):
    """Consistent section heading with optional right-side action widgets."""

    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)

        col = QVBoxLayout()
        col.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("SectionTitle")
        col.addWidget(self.title_label)
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("MutedLabel")
        self.subtitle_label.setVisible(bool(subtitle))
        col.addWidget(self.subtitle_label)
        self._layout.addLayout(col, 1)

    def add_action_widget(self, widget: QWidget) -> None:
        self._layout.addWidget(widget)


class EmptyStateWidget(QFrame):
    """Honest empty/unavailable state card (never fakes placeholder numbers)."""

    def __init__(
        self,
        title: str = "暂无数据",
        description: str = "运行任务后将在此显示真实统计数据",
        *,
        symbol: str = "—",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("EmptyStateWidget")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 28, 24, 28)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.symbol_label = QLabel(symbol)
        self.symbol_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = QFont()
        font.setPointSize(20)
        font.setBold(True)
        self.symbol_label.setFont(font)
        self.symbol_label.setObjectName("SubtleLabel")
        layout.addWidget(self.symbol_label)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("CardTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        self.desc_label = QLabel(description)
        self.desc_label.setObjectName("MutedLabel")
        self.desc_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.desc_label.setWordWrap(True)
        layout.addWidget(self.desc_label)

    def set_message(self, title: str, description: str = "") -> None:
        self.title_label.setText(title)
        self.desc_label.setText(description)
        self.desc_label.setVisible(bool(description))


class ConfirmDialog(QDialog):
    """Modal confirmation dialog required for dangerous or irreversible actions."""

    def __init__(
        self,
        title: str,
        message: str,
        *,
        confirm_text: str = "确认执行",
        cancel_text: str = "取消",
        danger: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setMaximumWidth(560)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        title_lbl = QLabel(title)
        title_lbl.setObjectName("PageTitle")
        title_lbl.setWordWrap(True)
        root.addWidget(title_lbl)

        msg_lbl = QLabel(message)
        msg_lbl.setObjectName("MutedLabel")
        msg_lbl.setWordWrap(True)
        root.addWidget(msg_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)

        self.cancel_btn = QPushButton(cancel_text)
        self.cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_btn)

        self.confirm_btn = QPushButton(confirm_text)
        self.confirm_btn.setObjectName("DangerButton" if danger else "PrimaryButton")
        self.confirm_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.confirm_btn)

        root.addLayout(btn_row)

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        confirm_text: str = "确认执行",
        cancel_text: str = "取消",
        danger: bool = False,
    ) -> bool:
        dlg = cls(
            title,
            message,
            confirm_text=confirm_text,
            cancel_text=cancel_text,
            danger=danger,
            parent=parent,
        )
        return dlg.exec() == int(QDialog.DialogCode.Accepted)


class ToastBanner(QFrame):
    """Non-blocking dismissible in-app notification banner."""

    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ToastBanner")
        self.setProperty("level", "info")
        self.setVisible(False)

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)

        self.badge = StatusBadge("提示", "info")
        row.addWidget(self.badge)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        row.addWidget(self.message_label, 1)

        self.close_btn = QPushButton("关闭")
        self.close_btn.setObjectName("GhostButton")
        self.close_btn.clicked.connect(self.hide_banner)
        row.addWidget(self.close_btn)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide_banner)

    def show_toast(
        self,
        message: str,
        level: ToastLevel = "info",
        *,
        duration_ms: int | None = None,
    ) -> None:
        lvl = level if level in ("info", "success", "warning", "error") else "info"
        badge_map: dict[str, tuple[str, BadgeVariant]] = {
            "info": ("提示", "info"),
            "success": ("完成", "success"),
            "warning": ("注意", "warning"),
            "error": ("错误", "danger"),
        }
        b_text, b_var = badge_map[lvl]
        self.badge.set_status(b_text, b_var)
        self.message_label.setText(message)
        self.setProperty("level", lvl)
        _repolish(self)
        self.setVisible(True)
        self._timer.stop()
        resolved_ms = (
            duration_ms
            if duration_ms is not None
            else (8000 if lvl in ("warning", "error") else 4500)
        )
        if resolved_ms > 0:
            self._timer.start(resolved_ms)

    def hide_banner(self) -> None:
        self._timer.stop()
        if self.isVisible():
            self.setVisible(False)
            self.dismissed.emit()


@dataclass(frozen=True, slots=True)
class ChartSeries:
    name: str
    values: Sequence[float]
    color: str | None = None


class SimpleLineChart(QWidget):
    """Lightweight high-DPI QPainter vector line chart (supports empty state)."""

    def __init__(
        self,
        *,
        title: str = "",
        empty_text: str = "暂无数据",
        theme_mode: str = "dark",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._empty_text = empty_text
        self._theme_mode = theme_mode
        self._labels: list[str] = []
        self._series: list[ChartSeries] = []
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_theme(self, theme_mode: str) -> None:
        self._theme_mode = theme_mode
        self.update()

    def set_data(self, labels: Sequence[str], series: Sequence[ChartSeries]) -> None:
        self._labels = [str(x) for x in labels]
        self._series = [
            ChartSeries(name=s.name, values=[float(v) for v in s.values], color=s.color)
            for s in series
        ]
        self.update()

    def clear(self) -> None:
        self._labels = []
        self._series = []
        self.update()

    def paintEvent(self, event: object) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = get_tokens(self._theme_mode)

        rect = self.rect().adjusted(1, 1, -1, -1)
        painter.setPen(QPen(QColor(tokens.border), 1))
        painter.setBrush(QColor(tokens.bg_surface))
        painter.drawRoundedRect(rect, 10, 10)

        left_pad = 48
        right_pad = 18
        top_pad = 34 if self._title else 18
        bottom_pad = 28
        plot = rect.adjusted(left_pad, top_pad, -right_pad, -bottom_pad)

        if self._title:
            painter.setPen(QColor(tokens.text_primary))
            title_font = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
            painter.setFont(title_font)
            painter.drawText(rect.left() + 14, rect.top() + 22, self._title)

        non_empty = [s for s in self._series if len(s.values) > 0]
        if not non_empty or plot.width() < 40 or plot.height() < 40:
            painter.setPen(QColor(tokens.text_muted))
            painter.setFont(QFont("Microsoft YaHei UI", 10))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._empty_text)
            painter.end()
            return

        all_vals = [v for s in non_empty for v in s.values]
        y_min = min(0.0, min(all_vals))
        y_max = max(all_vals)
        if y_max <= y_min:
            y_max = y_min + 1.0

        # Gridlines
        grid_pen = QPen(QColor(tokens.border), 1, Qt.PenStyle.DashLine)
        label_font = QFont("Cascadia Mono", 8)
        painter.setFont(label_font)
        steps = 4
        for idx in range(steps + 1):
            frac = idx / steps
            y = plot.bottom() - int(frac * plot.height())
            painter.setPen(grid_pen)
            painter.drawLine(plot.left(), y, plot.right(), y)
            val = y_min + frac * (y_max - y_min)
            painter.setPen(QColor(tokens.text_muted))
            painter.drawText(
                rect.left() + 4,
                y - 6,
                left_pad - 10,
                14,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{val:.0f}" if abs(val) >= 10 else f"{val:.1f}",
            )

        palette = [tokens.accent, tokens.accent_cyan, tokens.success, tokens.warning]

        # Legend
        legend_x = rect.right() - right_pad
        for s_idx in range(len(non_empty) - 1, -1, -1):
            s = non_empty[s_idx]
            col = QColor(s.color or palette[s_idx % len(palette)])
            painter.setFont(QFont("Microsoft YaHei UI", 8))
            text_w = painter.fontMetrics().horizontalAdvance(s.name)
            legend_x -= text_w + 18
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawEllipse(legend_x, rect.top() + 13, 8, 8)
            painter.setPen(QColor(tokens.text_secondary))
            painter.drawText(legend_x + 12, rect.top() + 21, s.name)
            legend_x -= 10

        # Series lines
        for s_idx, s in enumerate(non_empty):
            col = QColor(s.color or palette[s_idx % len(palette)])
            n = len(s.values)
            pts_x: list[float] = []
            pts_y: list[float] = []
            for i, val in enumerate(s.values):
                x = plot.left() + (plot.width() * (i / max(1, n - 1))) if n > 1 else plot.center().x()
                norm = (val - y_min) / (y_max - y_min)
                y = plot.bottom() - norm * plot.height()
                pts_x.append(float(x))
                pts_y.append(float(y))

            path = QPainterPath()
            path.moveTo(pts_x[0], pts_y[0])
            for x, y in zip(pts_x[1:], pts_y[1:]):
                path.lineTo(x, y)

            if s_idx == 0 and len(pts_x) > 1:
                fill_path = QPainterPath(path)
                fill_path.lineTo(pts_x[-1], float(plot.bottom()))
                fill_path.lineTo(pts_x[0], float(plot.bottom()))
                fill_path.closeSubpath()
                grad = QLinearGradient(0, plot.top(), 0, plot.bottom())
                top_c = QColor(col)
                top_c.setAlpha(48)
                bot_c = QColor(col)
                bot_c.setAlpha(0)
                grad.setColorAt(0.0, top_c)
                grad.setColorAt(1.0, bot_c)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(grad)
                painter.drawPath(fill_path)

            painter.setPen(QPen(col, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

            painter.setBrush(col)
            painter.setPen(QPen(QColor(tokens.bg_surface), 1.5))
            for x, y in zip(pts_x, pts_y):
                painter.drawEllipse(int(x) - 3, int(y) - 3, 6, 6)

        # X-axis labels (first, middle, last)
        if self._labels:
            painter.setPen(QColor(tokens.text_muted))
            painter.setFont(QFont("Cascadia Mono", 8))
            total_l = len(self._labels)
            picks = sorted({0, total_l // 2, total_l - 1})
            for idx in picks:
                x = plot.left() + (plot.width() * (idx / max(1, total_l - 1))) if total_l > 1 else plot.center().x()
                lbl = self._labels[idx]
                painter.drawText(
                    int(x) - 42,
                    plot.bottom() + 4,
                    84,
                    18,
                    Qt.AlignmentFlag.AlignCenter,
                    lbl,
                )

        painter.end()


__all__ = [
    "BadgeVariant",
    "Card",
    "ChartSeries",
    "CollapsibleSection",
    "ConfirmDialog",
    "EmptyStateWidget",
    "MetricStatCard",
    "SectionHeader",
    "SimpleLineChart",
    "SourceModeBadge",
    "StatusBadge",
    "ToastBanner",
    "ToastLevel",
]

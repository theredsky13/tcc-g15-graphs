import os
from html import escape
from typing import Dict, List, Optional, Sequence, Tuple

os.environ.setdefault('PYQTGRAPH_QT_LIB', 'PySide6')

import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from GUI.GraphTheme import (
    BASELINE, CHIP_STYLE, INK, INK_2, INK_OFF, MODE_WASHES, TIP_SURFACE, SeriesDef,
)

_HUGE = 1e4


class ShadeItem(pg.GraphicsObject):
    """Draws full-height translucent bands over [start, end] time spans per active thermal mode."""

    def __init__(self, viewBox: Optional[pg.ViewBox] = None) -> None:
        """Initialize cached brushes, optional owning ViewBox, and empty span list."""
        super().__init__()
        self._viewBox = viewBox
        self._spans: List[Tuple[float, float, int]] = []
        self._brushes: Dict[int, QtGui.QBrush] = {}
        self._rebuildBrushes()
        self._fallbackBrush = QtGui.QBrush(QtGui.QColor(255, 255, 255, 16))
        self.setZValue(-10)

    def setViewBox(self, viewBox: pg.ViewBox) -> None:
        """Attach the owning PlotItem's ViewBox for accurate visible bounds."""
        self._viewBox = viewBox

    def _rebuildBrushes(self) -> None:
        """Rebuild cached QBrush instances from current MODE_WASHES definitions."""
        self._brushes = {
            code: QtGui.QBrush(QtGui.QColor(*rgba)) for code, rgba in MODE_WASHES.items()
        }

    def setSpans(self, spans: Sequence[Tuple[float, float, int]]) -> None:
        """Update shading spans and trigger repaint."""
        self.prepareGeometryChange()
        self._rebuildBrushes()
        self._spans = list(spans)
        self.update()

    def boundingRect(self) -> QtCore.QRectF:
        """Return tight X bounds across active spans with generous vertical coverage."""
        if not self._spans:
            return QtCore.QRectF()
        x0 = min(s for s, _, _ in self._spans)
        x1 = max(max(e, s + 2.0) for s, e, _ in self._spans)
        return QtCore.QRectF(x0, -_HUGE, max(x1 - x0, 2.0), 2 * _HUGE)

    def paint(self, p: QtGui.QPainter, option: QtWidgets.QStyleOptionGraphicsItem, *args) -> None:
        """Paint all active mode spans cleanly across the full visible plot height."""
        if not self._spans:
            return
        vb = self._viewBox() if callable(self._viewBox) else self._viewBox
        if vb is not None:
            (visLeft, visRight), (yMin, yMax) = vb.viewRange()
            spanY = max(1.0, float(yMax) - float(yMin))
            topY = float(yMin) - spanY
            heightY = spanY * 3.0
        else:
            exp = option.exposedRect
            visLeft = exp.left()
            visRight = exp.right()
            topY = -_HUGE
            heightY = 2 * _HUGE

        p.setPen(QtCore.Qt.NoPen)
        for s, e, code in self._spans:
            endX = max(e, s + 2.0)
            if endX < visLeft or s > visRight:
                continue
            p.setBrush(self._brushes.get(code, self._fallbackBrush))
            p.drawRect(QtCore.QRectF(s, topY, endX - s, heightY))


class GraphView(pg.GraphicsLayoutWidget):
    """The plot canvas. Adds a `left` signal for when the pointer leaves it."""
    left = QtCore.Signal()

    def leaveEvent(self, ev) -> None:
        """Emit `left` when the pointer leaves the plot widget."""
        self.left.emit()
        super().leaveEvent(ev)


class HoverTip(QtWidgets.QLabel):
    """One tooltip listing every visible series at the hovered moment."""

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        """Create a transparent-to-mouse rich-text hover card."""
        super().__init__(parent)
        self.setObjectName('hoverTip')
        self.setTextFormat(QtCore.Qt.RichText)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setStyleSheet(
            f'QLabel#hoverTip {{ background: {TIP_SURFACE}; color: {INK}; border: 1px solid {BASELINE};'
            f' border-radius: 4px; padding: 6px 9px; }}'
        )
        self._cachedHtml: Optional[str] = None
        self.hide()

    def showRows(self, header: str, rows: Sequence[Tuple[str, str, str]], at: QtCore.QPoint, bounds: QtCore.QRect) -> None:
        """Update tooltip HTML only when changed, then position cleanly inside `bounds`."""
        body = ''.join(
            f"<tr><td><span style='color:{color}'>━━</span>&nbsp;</td>"
            f"<td align='right'><span style='color:{INK}'><b>{escape(value)}</b></span>&nbsp;&nbsp;</td>"
            f"<td><span style='color:{INK_2}'>{escape(name)}</span></td></tr>"
            for color, value, name in rows
        )
        html = (
            f"<div style='color:{INK_2}'>{escape(header)}</div>"
            f"<table cellspacing='0' cellpadding='1'>{body}</table>"
        )
        if html != self._cachedHtml:
            self._cachedHtml = html
            self.setText(html)
            self.adjustSize()

        x = at.x() + 16
        if x + self.width() > bounds.right():
            x = at.x() - self.width() - 16
        y = min(at.y() + 12, bounds.bottom() - self.height())
        self.move(max(bounds.left(), x), max(bounds.top(), y))
        if not self.isVisible():
            self.show()
        self.raise_()


class SeriesChip(QtWidgets.QFrame):
    """Legend entry + live value for one series. Click to hide or show the series."""
    toggled = QtCore.Signal(bool)

    def __init__(self, series: SeriesDef) -> None:
        """Build a clickable series chip with a fixed minimum text width."""
        super().__init__()
        self._series = series
        self._on = True
        self._value: Optional[float] = None

        self.setObjectName('chip')
        self.setStyleSheet(CHIP_STYLE)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip(f'Click to hide or show {series.name}')

        self._key = QtWidgets.QFrame()
        self._key.setFixedSize(14, 2)
        self._text = QtWidgets.QLabel()
        self._text.setTextFormat(QtCore.Qt.RichText)

        bold = QtGui.QFont(self._text.font())
        bold.setBold(True)
        widest = (
            QtGui.QFontMetrics(bold).horizontalAdvance(f'9999 {series.unit}')
            + QtGui.QFontMetrics(self._text.font()).horizontalAdvance(series.name)
            + 14
        )
        self._text.setMinimumWidth(widest)

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(7)
        lay.addWidget(self._key, 0, QtCore.Qt.AlignVCenter)
        lay.addWidget(self._text, 1)
        self._render()

    @property
    def isOn(self) -> bool:
        """Whether this series is currently enabled."""
        return self._on

    def setValue(self, value: Optional[float]) -> None:
        """Update displayed metric value if changed."""
        if self._value == value:
            return
        self._value = value
        self._render()

    def setOn(self, on: bool) -> None:
        """Set series active state if changed."""
        if self._on == on:
            return
        self._on = on
        self._render()

    def mouseReleaseEvent(self, ev: QtGui.QMouseEvent) -> None:
        """Toggle visibility on left-click release inside chip bounds."""
        if ev.button() == QtCore.Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.setOn(not self._on)
            self.toggled.emit(self._on)
        super().mouseReleaseEvent(ev)

    def _render(self) -> None:
        """Render color swatch and formatted readout text."""
        s = self._series
        self._key.setStyleSheet(f'background: {s.color if self._on else INK_OFF}; border-radius: 1px;')
        value, name = (INK, INK_2) if self._on else (INK_OFF, INK_OFF)
        self._text.setText(
            f"<span style='color:{value}'><b>{escape(s.fmt(self._value))}</b></span>"
            f"&nbsp;&nbsp;<span style='color:{name}'>{escape(s.name)}</span>"
        )
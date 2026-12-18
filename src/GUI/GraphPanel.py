import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from GUI.GraphWidgets import GraphView, HoverTip, SeriesChip, ShadeItem
import pyqtgraph as pg

from Backend.MetricsHistory import MetricsHistory, nicePowerRange, niceRpmRange, niceTempRange
from Backend.SystemMetrics import SystemMetrics
from GUI.GraphTheme import (
    BASELINE, DEFAULT_RANGE, END_DOT_SIZE, FOLLOW_TOLERANCE, GRID_ALPHA, INK_2, LINE_WIDTH, LIVE_STYLE,
    MIN_VIEW_SECONDS, MODE_WASHES, PANEL_POSITIONS, PANEL_TITLES, RANGES, SCROLLBAR_STYLE, SEGMENT_STYLE, SERIES, SURFACE,
)

_RANGE_SECONDS = dict(RANGES)


class GraphPanel(QtWidgets.QWidget):
    """2x2 grid of session-long graphs for temperatures, fan RPMs, loads, and GPU power."""

    rangeChanged = QtCore.Signal(str)

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None, metrics: Optional[SystemMetrics] = None) -> None:
        """Build 2x2 plot grid, series chips, range controls, and background telemetry poller."""
        super().__init__(parent)
        self._history = MetricsHistory()
        self._metrics = metrics or SystemMetrics(pollDisk=False)

        self._plots: List[pg.PlotItem] = []
        self._shades: List[ShadeItem] = []
        self._crosshairs: List[pg.InfiniteLine] = []
        self._curves: Dict[str, pg.PlotDataItem] = {}
        self._dots: Dict[str, pg.PlotDataItem] = {}
        self._chips: Dict[str, SeriesChip] = {}

        self._windowSec: Optional[float] = _RANGE_SECONDS[DEFAULT_RANGE]
        self._live = True
        self._lastSpan = 0.0
        self._lastTempRange: Optional[Tuple[float, float]] = None
        self._lastRpmRange: Optional[Tuple[float, float]] = None
        self._lastPowerRange: Optional[Tuple[float, float]] = None
        self._lastShadesKey: Optional[Tuple[Tuple[float, float, int], ...]] = None
        self._lastHoverPos: Optional[QtCore.QPoint] = None
        self._lastHoverIdx: Optional[int] = None
        self._lastChipVal: Dict[str, Optional[float]] = {}
        self._lastCurveSlice: Dict[str, Tuple[int, int, int]] = {}
        self._pendingTelemetry: Tuple[Optional[float], Optional[float], Optional[float]] = (None, None, None)
        self._pendingScenePos: Optional[QtCore.QPointF] = None
        self._pollBusy = False

        self._hoverTimer = QtCore.QTimer(self)
        self._hoverTimer.setSingleShot(True)
        self._hoverTimer.setInterval(20)
        self._hoverTimer.timeout.connect(self._processPendingHover)
        self._rangeButtons: Dict[str, QtWidgets.QPushButton] = {}

        # Separate controls container so AppGUI can place it in the left column
        self.controlsWidget = QtWidgets.QWidget(parent)
        ctrlLayout = QtWidgets.QVBoxLayout(self.controlsWidget)
        ctrlLayout.setContentsMargins(0, 0, 0, 0)
        ctrlLayout.setSpacing(8)
        ctrlLayout.addLayout(self._buildControls())
        ctrlLayout.addLayout(self._buildChips(columns=2))

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        root.addWidget(self._buildPlots(), 1)
        root.addWidget(self._buildScrollBar())

        self._rangeButtons[DEFAULT_RANGE].setChecked(True)
        self._liveBtn.setChecked(True)
        self._startBackgroundPoll()

    def _startBackgroundPoll(self) -> None:
        """Start background worker thread for non-blocking CPU/GPU telemetry reads."""
        self._pollThread = QtCore.QThread(self)
        self._pollTimer = QtCore.QTimer()
        self._pollTimer.setInterval(850)
        self._pollTimer.moveToThread(self._pollThread)
        self._pollThread.started.connect(self._pollTimer.start)
        self._pollTimer.timeout.connect(self._pollMetricsInBackground, QtCore.Qt.DirectConnection)
        self._pollThread.start()

    @QtCore.Slot()
    def _pollMetricsInBackground(self) -> None:
        """Sample CPU/GPU load and GPU power off the GUI thread."""
        if self._pollBusy:
            return
        self._pollBusy = True
        try:
            self._metrics.ensureInitialized()
            m = self._metrics.sample()
            self._pendingTelemetry = (m.cpuLoad, m.gpuLoad, m.gpuPower)
        except Exception:
            pass
        finally:
            self._pollBusy = False

    def addSample(
        self,
        cpuTemp: Optional[float],
        gpuTemp: Optional[float],
        modeName: str,
        cpuRpm: Optional[int] = None,
        gpuRpm: Optional[int] = None,
    ) -> None:
        """Append one telemetry sample and refresh visible plot elements."""
        cpuLoad, gpuLoad, gpuPower = self._pendingTelemetry
        if cpuLoad is None and gpuLoad is None and gpuPower is None:
            try:
                m = self._metrics.sample()
                cpuLoad, gpuLoad, gpuPower = m.cpuLoad, m.gpuLoad, m.gpuPower
            except Exception:
                pass

        self._history.append(
            time.time(),
            {
                'cpuTemp': cpuTemp,
                'gpuTemp': gpuTemp,
                'cpuRpm': float(cpuRpm) if cpuRpm is not None else None,
                'gpuRpm': float(gpuRpm) if gpuRpm is not None else None,
                'cpuLoad': cpuLoad,
                'gpuLoad': gpuLoad,
                'gpuPower': gpuPower,
            },
            modeName,
        )
        if self.isVisible() and not self.window().isMinimized():
            self._refresh()

    def rangeLabel(self) -> Optional[str]:
        """Return the currently selected time-range label, if any."""
        for label, b in self._rangeButtons.items():
            if b.isChecked():
                return label
        return None

    def setRangeByLabel(self, label: str) -> None:
        """Select time range `label`, re-enable Live mode, and refresh."""
        if label in self._rangeButtons:
            self._rangeButtons[label].setChecked(True)
            self._windowSec = _RANGE_SECONDS[label]
            self._setLive(True)
            self._refresh()

    def shutdown(self) -> None:
        """Stop background polling thread and release telemetry resources."""
        if hasattr(self, '_pollTimer') and self._pollTimer is not None:
            try:
                self._pollTimer.stop()
            except Exception:
                pass
        if hasattr(self, '_pollThread') and self._pollThread is not None:
            try:
                self._pollThread.quit()
                self._pollThread.wait(1000)
            except Exception:
                pass
        try:
            self._metrics.shutdown()
        except Exception:
            pass

    def showEvent(self, ev: QtGui.QShowEvent) -> None:
        """Refresh plot layout when shown."""
        super().showEvent(ev)
        QtCore.QTimer.singleShot(0, self._refresh)

    def _buildControls(self) -> QtWidgets.QHBoxLayout:
        """Build time-range segmented buttons, preset legend swatch, and Live toggle."""
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(0)

        group = QtWidgets.QButtonGroup(self)
        group.setExclusive(True)
        self._rangeGroup = group
        for i, (label, seconds) in enumerate(RANGES):
            b = QtWidgets.QPushButton(label)
            b.setCheckable(True)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setObjectName('first' if i == 0 else 'last' if i == len(RANGES) - 1 else 'middle')
            b.setStyleSheet(SEGMENT_STYLE)
            b.setToolTip('Show the whole session' if seconds is None else f'Show the last {label}')
            group.addButton(b)
            b.clicked.connect(lambda _checked=False, l=label: self._onRangePicked(l))
            row.addWidget(b)
            self._rangeButtons[label] = b

        row.addStretch(1)

        swatch = QtWidgets.QFrame()
        swatch.setFixedSize(14, 10)
        r, g, b_col, a_col = MODE_WASHES[3]
        swatch.setStyleSheet(
            f'background: rgba({r}, {g}, {b_col}, {min(0.65, a_col / 80.0):.2f});'
            f' border: 1px solid {BASELINE}; border-radius: 2px;'
        )
        gLabel = QtWidgets.QLabel('Bands')
        gLabel.setStyleSheet(f'color: {INK_2}; background: transparent;')
        gLabel.setToolTip('Subtle shading marks active non-Balanced presets (Quiet, Battery, G-Mode, Custom)')
        row.addWidget(swatch, 0, QtCore.Qt.AlignVCenter)
        row.addSpacing(5)
        row.addWidget(gLabel)
        row.addSpacing(10)

        self._liveBtn = QtWidgets.QPushButton('Live')
        self._liveBtn.setCheckable(True)
        self._liveBtn.setCursor(QtCore.Qt.PointingHandCursor)
        self._liveBtn.setStyleSheet(LIVE_STYLE)
        self._liveBtn.setToolTip('Follow the newest data.\nDrag the graphs to scroll back, use the mouse wheel to zoom.')
        self._liveBtn.clicked.connect(self._onLiveClicked)
        row.addWidget(self._liveBtn)
        return row

    def _buildChips(self, columns: int = 2) -> QtWidgets.QGridLayout:
        """Build interactive legend chips for toggling each graphed metric."""
        keys = [s.key for s in SERIES]
        defs = {s.key: s for s in SERIES}
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        for idx, key in enumerate(keys):
            r, c = divmod(idx, columns)
            chip = SeriesChip(defs[key])
            chip.toggled.connect(lambda on, k=key: self._onSeriesToggled(k, on))
            grid.addWidget(chip, r, c)
            self._chips[key] = chip

        if not self._metrics.hasGpuLoad:
            gpuLoad = self._chips['gpuLoad']
            gpuLoad.setOn(False)
            gpuLoad.setToolTip('GPU load needs an NVIDIA GPU and the nvidia-ml-py package')

        if not self._metrics.hasGpuPower:
            gpuPower = self._chips['gpuPower']
            gpuPower.setOn(False)
            gpuPower.setToolTip('GPU power needs an NVIDIA GPU and the nvidia-ml-py package')
        return grid

    def _buildPlots(self) -> QtWidgets.QWidget:
        """Build the 2x2 pyqtgraph layout with linked X-axes, crosshairs, and hover tooltip."""
        view = GraphView()
        self._view = view
        view.setBackground(SURFACE)
        view.setFrameShape(QtWidgets.QFrame.NoFrame)
        view.setAntialiasing(False)
        view.setMinimumHeight(260)

        font = QtGui.QFont()
        font.setPointSize(8)

        ci = view.ci
        ci.setContentsMargins(0, 0, 6, 0)
        ci.layout.setSpacing(2)

        for p, title in enumerate(PANEL_TITLES):
            baseRow, col = PANEL_POSITIONS[p]
            ci.addLabel(title, row=baseRow, col=col, justify='left', size='9pt', color=INK_2)
            axisItems = {'bottom': pg.DateAxisItem()} if baseRow == 2 else None
            plot = ci.addPlot(row=baseRow + 1, col=col, axisItems=axisItems)
            self._stylePlot(plot, font, showTime=(baseRow == 2), fixedPercent=(p == 2))
            ci.layout.setRowStretchFactor(baseRow, 0)
            ci.layout.setRowStretchFactor(baseRow + 1, 1)
            self._plots.append(plot)

        ci.layout.setColumnStretchFactor(0, 1)
        ci.layout.setColumnStretchFactor(1, 1)

        for plot in self._plots[1:]:
            plot.setXLink(self._plots[0])

        self._addMarks()

        self._tip = HoverTip(view)
        view.scene().sigMouseMoved.connect(self._onMouseMoved)
        view.left.connect(self._hideHover)

        self._plots[0].getViewBox().sigXRangeChanged.connect(self._onXRangeChanged)
        for plot in self._plots:
            plot.getViewBox().sigRangeChangedManually.connect(self._onUserRange)
        return view

    def _stylePlot(self, plot: pg.PlotItem, font: QtGui.QFont, showTime: bool, fixedPercent: bool) -> None:
        """Configure axes, gridlines, and viewbox bounds for a single subplot."""
        plot.setMenuEnabled(False)
        plot.hideButtons()
        plot.hideAxis('top')
        plot.hideAxis('right')
        plot.showGrid(x=False, y=True, alpha=GRID_ALPHA)

        vb = plot.getViewBox()
        vb.setMouseEnabled(x=True, y=False)
        vb.disableAutoRange()
        vb.setDefaultPadding(0.0)
        vb.setLimits(minXRange=MIN_VIEW_SECONDS)

        left = plot.getAxis('left')
        left.setWidth(48)
        left.setPen(pg.mkPen(BASELINE))
        left.setTextPen(pg.mkPen(INK_2))
        left.setTickFont(font)
        if fixedPercent:
            vb.setYRange(0, 100, padding=0)
            vb.setLimits(yMin=-3, yMax=103)
            left.setTicks([[(0, '0'), (50, '50'), (100, '100')]])

        if showTime:
            bottom = plot.getAxis('bottom')
            bottom.setPen(pg.mkPen(BASELINE))
            bottom.setTextPen(pg.mkPen(INK_2))
            bottom.setTickFont(font)
        else:
            plot.hideAxis('bottom')

    def _addMarks(self) -> None:
        """Create shading bands, vertical crosshairs, curves, and end dots."""
        for plot in self._plots:
            shade = ShadeItem(plot.getViewBox())
            plot.addItem(shade, ignoreBounds=True)
            self._shades.append(shade)

            line = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(INK_2, width=1))
            line.setZValue(5)
            line.setVisible(False)
            plot.addItem(line, ignoreBounds=True)
            self._crosshairs.append(line)

        for s in SERIES:
            plot = self._plots[s.panel]
            pen = pg.mkPen(s.color, width=LINE_WIDTH)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            pen.setJoinStyle(QtCore.Qt.RoundJoin)
            curve = pg.PlotDataItem(pen=pen, connect='finite', skipFiniteCheck=True)
            plot.addItem(curve)
            self._curves[s.key] = curve

            dot = pg.PlotDataItem(
                pen=None,
                symbol='o',
                symbolSize=END_DOT_SIZE,
                symbolBrush=pg.mkBrush(s.color),
                symbolPen=pg.mkPen(SURFACE, width=2),
            )
            dot.setZValue(10)
            plot.addItem(dot)
            self._dots[s.key] = dot

            curve.setVisible(self._chips[s.key].isOn)
            dot.setVisible(False)

    def _buildScrollBar(self) -> QtWidgets.QScrollBar:
        """Build horizontal timeline scrollbar for browsing historical samples."""
        sb = QtWidgets.QScrollBar(QtCore.Qt.Horizontal)
        sb.setStyleSheet(SCROLLBAR_STYLE)
        sb.setToolTip('Scroll through the session')
        sb.setEnabled(False)
        sb.valueChanged.connect(self._onScrollMoved)
        self._scroll = sb
        return sb

    def _setLive(self, live: bool) -> None:
        """Update Live toggle state and button appearance."""
        self._live = live
        self._liveBtn.setChecked(live)

    def _setXRange(self, x0: float, x1: float) -> None:
        """Apply X-axis range without padding and record span."""
        self._plots[0].setXRange(x0, x1, padding=0)
        a, b = self._plots[0].viewRange()[0]
        self._lastSpan = b - a

    def _applyView(self) -> None:
        """Update X-axis view limits and follow latest sample when Live is active."""
        h = self._history
        if len(h) == 0:
            return
        t0, t1 = float(h.ts[0]), float(h.ts[-1])
        if self._windowSec is None:
            pad = max(1.0, 0.015 * (t1 - t0))
            span = max(MIN_VIEW_SECONDS, (t1 - t0) + 2 * pad)
        else:
            span = max(MIN_VIEW_SECONDS, self._windowSec)
            pad = max(1.0, 0.015 * span)
        for plot in self._plots:
            plot.getViewBox().setLimits(xMin=t0 - pad, xMax=t1 + pad)
        if self._live:
            self._setXRange(t1 + pad - span, t1 + pad)

    def _onRangePicked(self, label: str) -> None:
        """Handle explicit time-range button click."""
        self._windowSec = _RANGE_SECONDS[label]
        self._setLive(True)
        self._refresh()
        self.rangeChanged.emit(label)

    def _onLiveClicked(self) -> None:
        """Re-engage Live scrolling when Live button is clicked."""
        self._setLive(True)
        self._refresh()

    def _onUserRange(self, *_args) -> None:
        """Handle user pan/zoom gestures on the plot ViewBox."""
        h = self._history
        if len(h) == 0:
            return
        x0, x1 = self._plots[0].viewRange()[0]
        span = x1 - x0
        if self._lastSpan > 0 and abs(span - self._lastSpan) > 0.005 * self._lastSpan:
            self._windowSec = span
            self._rangeGroup.setExclusive(False)
            for b in self._rangeButtons.values():
                b.setChecked(False)
            self._rangeGroup.setExclusive(True)
        self._lastSpan = span
        self._setLive(x1 >= float(h.ts[-1]) - FOLLOW_TOLERANCE * span)

    def _onXRangeChanged(self, *_args) -> None:
        """Update dynamic Y-ranges and scrollbar whenever X-range shifts."""
        self._updateDynamicYRange(panelIdx=0, builder=niceTempRange, cacheAttr='_lastTempRange')
        self._updateDynamicYRange(panelIdx=1, builder=niceRpmRange, cacheAttr='_lastRpmRange')
        self._updateDynamicYRange(panelIdx=3, builder=nicePowerRange, cacheAttr='_lastPowerRange')
        self._syncScrollBar()

    def _onScrollMoved(self, value: int) -> None:
        """Scroll X-range when horizontal scrollbar moves."""
        h = self._history
        if len(h) == 0:
            return
        x0 = float(h.ts[0]) + value
        span = self._lastSpan or (self._plots[0].viewRange()[0][1] - self._plots[0].viewRange()[0][0])
        self._setXRange(x0, x0 + span)
        self._setLive(value >= self._scroll.maximum())

    def _syncScrollBar(self) -> None:
        """Synchronize scrollbar bounds and thumb position to session history."""
        h = self._history
        if len(h) == 0:
            return
        t0, t1 = float(h.ts[0]), float(h.ts[-1])
        x0, x1 = self._plots[0].viewRange()[0]
        span = x1 - x0
        maxValue = max(0, int(round((t1 - t0) - span)))
        sb = self._scroll
        sb.blockSignals(True)
        sb.setRange(0, maxValue)
        sb.setPageStep(max(1, int(span)))
        sb.setSingleStep(max(1, int(span / 10)))
        sb.setValue(int(min(max(round(x0 - t0), 0), maxValue)))
        sb.blockSignals(False)
        sb.setEnabled(maxValue > 0)

    def _updateDynamicYRange(self, panelIdx: int, builder, cacheAttr: str) -> None:
        """Recompute and apply Y-range for dynamic panels only when bounds change."""
        h = self._history
        if len(h) == 0:
            return
        keys = [s.key for s in SERIES if s.panel == panelIdx and self._chips[s.key].isOn]
        x0, x1 = self._plots[0].viewRange()[0]
        i0, i1 = h.visibleSlice(x0, x1)
        mm = h.minMax(keys, i0, max(i1, i0 + 1)) or h.minMax(keys, 0, len(h))
        if mm is None:
            return
        rng = builder(*mm)
        if rng != getattr(self, cacheAttr):
            setattr(self, cacheAttr, rng)
            self._plots[panelIdx].setYRange(rng[0], rng[1], padding=0)

    def _onSeriesToggled(self, key: str, on: bool) -> None:
        """Toggle visibility of a curve and its latest dot, then refresh Y-ranges."""
        self._curves[key].setVisible(on)
        self._dots[key].setVisible(on and self._history.hasData(key))
        self._updateDynamicYRange(panelIdx=0, builder=niceTempRange, cacheAttr='_lastTempRange')
        self._updateDynamicYRange(panelIdx=1, builder=niceRpmRange, cacheAttr='_lastRpmRange')
        self._updateDynamicYRange(panelIdx=3, builder=nicePowerRange, cacheAttr='_lastPowerRange')

    def _refresh(self) -> None:
        """Update visible curve slices, end markers, mode bands, Y-ranges, and scrollbar."""
        h = self._history
        if len(h) == 0:
            return
        self._applyView()
        ts = h.ts
        x0, x1 = self._plots[0].viewRange()[0]
        i0, i1 = h.visibleSlice(x0, x1)
        s0 = max(0, i0 - 2)
        s1 = min(len(h), max(s0 + 1, i1 + 2))
        tsVis = ts[s0:s1]

        for s in SERIES:
            latest = h.latest(s.key)
            prevVal = self._lastChipVal.get(s.key)
            if latest != prevVal:
                self._lastChipVal[s.key] = latest
                self._chips[s.key].setValue(latest)

            isOn = self._chips[s.key].isOn
            curve = self._curves[s.key]
            dot = self._dots[s.key]
            if not isOn:
                curve.setVisible(False)
                dot.setVisible(False)
                continue

            curve.setVisible(True)
            sliceKey = (s0, s1, len(h))
            if self._lastCurveSlice.get(s.key) != sliceKey:
                self._lastCurveSlice[s.key] = sliceKey
                curve.setData(tsVis, h.values(s.key)[s0:s1])
            if latest is None:
                dot.setVisible(False)
            else:
                dot.setData([float(ts[-1])], [latest])
                dot.setVisible(True)

        spans = h.modeSpans()
        spansKey = tuple(spans)
        if spansKey != self._lastShadesKey:
            self._lastShadesKey = spansKey
            for shade in self._shades:
                shade.setSpans(spans)
        else:
            for shade in self._shades:
                shade.update()

        self._updateDynamicYRange(panelIdx=0, builder=niceTempRange, cacheAttr='_lastTempRange')
        self._updateDynamicYRange(panelIdx=1, builder=niceRpmRange, cacheAttr='_lastRpmRange')
        self._updateDynamicYRange(panelIdx=3, builder=nicePowerRange, cacheAttr='_lastPowerRange')
        self._syncScrollBar()
        if self._tip.isVisible() and self._lastHoverPos is not None and self._crosshairs:
            hoveredX = float(self._crosshairs[0].value())
            self._lastHoverIdx = None
            self._showHover(hoveredX, self._lastHoverPos)

    def _onMouseMoved(self, scenePos: QtCore.QPointF) -> None:
        """Queue pending scene pointer coordinate for throttled hover processing."""
        if len(self._history) == 0:
            return
        self._pendingScenePos = QtCore.QPointF(scenePos)
        if not self._hoverTimer.isActive():
            self._hoverTimer.start()

    @QtCore.Slot()
    def _processPendingHover(self) -> None:
        """Resolve hovered subplot/sample and update crosshair and tooltip."""
        scenePos = self._pendingScenePos
        if scenePos is None or len(self._history) == 0:
            return
        for plot in self._plots:
            vb = plot.getViewBox()
            if vb.sceneBoundingRect().contains(scenePos):
                self._showHover(vb.mapSceneToView(scenePos).x(), self._view.mapFromScene(scenePos))
                return
        self._hideHover()

    def _showHover(self, x: float, at: QtCore.QPoint) -> None:
        """Position vertical crosshairs at nearest timestamp and update hover tooltip."""
        h = self._history
        i = h.indexNear(x)
        if i is None:
            return
        self._lastHoverPos = QtCore.QPoint(at)
        t = float(h.ts[i])
        for line in self._crosshairs:
            line.setPos(t)
            line.setVisible(True)
        if i == self._lastHoverIdx and self._tip.isVisible():
            return
        self._lastHoverIdx = i
        rows = []
        for s in SERIES:
            if not self._chips[s.key].isOn:
                continue
            v = float(h.values(s.key)[i])
            if np.isfinite(v):
                rows.append((s.color, s.fmt(v), s.name))
        modeLabel = h.modeNameAt(i).replace('_', ' ')
        header = f"{time.strftime('%H:%M:%S', time.localtime(t))}   {modeLabel}"
        self._tip.showRows(header, rows, at, self._view.rect())

    def _hideHover(self) -> None:
        """Hide crosshairs and tooltip and reset cached hover state."""
        self._pendingScenePos = None
        self._hoverTimer.stop()
        self._lastHoverIdx = None
        self._lastHoverPos = None
        for line in self._crosshairs:
            line.setVisible(False)
        self._tip.hide()
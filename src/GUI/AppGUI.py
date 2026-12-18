import os
import sys
from typing import Dict, List, Optional, Tuple
from PySide6 import QtCore, QtGui, QtWidgets
from Backend.AWCCThermal import AWCCThermal, NoAWCCWMIClass, CannotInstAWCCWMI
from Backend.AppProfileWatcher import AppProfileWatcher
from Backend.DetectHardware import DetectHardware
from Backend.SystemMetrics import SystemMetrics
from GUI.ThermalUnitWidget import ThermalUnitWidget
from GUI.GraphPanel import GraphPanel
from GUI.QGaugeTrayIcon import QGaugeTrayIcon
from GUI.HotKey import HotKey, G_MODE_KEY
from GUI.AppColors import Colors


class QPeriodic(QtCore.QObject):
    """Lightweight wrapper around QTimer for periodic callbacks."""

    def __init__(self, parent: Optional[QtCore.QObject], periodMs: int, callback) -> None:
        super().__init__(parent if isinstance(parent, QtCore.QObject) else None)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(periodMs)
        self._timer.timeout.connect(callback)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()


class QKeyPressEater(QtCore.QObject):
    """Event filter emitting sigEscapePressed when Escape is pressed."""
    sigEscapePressed = QtCore.Signal()

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.Type.KeyPress and isinstance(event, QtGui.QKeyEvent):
            if event.key() == QtCore.Qt.Key.Key_Escape:
                self.sigEscapePressed.emit()
                return True
        return super().eventFilter(obj, event)


class AboutDialog(QtWidgets.QDialog):
    """Built-in About dialog showing app info and thermal controls overview."""

    def __init__(self, version: str = "", parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("About Thermal Control Center")
        self.setMinimumWidth(340)
        layout = QtWidgets.QVBoxLayout(self)

        heading = f"Thermal Control Center v{version}" if version else "Thermal Control Center"
        title = QtWidgets.QLabel(f"<b>{heading}</b>")
        title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        desc = QtWidgets.QLabel(
            "Dell G-Series / Alienware Thermal & Fan Controller\n"
            "with real-time telemetry graphs and per-app auto-profiles."
        )
        desc.setWordWrap(True)
        desc.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        closeBtn = QtWidgets.QPushButton("Close")
        closeBtn.clicked.connect(self.accept)

        layout.addWidget(title)
        layout.addSpacing(6)
        layout.addWidget(desc)
        layout.addSpacing(12)
        layout.addWidget(closeBtn)


class AppProfilesDialog(QtWidgets.QDialog):
    """Built-in modal dialog for assigning thermal profiles to specific .exe names."""

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget],
        profiles: List[str],
        currentMap: Dict[str, str],
        runningExes: List[str],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configure App Profiles")
        self.resize(480, 360)
        self._profiles = list(profiles)
        self._map: Dict[str, str] = dict(currentMap)

        root = QtWidgets.QVBoxLayout(self)

        info = QtWidgets.QLabel(
            "Assign a thermal profile to automatically activate when an application is in the foreground:"
        )
        info.setWordWrap(True)
        root.addWidget(info)

        self._table = QtWidgets.QTableWidget(0, 2, self)
        self._table.setHorizontalHeaderLabels(["Executable (.exe)", "Thermal Profile"])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self._table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        root.addWidget(self._table, 1)

        addRow = QtWidgets.QHBoxLayout()
        self._exeCombo = QtWidgets.QComboBox(self)
        self._exeCombo.setEditable(True)
        self._exeCombo.lineEdit().setPlaceholderText("e.g. game.exe")
        for exe in runningExes:
            self._exeCombo.addItem(exe)

        self._profCombo = QtWidgets.QComboBox(self)
        self._profCombo.addItems(self._profiles)

        addBtn = QtWidgets.QPushButton("Add / Update")
        addBtn.clicked.connect(self._onAddOrUpdate)
        removeBtn = QtWidgets.QPushButton("Remove Selected")
        removeBtn.clicked.connect(self._onRemoveSelected)

        addRow.addWidget(self._exeCombo, 2)
        addRow.addWidget(self._profCombo, 1)
        addRow.addWidget(addBtn)
        addRow.addWidget(removeBtn)
        root.addLayout(addRow)

        btnBox = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        btnBox.accepted.connect(self.accept)
        btnBox.rejected.connect(self.reject)
        root.addWidget(btnBox)

        self._reloadTable()

    def _reloadTable(self) -> None:
        self._table.setRowCount(0)
        for exe, prof in sorted(self._map.items()):
            row = self._table.rowCount()
            self._table.insertRow(row)
            exeItem = QtWidgets.QTableWidgetItem(exe)
            exeItem.setFlags(exeItem.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
            profItem = QtWidgets.QTableWidgetItem(prof)
            profItem.setFlags(profItem.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
            self._table.setItem(row, 0, exeItem)
            self._table.setItem(row, 1, profItem)

    def _onAddOrUpdate(self) -> None:
        exe = self._exeCombo.currentText().strip().lower()
        if not exe:
            return
        if not exe.endswith(".exe"):
            exe += ".exe"
        prof = self._profCombo.currentText()
        if prof in self._profiles:
            self._map[exe] = prof
            self._reloadTable()

    def _onRemoveSelected(self) -> None:
        rows = sorted({idx.row() for idx in self._table.selectedIndexes()}, reverse=True)
        for r in rows:
            item = self._table.item(r, 0)
            if item:
                self._map.pop(item.text().strip().lower(), None)
        self._reloadTable()

    def resultMap(self) -> Dict[str, str]:
        return dict(self._map)


class MainWindow(QtWidgets.QMainWindow):
    """Main application window that minimizes to system tray when closed if tray is active."""

    def __init__(self, hideOnClose: bool = True) -> None:
        super().__init__()
        self._hideOnClose = hideOnClose
        self._forceQuit = False

    def allowQuit(self) -> None:
        self._forceQuit = True

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._hideOnClose and not self._forceQuit and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
            return
        super().closeEvent(event)


def errorExit(msg: str) -> None:
    """Display a critical error message box and exit with code 1."""
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    QtWidgets.QMessageBox.critical(None, "Thermal Control Center - Error", msg)
    sys.exit(1)


def runApp(startMinimized: bool = False, version: str = "") -> int:
    """Instantiate Qt application, AWCC thermal backend, and main GUI window."""
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(
        f"QWidget {{ background-color: {Colors.DARK_GREY.value}; color: {Colors.WHITE.value}; }}"
        f"QGroupBox {{ border: 1px solid {Colors.GREY.value}; border-radius: 4px; margin-top: 8px; padding: 10px 8px 8px 8px; }}"
        f"QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}"
        f"QRadioButton {{ spacing: 7px; padding: 2px 4px 2px 2px; }}"
        f"QRadioButton::indicator {{ width: 12px; height: 12px; border-radius: 7px; border: 1.5px solid #9c9c9c; background-color: {Colors.DARK_GREY.value}; }}"
        f"QRadioButton::indicator:hover {{ border-color: {Colors.WHITE.value}; }}"
        f"QRadioButton::indicator:checked {{ border: 1.5px solid {Colors.BLUE.value}; background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.45, fx:0.5, fy:0.5, stop:0 {Colors.BLUE.value}, stop:0.65 {Colors.BLUE.value}, stop:0.75 {Colors.DARK_GREY.value}, stop:1 {Colors.DARK_GREY.value}); }}"
        f"QPushButton {{ background-color: #2c2c2c; border: 1px solid {Colors.GREY.value}; border-radius: 4px; padding: 4px 10px; }}"
        f"QPushButton:hover {{ border-color: {Colors.WHITE.value}; }}"
        f"QPushButton:checked {{ background-color: {Colors.BLUE.value}; border-color: {Colors.BLUE.value}; }}"
        f"QMenuBar, QMenu {{ background-color: {Colors.DARK_GREY.value}; color: {Colors.WHITE.value}; }}"
        f"QMenu::item:selected {{ background-color: {Colors.BLUE.value}; }}"
    )

    try:
        awcc = AWCCThermal()
    except (NoAWCCWMIClass, CannotInstAWCCWMI) as ex:
        errorExit(str(ex))
        return 1
    except Exception as ex:
        errorExit(f"Failed to initialize AWCC WMI backend:\n{ex}")
        return 1

    gui: Optional[AppGUI] = None
    try:
        gui = AppGUI(awcc=awcc, app=app, startMinimized=bool(startMinimized), version=version)
        return app.exec()
    finally:
        if gui is not None:
            gui._destroy()


class AppGUI(QtCore.QObject):
    gModeKeyPressed = QtCore.Signal()

    TEMP_UPD_PERIOD_MS = 1000
    FAN_MIN_MAX = (0, 6500)
    FAN_MAX_SLIDER = 100
    FAN_SLIDER_STEP = 10
    GPU_TEMP_MIN_MAX = (0, 110)
    GPU_TEMP_LIMITS = (70, 85)
    CPU_TEMP_MIN_MAX = (0, 115)
    CPU_TEMP_LIMITS = (75, 95)
    OVERHEAT_DWELL_SEC = 5
    OVERHEAT_COOLDOWN_SEC = 60.0
    OVERHEAT_HYSTERESIS_C = 5
    WMI_STALE_STREAK_LIMIT = 3
    PROFILE_TO_MODE: Dict[str, AWCCThermal.ModeType] = {
        'Balanced': AWCCThermal.Mode.Balanced,
        'Quiet': AWCCThermal.Mode.Quiet,
        'Battery': AWCCThermal.Mode.Battery,
        'G-Mode': AWCCThermal.Mode.G_Mode,
        'Custom': AWCCThermal.Mode.Custom,
    }
    MODE_TO_PROFILE: Dict[AWCCThermal.ModeType, str] = {v: k for k, v in PROFILE_TO_MODE.items()}

    def __init__(
        self,
        awcc: AWCCThermal,
        app: QtWidgets.QApplication,
        startMinimized: bool = False,
        version: str = "",
    ) -> None:
        """Initialize main window, background WMI poller, presets, graphs, and tray icon."""
        super().__init__(app)
        self._awcc = awcc
        self._app = app
        self._version = version
        self._destroyed = False
        self.gModeHotKey: Optional[HotKey] = None
        self._updateGaugesTask: Optional[QPeriodic] = None
        self._lastSetThermalMode: Optional[AWCCThermal.ModeType] = None
        self._customFanSpeed: int = self.FAN_MAX_SLIDER // 2
        self._autoProfileEnabled: bool = False
        self._appProfileMap: Dict[str, str] = {}
        self._autoSwitchedByApp: Optional[str] = None
        self._manualOverrideExe: Optional[str] = None
        self._lastModeVal: Optional[str] = None
        self._themeName: str = "Stealth"
        self._lastTrayState: Optional[Tuple[Optional[int], Optional[int], str, str]] = None
        self._latestThermal: Tuple[Optional[int], Optional[int], Optional[int], Optional[int]] = (None, None, None, None)
        self._thermalPollBusy: bool = False
        self._bgAwcc: Optional[AWCCThermal] = None
        self._bgComInitialized: bool = False
        self._thermalThread: Optional[QtCore.QThread] = None
        self._thermalTimer: Optional[QtCore.QTimer] = None
        self._bgConsecutiveEmptyPolls: int = 0
        self._lastApplyAttemptTime: float = 0.0
        self._overheatAlertsEnabled: bool = True
        self._cpuOverheatThreshold: int = self.CPU_TEMP_LIMITS[1]
        self._gpuOverheatThreshold: int = self.GPU_TEMP_LIMITS[1]
        self._cpuHighSec: int = 0
        self._gpuHighSec: int = 0
        self._cpuAlertLatched: bool = False
        self._gpuAlertLatched: bool = False
        self._lastCpuAlertTime: float = 0.0
        self._lastGpuAlertTime: float = 0.0

        trayAvailable = QtWidgets.QSystemTrayIcon.isSystemTrayAvailable()
        self.window = MainWindow(hideOnClose=trayAvailable)
        title = f"Thermal Control Center v{version}" if version else "Thermal Control Center"
        self.window.setWindowTitle(title)
        self.window.setWindowFlag(QtCore.Qt.WindowType.WindowMaximizeButtonHint, True)

        if hasattr(sys, "_MEIPASS"):
            basePath = sys._MEIPASS
        else:
            basePath = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        iconPath = os.path.join(basePath, "assets", "tcc-g15.ico")
        fallbackIcon = self._app.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_ComputerIcon)
        appIcon = QtGui.QIcon(iconPath) if os.path.exists(iconPath) else fallbackIcon
        self.window.setWindowIcon(appIcon)

        self.settings = QtCore.QSettings("tcc-g15", "tcc-g15")
        self._profileWatcher = AppProfileWatcher()

        # System tray setup using QGaugeTrayIcon QPixmap renderer
        self._trayIcon: Optional[QtWidgets.QSystemTrayIcon] = None
        self._trayGaugePixmap: Optional[QGaugeTrayIcon] = None
        self._trayModeActions: Dict[str, QtGui.QAction] = {}
        if trayAvailable:
            try:
                self._trayGaugePixmap = QGaugeTrayIcon((self.CPU_TEMP_LIMITS, self.GPU_TEMP_LIMITS))
                self._trayIcon = QtWidgets.QSystemTrayIcon(self.window)
                self._trayIcon.setIcon(appIcon)
                self._trayIcon.setToolTip(title)

                trayMenu = QtWidgets.QMenu(self.window)
                showAction = trayMenu.addAction("Show Window")
                showAction.triggered.connect(self._showFromTray)
                trayMenu.addSeparator()

                for modeVal in ['Balanced', 'Quiet', 'Battery', 'G-Mode', 'Custom']:
                    act = trayMenu.addAction(modeVal)
                    act.setCheckable(True)
                    act.triggered.connect(lambda _checked=False, m=modeVal: self._onTrayModePicked(m))
                    self._trayModeActions[modeVal] = act

                trayMenu.addSeparator()
                quitAction = trayMenu.addAction("Quit")
                quitAction.triggered.connect(self._quitFromTray)

                self._trayIcon.setContextMenu(trayMenu)
                self._trayIcon.activated.connect(self._onTrayActivated)
                self._trayIcon.show()
            except Exception as ex:
                print(f"Tray icon init skipped: {ex}")
                self._trayIcon = None

        self._app.aboutToQuit.connect(self._destroy)

        menuBar = self.window.menuBar()
        viewMenu = menuBar.addMenu("View")
        self._themeActions: Dict[str, QtGui.QAction] = {}
        for tName in ("Stealth", "G-Series"):
            tAct = QtGui.QAction(f"Theme: {tName}", self.window)
            tAct.setCheckable(True)
            tAct.triggered.connect(lambda _checked=False, name=tName: self._onThemePicked(name))
            viewMenu.addAction(tAct)
            self._themeActions[tName] = tAct

        helpMenu = menuBar.addMenu("Help")
        aboutAction = QtGui.QAction("About", self.window)
        aboutAction.triggered.connect(self._showAboutDialog)
        helpMenu.addAction(aboutAction)
        helpMenu.addSeparator()
        exitAction = QtGui.QAction("Quit Application", self.window)
        exitAction.triggered.connect(self._quitFromTray)
        helpMenu.addAction(exitAction)

        mainWidget = QtWidgets.QWidget(self.window)
        self.window.setCentralWidget(mainWidget)

        mainGrid = QtWidgets.QGridLayout()
        mainWidget.setLayout(mainGrid)

        hw = None
        try:
            hw = DetectHardware()
        except Exception:
            hw = None

        gpuName = None
        cpuName = None
        if hw is not None:
            try:
                gpuName = hw.getHardwareName(DetectHardware.GPUFanIdx)
            except Exception:
                pass
            try:
                cpuName = hw.getHardwareName(DetectHardware.CPUFanIdx)
            except Exception:
                pass

        self._gpuWidget = ThermalUnitWidget(
            mainWidget,
            self.GPU_TEMP_MIN_MAX,
            self.GPU_TEMP_LIMITS,
            self.FAN_MIN_MAX,
            (self.FAN_MAX_SLIDER, self.FAN_SLIDER_STEP),
        )
        self._gpuWidget.setTitle(gpuName or "GPU")

        self._cpuWidget = ThermalUnitWidget(
            mainWidget,
            self.CPU_TEMP_MIN_MAX,
            self.CPU_TEMP_LIMITS,
            self.FAN_MIN_MAX,
            (self.FAN_MAX_SLIDER, self.FAN_SLIDER_STEP),
        )
        self._cpuWidget.setTitle(cpuName or "CPU")

        mainGrid.addWidget(self._gpuWidget, 0, 0, QtCore.Qt.AlignTop)
        mainGrid.addWidget(self._cpuWidget, 0, 1, QtCore.Qt.AlignTop)

        self._gpuWidget.speedSliderChanged(self._setFansSpeed)
        self._cpuWidget.speedSliderChanged(self._setFansSpeed)

        # Graph panel (canvas + controls separated for left/right column swap)
        self._graphPanel = GraphPanel(mainWidget, metrics=SystemMetrics(pollDisk=False))
        self._graphPanel.rangeChanged.connect(self._onGraphRangeChanged)

        # Bottom-left: graph range controls & series toggle chips
        self.graphControlsBox = QtWidgets.QGroupBox("Graph controls & series", mainWidget)
        graphCtrlLayout = QtWidgets.QVBoxLayout()
        graphCtrlLayout.addWidget(self._graphPanel.controlsWidget)
        self.graphControlsBox.setLayout(graphCtrlLayout)
        mainGrid.addWidget(self.graphControlsBox, 1, 0, 1, 2, QtCore.Qt.AlignTop)

        # Top-right: horizontal thermal profile selector & auto-profile controls
        self.modeGroupBox = QtWidgets.QGroupBox("Thermal profile", mainWidget)
        modeLayout = QtWidgets.QHBoxLayout()
        modeLayout.setContentsMargins(6, 4, 6, 4)
        modeLayout.setSpacing(10)
        self.modeGroupBox.setLayout(modeLayout)
        mainGrid.addWidget(self.modeGroupBox, 0, 2, QtCore.Qt.AlignTop)

        self.radioButtons: Dict[str, QtWidgets.QRadioButton] = {}
        for modeVal in ['Balanced', 'Quiet', 'Battery', 'G-Mode', 'Custom']:
            rb = QtWidgets.QRadioButton(modeVal)
            rb.toggled.connect(self._onRadioButtonToggled)
            modeLayout.addWidget(rb)
            self.radioButtons[modeVal] = rb

        modeLayout.addStretch(1)

        self.autoProfileBtn = QtWidgets.QPushButton("Auto-Profile: OFF")
        self.autoProfileBtn.setCheckable(True)
        self.autoProfileBtn.clicked.connect(self._onAutoProfileBtnClicked)
        modeLayout.addWidget(self.autoProfileBtn)

        self.configureAppsBtn = QtWidgets.QPushButton("Configure App Profiles...")
        self.configureAppsBtn.clicked.connect(self._openAppProfilesDialog)
        modeLayout.addWidget(self.configureAppsBtn)

        # Bottom-right: 2x2 graphs & timeline scrollbar
        mainGrid.addWidget(self._graphPanel, 1, 2)
        mainGrid.setColumnStretch(2, 1)
        mainGrid.setRowStretch(1, 1)

        self._loadAppSettings()
        self._updateAutoProfileBtnStyle()
        self._startThermalPollThread()

        self._updateGaugesTask = QPeriodic(self, self.TEMP_UPD_PERIOD_MS, self.updateAppState)
        self.updateAppState()
        self._updateGaugesTask.start()

        try:
            self.gModeKeyPressed.connect(self._toggleGMode)
            self.gModeHotKey = HotKey(G_MODE_KEY, self.gModeKeyPressed)
            self.gModeHotKey.start()
        except Exception as ex:
            print(f"Hotkey listener skipped: {ex}")

        keyPressEater = QKeyPressEater(self.window)
        keyPressEater.sigEscapePressed.connect(self.window.close)
        self.window.installEventFilter(keyPressEater)

        if startMinimized and self._trayIcon is not None:
            self.window.hide()
        else:
            self.window.show()

    def _onGraphRangeChanged(self, _label: str) -> None:
        """Persist updated graph time range whenever the user picks a range."""
        self._saveAppSettings()

    def _updateAutoProfileBtnStyle(self) -> None:
        """Sync Auto-Profile button text and checked state with `_autoProfileEnabled`."""
        if not hasattr(self, "autoProfileBtn"):
            return
        self.autoProfileBtn.blockSignals(True)
        self.autoProfileBtn.setChecked(self._autoProfileEnabled)
        self.autoProfileBtn.setText("Auto-Profile: ON" if self._autoProfileEnabled else "Auto-Profile: OFF")
        self.autoProfileBtn.blockSignals(False)

    def _onAutoProfileBtnClicked(self, checked: bool) -> None:
        """Toggle automatic foreground app profile switching."""
        self._autoProfileEnabled = bool(checked)
        self._manualOverrideExe = None
        self._autoSwitchedByApp = None
        self._updateAutoProfileBtnStyle()
        self._saveAppSettings()
        if self._autoProfileEnabled:
            self._evaluateAutoProfile()

    def _openAppProfilesDialog(self) -> None:
        """Open dialog to configure per-executable thermal profile rules."""
        runningExes = AppProfileWatcher.listRunningUserExes()
        dlg = AppProfilesDialog(
            self.window,
            profiles=list(self.PROFILE_TO_MODE.keys()),
            currentMap=self._appProfileMap,
            runningExes=runningExes,
        )
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self._appProfileMap = dlg.resultMap()
            self._manualOverrideExe = None
            self._autoSwitchedByApp = None
            self._saveAppSettings()
            if self._autoProfileEnabled:
                self._evaluateAutoProfile()

    def _evaluateAutoProfile(self) -> None:
        """Apply profile mapped to the current foreground executable when auto-profile is enabled."""
        if not self._autoProfileEnabled or not self._appProfileMap:
            return
        fgExe = self._profileWatcher.getForegroundExe()
        if not fgExe:
            return
        mappedProfile = self._appProfileMap.get(fgExe)
        if mappedProfile and mappedProfile in self.PROFILE_TO_MODE:
            if self._manualOverrideExe == fgExe:
                return
            self._manualOverrideExe = None
            if self._currentSelectedModeName() != mappedProfile:
                self._setModeProgrammatically(mappedProfile)
                self._saveAppSettings(activeModeName=mappedProfile)
            self._autoSwitchedByApp = fgExe
        else:
            self._manualOverrideExe = None
            if self._autoSwitchedByApp is not None:
                self._autoSwitchedByApp = None
                if self._currentSelectedModeName() != "Balanced":
                    self._setModeProgrammatically("Balanced")
                    self._saveAppSettings(activeModeName="Balanced")

    def _toggleGMode(self) -> None:
        """Toggle between G-Mode and Balanced when hotkey is pressed."""
        nextMode = "Balanced" if self._currentSelectedModeName() == "G-Mode" else "G-Mode"
        self._setModeProgrammatically(nextMode)
        self._saveAppSettings(activeModeName=nextMode)

    def _startThermalPollThread(self) -> None:
        """Start background thread for WMI sensor/fan polling with thread-local COM AWCC instance."""
        self._thermalThread = QtCore.QThread()
        self._thermalTimer = QtCore.QTimer()
        self._thermalTimer.setInterval(self.TEMP_UPD_PERIOD_MS)
        self._thermalTimer.moveToThread(self._thermalThread)
        self._thermalThread.started.connect(self._initThermalWorker, QtCore.Qt.DirectConnection)
        self._thermalThread.started.connect(self._thermalTimer.start)
        self._thermalThread.finished.connect(self._cleanupThermalWorker, QtCore.Qt.DirectConnection)
        self._thermalTimer.timeout.connect(self._pollThermalInBackground, QtCore.Qt.DirectConnection)
        self._thermalThread.start()

    @QtCore.Slot()
    def _initThermalWorker(self) -> None:
        """Initialize COM and create a thread-local AWCCThermal WMI instance on the worker thread."""
        try:
            import pythoncom  # type: ignore
            pythoncom.CoInitialize()
            self._bgComInitialized = True
        except Exception:
            self._bgComInitialized = False
        try:
            self._bgAwcc = AWCCThermal()
            self._bgConsecutiveEmptyPolls = 0
        except Exception as ex:
            print(f"Background AWCC WMI init failed: {ex}")
            self._bgAwcc = None

    @QtCore.Slot()
    def _cleanupThermalWorker(self) -> None:
        """Release thread-local AWCCThermal instance and uninitialize COM on worker thread exit."""
        self._bgAwcc = None
        self._bgConsecutiveEmptyPolls = 0
        if self._bgComInitialized:
            try:
                import pythoncom  # type: ignore
                pythoncom.CoUninitialize()
            except Exception:
                pass
            self._bgComInitialized = False

    @QtCore.Slot()
    def _pollThermalInBackground(self) -> None:
        """Read GPU/CPU temperatures and fan RPMs off the UI thread, recovering stale WMI sessions."""
        if self._thermalPollBusy or self._destroyed:
            return
        self._thermalPollBusy = True
        try:
            if self._bgAwcc is None:
                self._bgAwcc = AWCCThermal()
            gpuTemp = self._bgAwcc.getFanRelatedTemp(self._bgAwcc.GPUFanIdx)
            gpuRPM = self._bgAwcc.getFanRPM(self._bgAwcc.GPUFanIdx)
            cpuTemp = self._bgAwcc.getFanRelatedTemp(self._bgAwcc.CPUFanIdx)
            cpuRPM = self._bgAwcc.getFanRPM(self._bgAwcc.CPUFanIdx)

            if all(v is None for v in (gpuTemp, gpuRPM, cpuTemp, cpuRPM)):
                self._bgConsecutiveEmptyPolls += 1
                if self._bgConsecutiveEmptyPolls >= self.WMI_STALE_STREAK_LIMIT:
                    print("AWCC WMI returned empty readings across ticks; reconnecting session...")
                    if not self._bgAwcc.reconnect():
                        self._bgAwcc = None
                    self._bgConsecutiveEmptyPolls = 0
            else:
                self._bgConsecutiveEmptyPolls = 0
                self._latestThermal = (gpuTemp, gpuRPM, cpuTemp, cpuRPM)
        except Exception as ex:
            print(f"Thermal poll error: {ex}")
            self._bgConsecutiveEmptyPolls = 0
            self._bgAwcc = None
        finally:
            self._thermalPollBusy = False

    def _readLatestThermal(self) -> Tuple[Optional[int], Optional[int], Optional[int], Optional[int]]:
        """Return latest background thermal sample, falling back to direct read if empty."""
        if self._latestThermal == (None, None, None, None):
            try:
                gpuTemp = self._awcc.getFanRelatedTemp(self._awcc.GPUFanIdx)
                gpuRPM = self._awcc.getFanRPM(self._awcc.GPUFanIdx)
                cpuTemp = self._awcc.getFanRelatedTemp(self._awcc.CPUFanIdx)
                cpuRPM = self._awcc.getFanRPM(self._awcc.CPUFanIdx)
                self._latestThermal = (gpuTemp, gpuRPM, cpuTemp, cpuRPM)
            except Exception:
                pass
        return self._latestThermal

    def _loadAppSettings(self) -> None:
        """Load persisted profile, auto-profile rules, custom fan speed, and graph range."""
        savedMode = str(self.settings.value("thermalProfile", "Balanced"))
        if savedMode not in self.PROFILE_TO_MODE:
            savedMode = "Balanced"

        savedCustomSpeed = self.settings.value("customFanSpeed", self.FAN_MAX_SLIDER // 2)
        try:
            self._customFanSpeed = max(0, min(self.FAN_MAX_SLIDER, int(savedCustomSpeed)))
        except Exception:
            self._customFanSpeed = self.FAN_MAX_SLIDER // 2

        self._gpuWidget.setSpeedSlider(self._customFanSpeed)
        self._cpuWidget.setSpeedSlider(self._customFanSpeed)

        self._autoProfileEnabled = str(self.settings.value("autoProfileEnabled", "false")).lower() == "true"
        self._overheatAlertsEnabled = str(self.settings.value("overheatAlertsEnabled", "true")).lower() == "true"
        savedTheme = str(self.settings.value("themeName", "Stealth"))
        self._themeName = savedTheme if savedTheme in ("Stealth", "G-Series") else "Stealth"
        self._applyTheme(self._themeName, save=False)

        try:
            self._cpuOverheatThreshold = int(self.settings.value("cpuOverheatThreshold", self.CPU_TEMP_LIMITS[1]))
        except Exception:
            self._cpuOverheatThreshold = self.CPU_TEMP_LIMITS[1]

        try:
            self._gpuOverheatThreshold = int(self.settings.value("gpuOverheatThreshold", self.GPU_TEMP_LIMITS[1]))
        except Exception:
            self._gpuOverheatThreshold = self.GPU_TEMP_LIMITS[1]

        rawMap = self.settings.value("appProfileMap", {})
        parsedMap: Dict[str, str] = {}
        if isinstance(rawMap, dict):
            for k, v in rawMap.items():
                exeKey = str(k).strip().lower()
                profVal = str(v).strip()
                if exeKey and profVal in self.PROFILE_TO_MODE:
                    parsedMap[exeKey] = profVal
        self._appProfileMap = parsedMap

        savedRange = str(self.settings.value("graphRange", ""))
        if savedRange:
            self._graphPanel.setRangeByLabel(savedRange)

        self._setModeProgrammatically(savedMode)

    def _saveAppSettings(self, activeModeName: Optional[str] = None) -> None:
        """Persist current profile and user configuration to QSettings."""
        modeToSave = activeModeName if activeModeName in self.PROFILE_TO_MODE else self._currentSelectedModeName()
        self.settings.setValue("thermalProfile", modeToSave)
        self.settings.setValue("customFanSpeed", self._customFanSpeed)
        self.settings.setValue("autoProfileEnabled", self._autoProfileEnabled)
        self.settings.setValue("overheatAlertsEnabled", self._overheatAlertsEnabled)
        self.settings.setValue("cpuOverheatThreshold", self._cpuOverheatThreshold)
        self.settings.setValue("gpuOverheatThreshold", self._gpuOverheatThreshold)
        self.settings.setValue("appProfileMap", self._appProfileMap)
        self.settings.setValue("themeName", self._themeName)
        rng = self._graphPanel.rangeLabel()
        if rng:
            self.settings.setValue("graphRange", rng)

    def _onThemePicked(self, themeName: str) -> None:
        """Switch UI/tray accent theme and persist preference."""
        self._applyTheme(themeName, save=True)

    def _applyTheme(self, themeName: str, save: bool = True) -> None:
        """Update theme selection state, tray badge color cue, and persisted setting."""
        resolved = themeName if themeName in ("Stealth", "G-Series") else "Stealth"
        self._themeName = resolved
        for name, act in getattr(self, "_themeActions", {}).items():
            act.setChecked(name == resolved)
        if resolved == "G-Series":
            self._app.setStyleSheet(
                f"QWidget {{ background-color: #1b1e24; color: #f2f5f8; }}"
                f"QGroupBox {{ border: 1px solid #3e4756; border-radius: 4px; margin-top: 8px; padding: 10px 8px 8px 8px; }}"
                f"QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}"
                f"QRadioButton {{ spacing: 7px; padding: 2px 4px 2px 2px; }}"
                f"QRadioButton::indicator {{ width: 12px; height: 12px; border-radius: 7px; border: 1.5px solid #9aa5b4; background-color: #1b1e24; }}"
                f"QRadioButton::indicator:hover {{ border-color: #f2f5f8; }}"
                f"QRadioButton::indicator:checked {{ border: 1.5px solid #2ea8ff; background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.45, fx:0.5, fy:0.5, stop:0 #2ea8ff, stop:0.65 #2ea8ff, stop:0.75 #1b1e24, stop:1 #1b1e24); }}"
                f"QPushButton {{ background-color: #242933; border: 1px solid #3e4756; border-radius: 4px; padding: 4px 10px; }}"
                f"QPushButton:hover {{ border-color: #f2f5f8; }}"
                f"QPushButton:checked {{ background-color: #2ea8ff; border-color: #2ea8ff; }}"
                f"QMenuBar, QMenu {{ background-color: #1b1e24; color: #f2f5f8; }}"
                f"QMenu::item:selected {{ background-color: #2ea8ff; }}"
            )
        else:
            self._app.setStyleSheet(
                f"QWidget {{ background-color: {Colors.DARK_GREY.value}; color: {Colors.WHITE.value}; }}"
                f"QGroupBox {{ border: 1px solid {Colors.GREY.value}; border-radius: 4px; margin-top: 8px; padding: 10px 8px 8px 8px; }}"
                f"QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}"
                f"QRadioButton {{ spacing: 7px; padding: 2px 4px 2px 2px; }}"
                f"QRadioButton::indicator {{ width: 12px; height: 12px; border-radius: 7px; border: 1.5px solid #9c9c9c; background-color: {Colors.DARK_GREY.value}; }}"
                f"QRadioButton::indicator:hover {{ border-color: {Colors.WHITE.value}; }}"
                f"QRadioButton::indicator:checked {{ border: 1.5px solid {Colors.BLUE.value}; background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.45, fx:0.5, fy:0.5, stop:0 {Colors.BLUE.value}, stop:0.65 {Colors.BLUE.value}, stop:0.75 {Colors.DARK_GREY.value}, stop:1 {Colors.DARK_GREY.value}); }}"
                f"QPushButton {{ background-color: #2c2c2c; border: 1px solid {Colors.GREY.value}; border-radius: 4px; padding: 4px 10px; }}"
                f"QPushButton:hover {{ border-color: {Colors.WHITE.value}; }}"
                f"QPushButton:checked {{ background-color: {Colors.BLUE.value}; border-color: {Colors.BLUE.value}; }}"
                f"QMenuBar, QMenu {{ background-color: {Colors.DARK_GREY.value}; color: {Colors.WHITE.value}; }}"
                f"QMenu::item:selected {{ background-color: {Colors.BLUE.value}; }}"
            )
        if save:
            self._saveAppSettings()

    def _currentSelectedModeName(self) -> str:
        """Return currently checked thermal profile radio button name, defaulting to Balanced."""
        for name, rb in self.radioButtons.items():
            if rb.isChecked():
                return name
        return "Balanced"

    def _setModeProgrammatically(self, modeVal: str) -> None:
        """Select a thermal profile radio button without triggering manual override logic."""
        target = modeVal if modeVal in self.radioButtons else "Balanced"
        for name, rb in self.radioButtons.items():
            rb.blockSignals(True)
            rb.setChecked(name == target)
            rb.blockSignals(False)
        for name, act in self._trayModeActions.items():
            act.blockSignals(True)
            act.setChecked(name == target)
            act.blockSignals(False)
        self._applySelectedMode(target, save=False)

    def _onRadioButtonToggled(self, checked: bool) -> None:
        """Handle manual thermal profile selection from the main window radio buttons."""
        if not checked:
            return
        senderRb = self.sender()
        selectedName: Optional[str] = None
        for name, rb in self.radioButtons.items():
            if rb is senderRb:
                selectedName = name
                break
        if selectedName is None:
            return

        for name, act in self._trayModeActions.items():
            act.blockSignals(True)
            act.setChecked(name == selectedName)
            act.blockSignals(False)

        if self._autoProfileEnabled and self._autoSwitchedByApp is not None:
            fgExe = self._profileWatcher.getForegroundExe()
            if fgExe and fgExe in self._appProfileMap and self._appProfileMap[fgExe] != selectedName:
                self._manualOverrideExe = fgExe
                self._autoSwitchedByApp = None

        self._applySelectedMode(selectedName, save=True)

    def _onTrayModePicked(self, modeVal: str) -> None:
        """Handle thermal profile selection from the system tray context menu."""
        if modeVal not in self.radioButtons:
            return
        for name, rb in self.radioButtons.items():
            rb.blockSignals(True)
            rb.setChecked(name == modeVal)
            rb.blockSignals(False)
        for name, act in self._trayModeActions.items():
            act.blockSignals(True)
            act.setChecked(name == modeVal)
            act.blockSignals(False)

        if self._autoProfileEnabled and self._autoSwitchedByApp is not None:
            fgExe = self._profileWatcher.getForegroundExe()
            if fgExe and fgExe in self._appProfileMap and self._appProfileMap[fgExe] != modeVal:
                self._manualOverrideExe = fgExe
                self._autoSwitchedByApp = None

        self._applySelectedMode(modeVal, save=True)

    def _onTrayActivated(self, reason: QtWidgets.QSystemTrayIcon.ActivationReason) -> None:
        """Restore the window on double-click on the tray icon."""
        if reason == QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick:
            self._showFromTray()

    def _applySelectedMode(self, modeVal: str, save: bool = True) -> None:
        """Apply AWCC thermal mode or custom fan speed with resilient fallback after sleep/wake."""
        isCustom = modeVal == "Custom"
        self._gpuWidget.setCustomSliderVisible(isCustom)
        self._cpuWidget.setCustomSliderVisible(isCustom)

        if isCustom:
            self._lastSetThermalMode = AWCCThermal.Mode.Custom
            self._setFansSpeed()
        else:
            awccMode = self.PROFILE_TO_MODE.get(modeVal, AWCCThermal.Mode.Balanced)
            now = float(QtCore.QDateTime.currentSecsSinceEpoch())
            if self._lastSetThermalMode != awccMode or (now - self._lastApplyAttemptTime) >= 5.0:
                self._lastApplyAttemptTime = now
                applied = False
                try:
                    applied = self._awcc.setMode(awccMode)
                except Exception as ex:
                    print(f"setMode({modeVal}) failed: {ex}")
                    applied = False

                if not applied:
                    # Attempt WMI reconnect once (common after sleep/wake) before retrying
                    try:
                        if self._awcc.reconnect():
                            applied = self._awcc.setMode(awccMode)
                    except Exception as ex:
                        print(f"setMode({modeVal}) retry failed: {ex}")
                        applied = False

                if applied:
                    self._lastSetThermalMode = awccMode

        if save:
            self._saveAppSettings(activeModeName=modeVal)

    def _setFansSpeed(self) -> None:
        """Apply custom fan speed percentage to GPU and CPU fans with WMI reconnect fallback."""
        gpuSpeed = self._gpuWidget.getSpeedSlider()
        cpuSpeed = self._cpuWidget.getSpeedSlider()
        self._customFanSpeed = gpuSpeed
        try:
            okGpu = self._awcc.setFanSpeed(AWCCThermal.GPUFanIdx, gpuSpeed)
            okCpu = self._awcc.setFanSpeed(AWCCThermal.CPUFanIdx, cpuSpeed)
            if not (okGpu and okCpu) and self._awcc.reconnect():
                self._awcc.setFanSpeed(AWCCThermal.GPUFanIdx, gpuSpeed)
                self._awcc.setFanSpeed(AWCCThermal.CPUFanIdx, cpuSpeed)
        except Exception as ex:
            print(f"Set fan speed skipped: {ex}")
        self._saveAppSettings(activeModeName="Custom")

    def _evaluateOverheatAlerts(self, cpuTemp: Optional[int], gpuTemp: Optional[int]) -> None:
        """Track sustained high temps and emit tray warnings without spamming on spikes."""
        if not self._overheatAlertsEnabled:
            self._cpuHighSec = 0
            self._gpuHighSec = 0
            self._cpuAlertLatched = False
            self._gpuAlertLatched = False
            return

        now = QtCore.QDateTime.currentSecsSinceEpoch()
        stepSec = max(1, int(round(self.TEMP_UPD_PERIOD_MS / 1000.0)))

        # CPU dwell & hysteresis check
        if cpuTemp is None:
            self._cpuHighSec = 0
        elif cpuTemp >= self._cpuOverheatThreshold:
            self._cpuHighSec += stepSec
            if (
                self._cpuHighSec >= self.OVERHEAT_DWELL_SEC
                and not self._cpuAlertLatched
                and (now - self._lastCpuAlertTime) >= self.OVERHEAT_COOLDOWN_SEC
            ):
                self._cpuAlertLatched = True
                self._lastCpuAlertTime = float(now)
                self._emitOverheatNotification(
                    "High CPU Temperature",
                    f"CPU has stayed at {cpuTemp}°C (threshold {self._cpuOverheatThreshold}°C) for {self._cpuHighSec}s.",
                )
        elif cpuTemp <= (self._cpuOverheatThreshold - self.OVERHEAT_HYSTERESIS_C):
            self._cpuHighSec = 0
            self._cpuAlertLatched = False
        else:
            self._cpuHighSec = 0

        # GPU dwell & hysteresis check
        if gpuTemp is None:
            self._gpuHighSec = 0
        elif gpuTemp >= self._gpuOverheatThreshold:
            self._gpuHighSec += stepSec
            if (
                self._gpuHighSec >= self.OVERHEAT_DWELL_SEC
                and not self._gpuAlertLatched
                and (now - self._lastGpuAlertTime) >= self.OVERHEAT_COOLDOWN_SEC
            ):
                self._gpuAlertLatched = True
                self._lastGpuAlertTime = float(now)
                self._emitOverheatNotification(
                    "High GPU Temperature",
                    f"GPU has stayed at {gpuTemp}°C (threshold {self._gpuOverheatThreshold}°C) for {self._gpuHighSec}s.",
                )
        elif gpuTemp <= (self._gpuOverheatThreshold - self.OVERHEAT_HYSTERESIS_C):
            self._gpuHighSec = 0
            self._gpuAlertLatched = False
        else:
            self._gpuHighSec = 0

    def _emitOverheatNotification(self, title: str, message: str) -> None:
        """Send a system tray warning message when available, with a console fallback."""
        print(f"[Overheat Alert] {title}: {message}")
        if self._trayIcon is not None and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            try:
                self._trayIcon.showMessage(
                    title,
                    message,
                    QtWidgets.QSystemTrayIcon.MessageIcon.Warning,
                    6000,
                )
            except Exception as ex:
                print(f"Tray alert notification skipped: {ex}")

    def _showAboutDialog(self) -> None:
        """Show About dialog."""
        dlg = AboutDialog(self._version, self.window)
        dlg.exec()

    def _showFromTray(self) -> None:
        """Restore and raise main window from system tray."""
        self.window.showNormal()
        self.window.activateWindow()
        self.window.raise_()

    def _quitFromTray(self) -> None:
        """Persist settings, tear down background threads, and quit application cleanly."""
        self._saveAppSettings()
        self.window.allowQuit()
        self._destroy()
        try:
            self._app.closeAllWindows()
        except Exception:
            pass
        self._app.quit()

    def updateAppState(self) -> None:
        """Update gauges, graph history, auto-profiles, and tray icon on each tick."""
        self._evaluateAutoProfile()

        gpuTemp, gpuRPM, cpuTemp, cpuRPM = self._readLatestThermal()
        self._evaluateOverheatAlerts(cpuTemp=cpuTemp, gpuTemp=gpuTemp)

        if gpuTemp is not None:
            self._gpuWidget.setTemp(gpuTemp)
        if gpuRPM is not None:
            self._gpuWidget.setFanRPM(gpuRPM)
        if cpuTemp is not None:
            self._cpuWidget.setTemp(cpuTemp)
        if cpuRPM is not None:
            self._cpuWidget.setFanRPM(cpuRPM)

        modeVal = self._currentSelectedModeName()
        if modeVal != self._lastModeVal:
            self._lastModeVal = modeVal
            self.modeGroupBox.setTitle(f"Thermal profile ({modeVal})")

        self._graphPanel.addSample(
            cpuTemp=float(cpuTemp) if cpuTemp is not None else None,
            gpuTemp=float(gpuTemp) if gpuTemp is not None else None,
            modeName=modeVal,
            cpuRpm=cpuRPM,
            gpuRpm=gpuRPM,
        )

        if self._trayIcon is not None and self._trayGaugePixmap is not None:
            trayState = (cpuTemp, gpuTemp, modeVal, self._themeName)
            if trayState != self._lastTrayState:
                self._lastTrayState = trayState
                resized = self._trayGaugePixmap.resizeForScreen()
                if resized is not None:
                    self._trayGaugePixmap = resized
                self._trayGaugePixmap.update(
                    (cpuTemp if cpuTemp is not None else 0, gpuTemp if gpuTemp is not None else 0),
                    stars=(modeVal == "G-Mode"),
                )
                self._trayIcon.setIcon(QtGui.QIcon(self._trayGaugePixmap))
                self._trayIcon.setToolTip(
                    f"[{self._themeName}] CPU: {cpuTemp if cpuTemp is not None else '–'}°C ({cpuRPM if cpuRPM is not None else '–'} RPM)\n"
                    f"GPU: {gpuTemp if gpuTemp is not None else '–'}°C ({gpuRPM if gpuRPM is not None else '–'} RPM)\n"
                    f"Profile: {modeVal}"
                )

    def _destroy(self) -> None:
        """Stop background threads, periodic timers, and graph poller on exit."""
        if self._destroyed:
            return
        self._destroyed = True

        if self._updateGaugesTask is not None:
            try:
                self._updateGaugesTask.stop()
                self._updateGaugesTask.setParent(None)
            except Exception:
                pass
            self._updateGaugesTask = None

        if self._thermalTimer is not None:
            try:
                self._thermalTimer.stop()
                self._thermalTimer.deleteLater()
            except Exception:
                pass
            self._thermalTimer = None

        if self._thermalThread is not None:
            try:
                self._thermalThread.requestInterruption()
                self._thermalThread.quit()
                if not self._thermalThread.wait(400):
                    self._thermalThread.terminate()
                    self._thermalThread.wait(200)
            except Exception:
                pass
            self._thermalThread = None

        if self.gModeHotKey is not None:
            try:
                self.gModeHotKey.stop()
                if not self.gModeHotKey.wait(400):
                    self.gModeHotKey.terminate()
                    self.gModeHotKey.wait(200)
            except Exception:
                pass
            self.gModeHotKey = None

        if getattr(self, "_graphPanel", None) is not None:
            try:
                self._graphPanel.shutdown()
            except Exception:
                pass

        if getattr(self, "_trayIcon", None) is not None:
            try:
                self._trayIcon.hide()
                self._trayIcon.deleteLater()
            except Exception:
                pass
            self._trayIcon = None

        self._bgAwcc = None
        self._awcc = None
        print("Cleanup: done")
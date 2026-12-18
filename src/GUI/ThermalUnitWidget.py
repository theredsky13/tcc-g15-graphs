from typing import Callable, Optional, Tuple
from PySide6 import QtCore, QtWidgets
from GUI.QGauge import QGauge
from GUI.AppColors import Colors


class ThermalUnitWidget(QtWidgets.QWidget):
    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget],
        tempMinMax: Tuple[int, int],
        tempColorLimits: Optional[Tuple[int, int]],
        fanMinMax: Tuple[int, int],
        sliderMaxAndTick: Tuple[int, int],
    ):
        super().__init__(parent)

        self._title = QtWidgets.QLabel(self)
        self._title.hide()
        self._subTitle = QtWidgets.QLabel(self)
        self._subTitle.hide()
        self._subTitle.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self._subTitle.setToolTip("Triple left-click and Ctrl+C to copy")

        self._tempBar, _tempBarLabel = self._makeGaugeWithLabel(tempMinMax, ' °C', tempColorLimits)
        self._fanBar, _fanBarLabel = self._makeGaugeWithLabel(fanMinMax, ' RPM')

        self._speedSliderCallback: Optional[Callable[[], None]] = None
        self._speedSlider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal, self)
        self._speedSlider.setMaximum(sliderMaxAndTick[0])
        self._speedSlider.setTickInterval(sliderMaxAndTick[1])
        self._speedSlider.setTickPosition(QtWidgets.QSlider.TicksBelow)

        self._speedSliderLabel = QtWidgets.QLabel("Fan Speed")

        self._speedSliderDebounce = QtCore.QTimer(self)
        self._speedSliderDebounce.setInterval(500)
        self._speedSliderDebounce.setSingleShot(True)
        self._speedSliderDebounce.timeout.connect(self._onSpeedSliderChange)
        self._speedSlider.valueChanged.connect(self._speedSliderDebounce.start)

        # Hidden by default; only shown when Custom mode is selected
        self._speedSlider.setVisible(False)
        self._speedSliderLabel.setVisible(False)

        grid = QtWidgets.QGridLayout()
        grid.addWidget(self._title,            0, 0, QtCore.Qt.AlignCenter)
        grid.addWidget(self._subTitle,         1, 0, 1, 2, QtCore.Qt.AlignLeft)
        grid.addWidget(self._tempBar,          2, 0, QtCore.Qt.AlignTop)
        grid.addWidget(_tempBarLabel,          2, 1, QtCore.Qt.AlignLeft)
        grid.addWidget(self._fanBar,           3, 0, QtCore.Qt.AlignTop)
        grid.addWidget(_fanBarLabel,           3, 1, QtCore.Qt.AlignLeft)
        grid.addWidget(self._speedSlider,      4, 0, QtCore.Qt.AlignTop)
        grid.addWidget(self._speedSliderLabel, 4, 1, QtCore.Qt.AlignLeft)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 0)
        self.setLayout(grid)

    def _makeGaugeWithLabel(self, minMax: Tuple[int, int], units: str, colorLimits: Optional[Tuple[int, int]] = None) -> Tuple[QGauge, QtWidgets.QLabel]:
        g = QGauge()
        g.setTextVisible(False)
        g.setMinimum(minMax[0])
        g.setMaximum(minMax[1])
        if colorLimits:
            g.setColorScheme({colorLimits[0]: Colors.GREEN.value, colorLimits[1]: Colors.YELLOW.value, minMax[1]: Colors.RED.value})
        g.setFormat(f'%v{units}')
        return (g, g.createLabel())

    def setTitle(self, title: str) -> None:
        if len(title) < 10:
            self._title.setText(title)
            self._subTitle.hide()
            self._title.show()
        else:
            self._subTitle.setText(title)
            self._title.hide()
            self._subTitle.show()

    def setTemp(self, temp: int) -> None:
        if self._tempBar.value() != temp:
            self._tempBar.setValue(temp)

    def getTemp(self) -> int:
        return self._tempBar.value()

    def setFanRPM(self, rpm: int) -> None:
        if self._fanBar.value() != rpm:
            self._fanBar.setValue(rpm)

    def speedSliderChanged(self, callback: Callable[[], None]) -> None:
        self._speedSliderCallback = callback

    def setCustomSliderVisible(self, visible: bool) -> None:
        self._speedSlider.setVisible(visible)
        self._speedSliderLabel.setVisible(visible)
        self._speedSlider.setDisabled(not visible)

    def getSpeedSlider(self) -> int:
        return self._speedSlider.value()

    def setSpeedSlider(self, value: Optional[int] = None) -> None:
        if value is None:
            value = (self._speedSlider.minimum() + self._speedSlider.maximum()) // 2
        else:
            value = int(value)
        value = max(self._speedSlider.minimum(), min(self._speedSlider.maximum(), value))
        self._speedSlider.setValue(value)

    @QtCore.Slot()
    def _onSpeedSliderChange(self) -> None:
        if self._speedSliderCallback:
            self._speedSliderCallback()
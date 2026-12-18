from typing import Optional, NewType
from Backend.AWCCWmiWrapper import AWCCWmiWrapper
from wmi import WMI  # type: ignore


class NoAWCCWMIClass(Exception):
    def __init__(self) -> None:
        super().__init__("AWCC WMI class not found in the system")


class CannotInstAWCCWMI(Exception):
    def __init__(self) -> None:
        super().__init__("Couldn't instantiate AWCC WMI class")


class AWCCThermal:
    Mode = AWCCWmiWrapper.ThermalMode
    ModeType = NewType("ModeType", AWCCWmiWrapper.ThermalMode)
    CPUFanIdx = 0
    GPUFanIdx = 1

    def __init__(self, awcc: Optional[AWCCWmiWrapper] = None) -> None:
        self._awcc: Optional[AWCCWmiWrapper] = None
        self._fanIdsAndRelatedSensorsIds: list[tuple[int, tuple[int, ...]]] = []
        self._fanIds: list[int] = []
        self._sensorIds: list[int] = []
        if awcc is None:
            self._awcc = self._createWrapper()
        else:
            self._awcc = awcc
        self._refreshTopology()

    @staticmethod
    def _createWrapper() -> AWCCWmiWrapper:
        """Instantiate AWCCWmiWrapper from root\\WMI."""
        try:
            awccClass = WMI(namespace="root\\WMI").AWCCWmiMethodFunction
        except Exception as ex:
            print(ex)
            raise NoAWCCWMIClass()
        try:
            return AWCCWmiWrapper(awccClass()[0])
        except Exception as ex:
            print(ex)
            raise CannotInstAWCCWMI()

    def _refreshTopology(self) -> None:
        """Refresh discovered fan IDs and related sensor IDs."""
        if self._awcc is None:
            self._fanIdsAndRelatedSensorsIds = []
            self._fanIds = []
            self._sensorIds = []
            return
        self._fanIdsAndRelatedSensorsIds = self._awcc.GetFanIdsAndRelatedSensorsIds()
        self._fanIds = [fanId for fanId, _ in self._fanIdsAndRelatedSensorsIds]
        self._sensorIds = [sid for _, ids in self._fanIdsAndRelatedSensorsIds for sid in ids]

    def reconnect(self) -> bool:
        """Re-establish the AWCC WMI connection (e.g., after sleep/wake or COM stall)."""
        try:
            self._awcc = self._createWrapper()
            self._refreshTopology()
            return bool(self._fanIdsAndRelatedSensorsIds)
        except Exception as ex:
            print(f"AWCC WMI reconnect failed: {ex}")
            self._awcc = None
            return False

    def getAllTemp(self) -> list[Optional[int]]:
        if self._awcc is None:
            return []
        return [self._awcc.GetSensorTemperature(sensorId) for sensorId in self._sensorIds]

    def getAllFanRPM(self) -> list[Optional[int]]:
        if self._awcc is None:
            return []
        return [self._awcc.GetFanRPM(fanId) for fanId in self._fanIds]

    def getFanRelatedTemp(self, fanIdx: int) -> Optional[int]:
        if self._awcc is None or fanIdx >= len(self._fanIdsAndRelatedSensorsIds):
            return None
        related = self._fanIdsAndRelatedSensorsIds[fanIdx][1]
        if not related:
            return None
        return self._awcc.GetSensorTemperature(related[0])

    def getFanRPM(self, fanIdx: int) -> Optional[int]:
        if self._awcc is None or fanIdx >= len(self._fanIdsAndRelatedSensorsIds):
            return None
        return self._awcc.GetFanRPM(self._fanIdsAndRelatedSensorsIds[fanIdx][0])

    def setFanSpeed(self, fanIdx: int, speed: int) -> bool:
        if self._awcc is None or fanIdx >= len(self._fanIdsAndRelatedSensorsIds):
            return False
        return self._awcc.SetAddonSpeedPercent(self._fanIdsAndRelatedSensorsIds[fanIdx][0], speed)

    def setMode(self, mode: ModeType) -> bool:
        if self._awcc is None:
            return False
        return self._awcc.ApplyThermalMode(mode)
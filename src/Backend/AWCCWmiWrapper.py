from enum import Enum
from typing import Dict, Optional, Tuple
from wmi import _wmi_object  # type: ignore


class AWCCWmiWrapper:
    SENSOR_ID_FIRST = 0x01
    SENSOR_ID_LAST = 0x30
    FAN_ID_FIRST = 0x31
    FAN_ID_LAST = 0x63

    class ThermalMode(Enum):
        Custom = 0x00
        Quiet = 0x96
        Battery = 0xA5
        Balanced = 0x97
        G_Mode = 0xAB

    # Fallback / USTT mappings per mode:
    # - Balanced: USTT 0xA0 -> legacy 0x97
    # - Quiet: USTT 0xA3 -> legacy 0x96
    # - Battery: USTT Low Power 0xA5 -> legacy Quiet 0x96
    _MODE_ALT_CODES: Dict[ThermalMode, Tuple[int, ...]] = {
        ThermalMode.Custom: (0x00,),
        ThermalMode.Balanced: (0xA0, 0x97),
        ThermalMode.Quiet: (0xA3, 0x96),
        ThermalMode.Battery: (0xA5, 0x96),
        ThermalMode.G_Mode: (0xAB,),
    }

    def __init__(self, awcc: _wmi_object) -> None:
        self._awcc = awcc
        self._resolvedModeCodes: Dict[AWCCWmiWrapper.ThermalMode, int] = {}

    def GetSensorTemperature(self, sensorId: int) -> Optional[int]:
        if not (self.SENSOR_ID_FIRST <= sensorId <= self.SENSOR_ID_LAST):
            return None
        return self._call('Thermal_Information', ((sensorId & 0xFF) << 8) | 4)

    def GetFanRPMPercent(self, fanId: int) -> Optional[int]:
        if not (self.FAN_ID_FIRST <= fanId <= self.FAN_ID_LAST):
            return None
        return self._call('Thermal_Information', ((fanId & 0xFF) << 8) | 6)

    def GetFanRPM(self, fanId: int) -> Optional[int]:
        if not (self.FAN_ID_FIRST <= fanId <= self.FAN_ID_LAST):
            return None
        return self._call('Thermal_Information', ((fanId & 0xFF) << 8) | 5)

    def GetFanRelatedSensorsCountById(self, fanId: int) -> Optional[int]:
        if not (self.FAN_ID_FIRST <= fanId <= self.FAN_ID_LAST):
            return None
        return self._call('GetFanSensors', ((fanId & 0xFF) << 8) | 1)

    def GetFanRelatdSensorsById(self, fanId: int, sensorIndex: int) -> Optional[int]:
        if not (self.FAN_ID_FIRST <= fanId <= self.FAN_ID_LAST):
            return None
        return self._call('GetFanSensors', ((sensorIndex & 0xFF) << 16) | ((fanId & 0xFF) << 8) | 2)

    def GetFanIdsAndRelatedSensorsCount(self) -> list[Tuple[int, int]]:
        res: list[Tuple[int, int]] = []
        for idx in range(self.FAN_ID_FIRST, self.FAN_ID_LAST + 1):
            count = self.GetFanRelatedSensorsCountById(idx)
            if count is not None and count > 0:
                res.append((idx, count))
        return res

    def GetFanIdsAndRelatedSensorsIds(self) -> list[Tuple[int, Tuple[int, ...]]]:
        return [
            (
                fanId,
                tuple(
                    sid for sid in (
                        self.GetFanRelatdSensorsById(fanId, idx) for idx in range(sensorCount)
                    ) if sid is not None
                )
            ) for fanId, sensorCount in self.GetFanIdsAndRelatedSensorsCount()
        ]

    def ApplyThermalMode(self, mode: ThermalMode) -> bool:
        if not isinstance(mode, self.ThermalMode):
            raise Exception('Invalid argument: mode is not instance of ThermalMode')

        resolved = self._resolvedModeCodes.get(mode)
        if resolved is not None:
            return self._Thermal_Control(resolved)

        for code in self._MODE_ALT_CODES.get(mode, (mode.value,)):
            if self._Thermal_Control(code):
                self._resolvedModeCodes[mode] = code
                print(f'Thermal mode {mode.name} resolved to 0x{code:02X}')
                return True
        return False

    def SetAddonSpeedPercent(self, fanId: int, speed: int) -> bool:
        if not (self.FAN_ID_FIRST <= fanId <= self.FAN_ID_LAST):
            return False
        if speed > 0xFF:
            speed = 0xFF
        arg = ((speed & 0xFF) << 16) | ((fanId & 0xFF) << 8) | 2
        return self._call('Thermal_Control', arg) == 0

    def _Thermal_Control(self, arg: int) -> bool:
        return self._call('Thermal_Control', ((arg & 0xFF) << 8) | 1) == 0

    def _call(self, method: str, arg: int) -> Optional[int]:
        if self._awcc is None:
            return None
        try:
            fn = getattr(self._awcc, method, None)
            if not callable(fn):
                return None
            result = fn(arg)
            if not result or not isinstance(result, (tuple, list)):
                return None
            val = result[0]
            if not isinstance(val, int) or val == -1 or val == 0xFFFFFFFF:
                return None
            return val
        except Exception:
            return None
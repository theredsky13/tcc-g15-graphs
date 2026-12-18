from dataclasses import dataclass
from typing import Dict, Optional, Tuple

SURFACE = '#202020'
INK = '#efefef'
INK_2 = '#9c9c9c'
INK_OFF = '#6a6a6a'
BASELINE = '#4a4a4a'
HAIRLINE = '#343434'
TIP_SURFACE = '#2a2a2a'

BLUE = '#338ced'
ORANGE = '#e76624'
YELLOW = '#d28e05'

LINE_WIDTH = 2
END_DOT_SIZE = 9

MODE_WASHES: Dict[int, Tuple[int, int, int, int]] = {
    1: (51, 140, 237, 36),    # Quiet: Blue
    2: (0, 168, 136, 36),     # Battery: Teal/Green
    3: (244, 63, 94, 68),     # G-Mode: Crimson/Rose (high contrast)
    4: (168, 85, 247, 52),    # Custom: Purple
}

THEME_PALETTES: Dict[str, Dict[str, str]] = {
    'Stealth': {
        'surface': '#202020',
        'ink': '#efefef',
        'ink_2': '#9c9c9c',
        'ink_off': '#6a6a6a',
        'baseline': '#4a4a4a',
        'hairline': '#343434',
        'tip_surface': '#2a2a2a',
        'accent': '#338ced',
        'gmode_wash': '231, 102, 36, 56',
    },
    'G-Series': {
        'surface': '#1b1e24',
        'ink': '#f2f5f8',
        'ink_2': '#9aa5b4',
        'ink_off': '#626b78',
        'baseline': '#3e4756',
        'hairline': '#2b323d',
        'tip_surface': '#242933',
        'accent': '#2ea8ff',
        'gmode_wash': '231, 102, 36, 62',
    },
}

GRID_ALPHA = 0.45
MIN_VIEW_SECONDS = 10
FOLLOW_TOLERANCE = 0.01


@dataclass(frozen=True)
class SeriesDef:
    key: str
    name: str
    unit: str
    color: str
    panel: int
    decimals: int = 0

    def fmt(self, v: Optional[float]) -> str:
        if v is None:
            return '–'
        text = f'{v:.{self.decimals}f}'
        return f'{text} {self.unit}'


SERIES: Tuple[SeriesDef, ...] = (
    SeriesDef('cpuTemp', 'CPU temp', '°C', BLUE, 0, decimals=0),
    SeriesDef('gpuTemp', 'GPU temp', '°C', ORANGE, 0, decimals=0),
    SeriesDef('cpuRpm', 'CPU fan', 'RPM', BLUE, 1, decimals=0),
    SeriesDef('gpuRpm', 'GPU fan', 'RPM', ORANGE, 1, decimals=0),
    SeriesDef('cpuLoad', 'CPU load', '%', BLUE, 2, decimals=0),
    SeriesDef('gpuLoad', 'GPU load', '%', ORANGE, 2, decimals=0),
    SeriesDef('gpuPower', 'GPU power', 'W', YELLOW, 3, decimals=1),
)

PANEL_TITLES = ('Temperature (°C)', 'Fan Speed (RPM)', 'Load (%)', 'GPU Power (W)')
PANEL_POSITIONS: Tuple[Tuple[int, int], ...] = ((0, 0), (0, 1), (2, 0), (2, 1))

RANGES = (('1m', 60), ('5m', 300), ('15m', 900), ('1h', 3600), ('All', None))
DEFAULT_RANGE = '5m'

CHIP_STYLE = f'''
    QFrame#chip {{ background: {SURFACE}; border: 1px solid {HAIRLINE}; border-radius: 4px; }}
    QFrame#chip:hover {{ border-color: {BASELINE}; background: #262626; }}
    QFrame#chip QLabel {{ background: transparent; border: none; }}
'''

SEGMENT_STYLE = f'''
    QPushButton {{ background: {SURFACE}; color: {INK_2}; border: 1px solid {HAIRLINE}; padding: 3px 10px; }}
    QPushButton:hover {{ color: {INK}; border-color: {BASELINE}; }}
    QPushButton:checked {{ background: #333333; color: {INK}; border-color: {BASELINE}; }}
    QPushButton#first {{ border-top-left-radius: 4px; border-bottom-left-radius: 4px; }}
    QPushButton#last {{ border-top-right-radius: 4px; border-bottom-right-radius: 4px; }}
    QPushButton#middle {{ border-radius: 0px; }}
'''

LIVE_STYLE = f'''
    QPushButton {{ background: {SURFACE}; color: {INK_2}; border: 1px solid {HAIRLINE}; border-radius: 4px; padding: 3px 10px; }}
    QPushButton:hover {{ color: {INK}; border-color: {BASELINE}; }}
    QPushButton:checked {{ background: #333333; color: {INK}; border-color: {BASELINE}; }}
'''

SCROLLBAR_STYLE = f'''
    QScrollBar:horizontal {{ background: {SURFACE}; height: 10px; margin: 0px; border: none; }}
    QScrollBar::handle:horizontal {{ background: #444444; min-width: 24px; border-radius: 4px; margin: 1px 0px; }}
    QScrollBar::handle:horizontal:hover {{ background: #5a5a5a; }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; height: 0px; border: none; background: none; }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: none; }}
'''

TOGGLE_STYLE = f'''
    QPushButton {{ background: {SURFACE}; color: {INK_2}; border: none; text-align: left; padding: 6px 2px; }}
    QPushButton:hover {{ color: {INK}; }}
'''
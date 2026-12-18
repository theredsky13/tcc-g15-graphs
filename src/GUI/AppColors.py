from enum import Enum
from typing import Tuple

class Colors(Enum):
    WHITE = '#fff'
    RED = '#f00'
    YELLOW = '#ff0'
    GREEN = '#0f0'
    BLUE = '#338ced'
    DARK_GREY = '#202020'
    GREY = '#555'
    
    def rgb(self) -> Tuple[int, int, int]:
        color = self.value.lstrip('#').strip()
        if len(color) == 3:
            color = ''.join(ch * 2 for ch in color)
        elif len(color) < 6:
            color = color.ljust(6, '0')[:6]
        return (
            int(color[0:2], 16),
            int(color[2:4], 16),
            int(color[4:6], 16),
        )
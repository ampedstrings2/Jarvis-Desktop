"""Shared blue Jarvis mark for the desktop app and installer."""
from __future__ import annotations

NAVY = "#08172b"
PANEL = "#10243d"
BLUE = "#a8d4ff"
PALE_BLUE = "#d9edff"


def draw_mirror_j(canvas, size: int, background: str = NAVY) -> None:
    """Draw a small dark-blue tile with a light-blue, horizontally mirrored J."""
    canvas.configure(width=size, height=size, bg=background, highlightthickness=0)
    inset = max(1, int(size * .035))
    canvas.create_rectangle(inset, inset, size - inset, size - inset, fill="#0b1d35", outline="#31577f", width=max(1, size // 30))
    canvas.create_oval(size * .12, size * .12, size * .88, size * .88,
                       outline="#3976ad", width=max(1, size // 36))
    canvas.create_oval(size * .20, size * .20, size * .80, size * .80,
                       outline="#1d4268", width=max(1, size // 64))
    width = max(2, size // 11)
    canvas.create_line(size*.29, size*.28, size*.71, size*.28, fill=PALE_BLUE, width=width, capstyle="round")
    canvas.create_line(size*.29, size*.28, size*.29, size*.61, fill=PALE_BLUE, width=width, capstyle="round")
    hook = [size*.29,size*.61, size*.29,size*.70, size*.35,size*.77,
            size*.48,size*.78, size*.63,size*.78, size*.71,size*.71]
    canvas.create_line(*hook, fill=PALE_BLUE, width=width, capstyle="round", joinstyle="round", smooth=True, splinesteps=24)

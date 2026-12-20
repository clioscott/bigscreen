"""Home on the maps and alert screens is the status bar's townhouse."""
import numpy as np

from display.gfx import Canvas
from display.modules import bc_kit as k
from display.modules import pixel_icons as px
from display.modules import weather_alert as wa


def _colours(c):
    return {tuple(p) for p in c.buf.reshape(-1, 3)}


def test_home_is_townhouse_size():
    assert px.home_size() == (16, 14)
    assert k.icon_size("house") == (16, 14)


def test_house_icon_draws_townhouse_colours():
    c = Canvas(40, 30)
    k.icon(c, "house", 4, 4, (255, 255, 255))
    cols = _colours(c)
    assert (0x96, 0x73, 0x50) in cols and (0x3c, 0x78, 0x32) in cols   # siding, hedge
    assert (255, 255, 255) not in cols                                  # the tint is ignored


def test_outlined_home_has_dark_ring():
    c = Canvas(40, 30)
    c.buf[:] = 200
    k.icon_outlined(c, "house", 10, 8, (255, 255, 255))
    assert (c.buf[8:22, 9] == 0).all()                                  # left edge outlined
    assert tuple(c.buf[22, 12]) == (0, 0, 0)                            # under the hedge


def test_alert_map_home_centred():
    c = Canvas(60, 40)
    wa.draw_home(c, 30, 20, 1.0)
    ys, xs = np.nonzero(c.buf.any(axis=2))                              # the icon (its outline is black)
    assert (xs.min(), xs.max(), ys.min(), ys.max()) == (22, 37, 13, 26)

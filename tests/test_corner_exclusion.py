"""Test del plugin Kalico `corner_exclusion` (docs 10).

Kalico non è installato qui: stampante, cinematica e movimenti sono finti, ridotti alle sole
cose che il plugin usa. La geometria è quella della G2 (X 0-1100, Y 0-1000, Z -5-1050) con i
cubi "giganti" delle prime prove sulla macchina: 300 x 300 x 500.
"""

from collections import namedtuple

import pytest
from corner_exclusion import CornerExclusion

Coord = namedtuple("Coord", "x y z e")

AXIS_MIN = Coord(0.0, 0.0, -5.0, 0.0)
AXIS_MAX = Coord(1100.0, 1000.0, 1050.0, 0.0)


class FakeError(Exception):
    pass


class FakeConfigError(Exception):
    pass


class FakeReactor:
    def monotonic(self):
        return 0.0


class FakeKinematics:
    def __init__(self, homed="xyz"):
        self.homed = homed
        self.checked = []

    def check_move(self, move):
        # La cinematica vera rifiuta i movimenti fuori dai limiti degli assi.
        if move.end_pos[0] > AXIS_MAX.x:
            raise move.move_error()
        self.checked.append(move.end_pos)

    def get_status(self, eventtime):
        return {"homed_axes": self.homed, "axis_minimum": AXIS_MIN, "axis_maximum": AXIS_MAX}


class FakeToolhead:
    def __init__(self, kin):
        self.kin = kin

    def get_kinematics(self):
        return self.kin


class FakePrinter:
    config_error = FakeConfigError
    command_error = FakeError

    def __init__(self, kin):
        self.toolhead = FakeToolhead(kin)
        self.handlers = {}

    def register_event_handler(self, event, callback):
        self.handlers[event] = callback

    def lookup_object(self, name):
        assert name == "toolhead"
        return self.toolhead

    def get_reactor(self):
        return FakeReactor()


class FakeConfig:
    def __init__(self, printer, **values):
        self.printer = printer
        self.values = values

    def get_printer(self):
        return self.printer

    def getfloat(self, name, above=None):
        value = float(self.values[name])
        assert above is None or value > above
        return value


class FakeMove:
    def __init__(self, x, y, z):
        self.end_pos = (x, y, z, 0.0)

    def move_error(self, msg="Move out of range"):
        return FakeError("%s: %.3f %.3f %.3f" % (msg, *self.end_pos[:3]))


def make_plugin(homed="xyz", size=(300, 300, 500)):
    kin = FakeKinematics(homed)
    printer = FakePrinter(kin)
    sx, sy, sz = size
    plugin = CornerExclusion(FakeConfig(printer, size_x=sx, size_y=sy, size_z=sz))
    printer.handlers["klippy:connect"]()
    return plugin, kin


# Zone: X < 300 o X > 800, Y < 300 o Y > 700, Z > 550.


@pytest.mark.parametrize(
    "pos",
    [
        (0, 0, 1050),  # vertice anteriore sinistro
        (1100, 1000, 1050),  # vertice opposto
        (0, 1000, 600),  # l'angolo dove arriva l'homing (X0, Y1000)
        (1000, 100, 551),
        (299.9, 700.1, 550.1),  # appena dentro tutti e tre i bordi
    ],
)
def test_rejects_moves_ending_in_a_zone(pos):
    plugin, kin = make_plugin()
    with pytest.raises(FakeError, match="corner exclusion zone"):
        kin.check_move(FakeMove(*pos))


@pytest.mark.parametrize(
    "pos",
    [
        (0, 0, 550),  # sotto la zona, sul bordo in Z
        (0, 0, 100),
        (550, 500, 1050),  # in alto, al centro
        (300, 1000, 1050),  # sul bordo in X: parcheggio di END_PRINT
        (0, 700, 1050),  # sul bordo in Y
        (550, 0, 1050),  # in alto davanti, fuori dagli angoli in X
        (0, 500, 1050),  # in alto a sinistra, fuori dagli angoli in Y
    ],
)
def test_allows_moves_outside_zones(pos):
    plugin, kin = make_plugin()
    kin.check_move(FakeMove(*pos))
    assert kin.checked == [(*map(float, pos), 0.0)]


def test_error_names_corner_and_coordinates():
    plugin, kin = make_plugin()
    with pytest.raises(FakeError) as excinfo:
        kin.check_move(FakeMove(10, 990, 900))
    assert str(excinfo.value) == (
        "Move into corner exclusion zone (X min, Y max): 10.000 990.000 900.000"
    )


def test_axis_limits_checked_first():
    # Fuori dai limiti e dentro una zona: vince l'errore della cinematica.
    plugin, kin = make_plugin()
    with pytest.raises(FakeError, match="^Move out of range"):
        kin.check_move(FakeMove(1200, 0, 1000))


@pytest.mark.parametrize("homed", ["", "xy", "xz", "yz"])
def test_no_check_until_all_axes_homed(homed):
    # Con un asse non azzerato le coordinate non sono reali: non si blocca niente.
    plugin, kin = make_plugin(homed=homed)
    kin.check_move(FakeMove(0, 0, 1050))


@pytest.mark.parametrize(
    "size, message",
    [
        ((550, 300, 500), "size_x"),
        ((300, 500, 500), "size_y"),
        ((300, 300, 1055), "size_z"),
    ],
)
def test_rejects_zones_too_large(size, message):
    with pytest.raises(FakeConfigError, match=message):
        make_plugin(size=size)


def test_status_for_macros():
    plugin, kin = make_plugin()
    assert plugin.get_status(0.0) == {
        "size_x": 300.0,
        "size_y": 300.0,
        "size_z": 500.0,
        "z_start": 550.0,
        "clear_x_min": 300.0,
        "clear_x_max": 800.0,
        "clear_y_min": 300.0,
        "clear_y_max": 700.0,
    }

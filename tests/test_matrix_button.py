"""Il pulsante (matrix/button.py) con un orologio finto, senza GPIO."""

import button
import pytest
from button import (
    INFO_SECONDS,
    LONG_PRESS_SECONDS,
    NETWORK_RESET_SECONDS,
    TITLE_SECONDS,
    ButtonPanel,
    detect_network_name,
)
from scene import SERIAL_PLACEHOLDER, MatrixSettings, PrinterStatus, text_scene

IP = text_scene("192.168.1.112", tiny=True)
NETWORK = text_scene("Officina")
SERIAL = text_scene("G2-0042-26", tiny=True)
TITLES = [text_scene(t, tiny=True) for t in ("IP address", "Network", "Serial")]
RESET = text_scene("WiFi setup", tiny=True)


@pytest.fixture
def panel():
    return ButtonPanel(text_width=lambda scene: len(scene.text) * 4, matrix_width=64)


def scene(panel, now, **kwargs):
    args = {
        "enabled": True,
        "settings": MatrixSettings(),
        "printer": None,
        "ip": "192.168.1.112",
        "network": "Officina",
        "serial": "G2-0042-26",
    }
    return panel.scene(now, **(args | kwargs))


def tap(panel, now, seconds=0.2):
    panel.press(now)
    panel.release(now + seconds)


def test_nothing_until_pressed(panel):
    assert scene(panel, 0.0) is None


def test_short_presses_cycle_through_the_info(panel):
    seen = []
    for i in range(4):
        tap(panel, i * 5.0)
        seen.append(scene(panel, i * 5.0 + 0.2 + TITLE_SECONDS))
    assert seen == [IP, NETWORK, SERIAL, IP]


def test_title_comes_before_the_value(panel):
    tap(panel, 0.0)
    assert scene(panel, 0.2) == TITLES[0]
    assert scene(panel, 0.2 + TITLE_SECONDS - 0.1) == TITLES[0]
    assert scene(panel, 0.2 + TITLE_SECONDS) == IP


def test_pressing_during_the_title_skips_to_the_next_one(panel):
    seen = []
    for i in range(3):
        tap(panel, float(i))
        seen.append(scene(panel, i + 0.3))
    assert seen == TITLES


def test_back_to_normal_after_inactivity_then_restarts_from_ip(panel):
    tap(panel, 0.0)
    tap(panel, 5.0)
    assert scene(panel, 5.2 + TITLE_SECONDS + INFO_SECONDS - 0.1) == NETWORK
    assert scene(panel, 5.2 + TITLE_SECONDS + INFO_SECONDS) is None
    tap(panel, 30.0)
    assert scene(panel, 30.3) == TITLES[0]


def test_long_name_stays_until_read(panel):
    name = "x" * 48  # 192 px: 128 da scorrere a 10 px/s, più le due pause
    tap(panel, 0.0)
    tap(panel, 1.0)
    assert scene(panel, 1.2 + TITLE_SECONDS + 16.7, network=name).text == name
    assert scene(panel, 1.2 + TITLE_SECONDS + 16.9, network=name) is None


def test_missing_data(panel):
    missing = {"ip": None, "network": None, "serial": None}
    seen = []
    for i in range(3):
        tap(panel, i * 5.0)
        seen.append(scene(panel, i * 5.0 + 0.2 + TITLE_SECONDS, **missing).text)
    assert seen == ["No network", "No network", SERIAL_PLACEHOLDER]


def test_long_press_shows_placeholder_once(panel):
    panel.press(0.0)
    assert scene(panel, LONG_PRESS_SECONDS - 0.1) is None
    assert scene(panel, LONG_PRESS_SECONDS) == RESET
    # Si continua a tenere premuto: il messaggio finisce e non riparte.
    assert scene(panel, LONG_PRESS_SECONDS + NETWORK_RESET_SECONDS) is None
    panel.release(20.0)
    assert scene(panel, 20.1) is None


def test_medium_press_does_nothing(panel):
    tap(panel, 0.0, seconds=3.0)
    assert scene(panel, 3.1) is None


@pytest.mark.parametrize("state", ["printing", "paused"])
def test_while_printing_info_works_and_reset_is_ignored(panel, state):
    printer = PrinterStatus("ready", state, 0.5)
    tap(panel, 0.0)
    assert scene(panel, 0.2 + TITLE_SECONDS, printer=printer) == IP
    panel.press(20.0)
    assert scene(panel, 26.0, printer=printer) is None
    # Se la stampa finisce mentre si tiene premuto, il gesto resta consumato.
    assert scene(panel, 27.0) is None


def test_matrix_off_stays_off_and_forgets_presses(panel):
    tap(panel, 0.0)
    assert scene(panel, 0.3, enabled=False) is None
    assert scene(panel, 0.5) is None


def test_release_without_press_is_ignored(panel):
    # Pulsante già chiuso all'avvio, o un disturbo.
    panel.release(1.0)
    assert scene(panel, 1.1) is None


@pytest.mark.parametrize(
    ("devices", "ssid", "expected"),
    [
        ("wifi:connected:u1\nethernet:unavailable:\n", "Casa\\: piano 1\n", "Casa: piano 1"),
        ("wifi:connected:u1\nethernet:connected:u2\n", "Casa\n", "Ethernet"),
        ("wifi:disconnected:\nethernet:unavailable:\n", "", None),
        ("loopback:connected (externally):u0\n", "", None),
    ],
)
def test_network_name(monkeypatch, devices, ssid, expected):
    monkeypatch.setattr(button, "_nmcli", lambda *args: devices if "device" in args else ssid)
    assert detect_network_name() == expected


def test_network_name_without_nmcli(monkeypatch):
    def missing(*_args):
        raise FileNotFoundError("nmcli")

    monkeypatch.setattr(button, "_nmcli", missing)
    assert detect_network_name() is None

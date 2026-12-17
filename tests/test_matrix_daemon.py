"""Servizio della matrice (matrix/matrix_daemon.py) con un orologio e un backend finti."""

import json

import pytest

pytest.importorskip("luma.core", reason="rendering della matrice: serve luma.core")

import display  # noqa: E402
from matrix_daemon import (  # noqa: E402
    RESEND_SECONDS,
    STATIC_TICK_SECONDS,
    LocalState,
    MatrixDaemon,
    read_local_state,
    write_frame,
)
from scene import ERROR_SCENE, MatrixSettings, PrinterStatus, Scene, SceneSelector  # noqa: E402

WIDTH = 64


class FakeBackend:
    width = WIDTH

    def __init__(self):
        self.frames = []

    def show(self, image, level):
        self.frames.append((image.copy(), level))


def make_daemon(state, printer=None, ip=None):
    backend = FakeBackend()
    daemon = MatrixDaemon(
        backend=backend,
        selector=SceneSelector(),
        read_state=lambda: state["local"],
        printer_snapshot=lambda: (printer, ip),
        render=display.render_scene,
        is_scrolling=display.is_scrolling,
    )
    return daemon, backend


def lit(image):
    return sum(bin(byte).count("1") for byte in image.tobytes())


def test_sends_only_on_change_or_resend():
    state = {"local": LocalState(True, "Finish", MatrixSettings(brightness=1))}
    daemon, backend = make_daemon(state)
    assert daemon.step(0.0) == STATIC_TICK_SECONDS
    daemon.step(1.0)
    assert len(backend.frames) == 1
    daemon.step(RESEND_SECONDS + 0.1)
    assert len(backend.frames) == 2
    state["local"] = LocalState(True, "Finish", MatrixSettings(brightness=9))
    daemon.step(RESEND_SECONDS + 0.5)
    assert backend.frames[-1][1] == 9


def test_off_sends_blank_frame_and_restores_message():
    state = {"local": LocalState(True, "Printing", MatrixSettings(brightness=1))}
    daemon, backend = make_daemon(state)
    daemon.step(0.0)
    assert lit(backend.frames[-1][0]) > 0
    state["local"] = LocalState(False, "Printing", MatrixSettings(brightness=1))
    daemon.step(0.5)
    assert lit(backend.frames[-1][0]) == 0
    state["local"] = LocalState(True, "Finish", MatrixSettings(brightness=1))
    daemon.step(1.0)
    assert backend.frames[-1][0].tobytes() == display.render_text(WIDTH, "Finish").tobytes()


def test_progress_bar_grows():
    low = display.render_progress(WIDTH, 10)
    high = display.render_progress(WIDTH, 90)
    assert lit(high) > lit(low)
    printer = PrinterStatus("ready", "printing", 0.47)
    state = {"local": LocalState(True, "Printing", MatrixSettings(brightness=1))}
    daemon, backend = make_daemon(state, printer=printer)
    daemon.step(0.0)
    assert backend.frames[-1][0].tobytes() == display.render_progress(WIDTH, 47).tobytes()


def test_long_text_scrolls_fast_tick():
    state = {"local": LocalState(True, "Stampa del prototipo", MatrixSettings(brightness=1))}
    daemon, backend = make_daemon(state)
    assert daemon.step(0.0) == pytest.approx(0.102)
    daemon.step(3.0)
    assert backend.frames[0][0].tobytes() != backend.frames[-1][0].tobytes()


@pytest.mark.parametrize("speed", ["slow", "normal", "fast"])
def test_scroll_advances_one_pixel_per_frame(speed):
    text = "Stampa del prototipo"
    state = {"local": LocalState(True, text, MatrixSettings(scroll_speed=speed))}
    daemon, backend = make_daemon(state)
    now = 1234.5
    while now < 1234.5 + 5.0:
        now += daemon.step(now) + 0.001  # il sistema sveglia sempre con un filo di ritardo
    sent = [image.tobytes() for image, _ in backend.frames]
    expected = [
        display.render_text(WIDTH, text, offset=offset).tobytes() for offset in range(len(sent))
    ]
    assert len(sent) > 15
    assert sent == expected


def test_ip_fits_the_matrix_with_tiny_font():
    assert not display.is_scrolling(WIDTH, Scene("text", text="192.168.100.200", tiny=True))
    assert display.is_scrolling(WIDTH, Scene("text", text="192.168.100.200"))


def test_uart_frame_layout():
    image = display.render_text(WIDTH, "G2")
    frame = display.build_uart_frame(image, 8, 15)
    assert frame[:2] == b"\xa5\x5a"
    assert frame[2:4] == bytes([8, 15])
    assert len(frame) == 2 + 2 + 8 * 8 + 1
    assert frame[-1] == display.crc8(frame[2:-1])


def test_read_local_state(tmp_path):
    run, settings = tmp_path / "run", tmp_path / "matrix.json"
    assert read_local_state(run, settings, 1) == LocalState(True, None)
    run.mkdir()
    (run / "message").write_text("Printing\n")
    (run / "off").touch()
    settings.write_text(json.dumps({"brightness": 12, "printDisplay": "bar"}))
    (tmp_path / "serial").write_text("G2-0042-26\n")
    state = read_local_state(run, settings, 1)
    assert (state.enabled, state.message, state.level) == (False, "Printing", 12)
    assert state.settings.print_display == "bar"
    assert state.serial == "G2-0042-26"
    settings.write_text(json.dumps({"brightness": 99}))
    assert read_local_state(run, settings, 3).level == 3


def test_full_width_bar():
    half = display.render_bar(WIDTH, 50)
    full = display.render_bar(WIDTH, 100)
    assert lit(full) > lit(half) > lit(display.render_bar(WIDTH, 0))
    # La barra da sola usa tutta la larghezza; con la percentuale sta a sinistra del numero e
    # non si sposta al variare delle cifre.
    assert all(half.getpixel((x, 1)) for x in range(WIDTH))
    for percent in (5, 47, 99):
        row = [display.render_progress(WIDTH, percent).getpixel((x, 6)) for x in range(WIDTH)]
        assert all(row[:40]) and not any(row[40:42])


def test_serial_and_times_fit_the_matrix():
    assert not display.is_scrolling(WIDTH, Scene("text", text="G2-0001-26", tiny=True))
    assert not display.is_scrolling(WIDTH, Scene("text", text="-12h 59m"))


def test_any_character_renders_without_crashing():
    # "€" non esiste in CP437: prima faceva cadere il servizio con un IndexError.
    image = display.render_text(WIDTH, "Costo 5€")
    assert lit(image) > 0
    # "ù" esiste in CP437 ma in un'altra posizione che in Unicode: deve uscire la ù.
    assert display.to_font_charset("più") == "pi\x97"


def test_error_is_drawn_in_negative():
    error = display.render_scene(WIDTH, ERROR_SCENE)
    assert lit(error) == WIDTH * 8 - lit(display.render_text(WIDTH, "Error"))
    assert error.getpixel((0, 0)) and error.getpixel((WIDTH - 1, 7))


def test_scroll_speed_changes_offset():
    slow = Scene("text", text="Messaggio lungo che scorre", scroll_px=6.0)
    fast = Scene("text", text="Messaggio lungo che scorre", scroll_px=12.5)
    a = display.render_scene(WIDTH, slow, 3.0).tobytes()
    b = display.render_scene(WIDTH, fast, 3.0).tobytes()
    assert a != b


def test_frame_is_published_on_change(tmp_path):
    published = []
    state = {"local": LocalState(True, "Finish")}
    backend = FakeBackend()
    daemon = MatrixDaemon(
        backend=backend,
        selector=SceneSelector(),
        read_state=lambda: state["local"],
        printer_snapshot=lambda: (None, None),
        render=display.render_scene,
        is_scrolling=display.is_scrolling,
        publish=lambda image, level: published.append(level),
    )
    daemon.step(0.0)
    daemon.step(RESEND_SECONDS + 1)  # rimandato all'hardware, ma uguale: non ripubblicato
    assert len(backend.frames) == 2 and len(published) == 1
    write_frame(tmp_path, display.render_text(WIDTH, "G2"), 4)
    saved = json.loads((tmp_path / "frame").read_text())
    assert saved["width"] == 64 and saved["brightness"] == 4 and len(saved["rows"]) == 8


def test_message_age_from_mtime(tmp_path):
    import os
    import time

    run = tmp_path / "run"
    run.mkdir()
    (run / "message").write_text("Finish")
    past = time.time() - 600
    os.utime(run / "message", (past, past))
    age = read_local_state(run, tmp_path / "matrix.json", 1).message_age
    assert 595 < age < 610

"""Cosa mostra la matrice (matrix/scene.py), senza hardware né luma."""

import pytest
from scene import (
    BLANK,
    ERROR_SCENE,
    LOADING_TEXT,
    READY_TEXT,
    IdleItem,
    MatrixConfig,
    MatrixSettings,
    PrinterStatus,
    Scene,
    SceneSelector,
    format_duration,
    parse_printer_status,
    scroll_offset,
    text_scene,
)

PRINTING = PrinterStatus(klippy_state="ready", print_state="printing", progress=0.474)
STANDBY = PrinterStatus(klippy_state="ready", print_state="standby", progress=0.0)
STARTUP = PrinterStatus(klippy_state="startup", print_state="standby", progress=0.0)


def choose(selector=None, **kwargs):
    selector = selector or SceneSelector()
    # Di default la stampante è pronta e in rete: ogni test cambia solo ciò che prova.
    args = {"now": 0.0, "enabled": True, "message": None, "printer": STANDBY, "ip": "10.0.0.9"}
    args.update(kwargs)
    return selector.choose(**args)


def test_last_message_when_nothing_else_applies():
    assert choose(message="Finish") == text_scene("Finish")
    # Nessun messaggio ma stampante pronta e in rete: come il messaggio di avvio.
    assert choose(message=None) == text_scene(READY_TEXT)


def test_off_hides_everything_even_errors():
    error = PrinterStatus("shutdown", "error", 0.0)
    assert choose(enabled=False, message="Printing", printer=error) == BLANK


def test_progress_replaces_printing_only_while_printing():
    assert choose(message="Printing", printer=PRINTING) == Scene("progress", percent=47)
    # Durante START_PRINT lo stato è già "printing" ma il messaggio è ancora "Starting".
    assert choose(message="Starting", printer=PRINTING) == text_scene("Starting")
    # Moonraker non risponde: resta il messaggio della macro.
    assert choose(message="Printing", printer=None) == text_scene("Printing")


def test_progress_message_is_configurable():
    selector = SceneSelector(MatrixConfig(progress_message="Stampa"))
    assert choose(selector, message="Stampa", printer=PRINTING).kind == "progress"
    assert choose(selector, message="Printing", printer=PRINTING) == text_scene("Printing")


@pytest.mark.parametrize(
    ("printer", "expected"),
    [
        (PrinterStatus("shutdown", "printing", 0.5), ERROR_SCENE),
        (PrinterStatus("error", "standby", 0.0), ERROR_SCENE),
        (PrinterStatus("ready", "error", 0.2), ERROR_SCENE),
        (PrinterStatus("ready", "paused", 0.2), text_scene("Paused")),
    ],
)
def test_automatic_states_win_over_messages(printer, expected):
    assert choose(message="Printing", printer=printer) == expected


def test_idle_cycle_ready_12s_then_ip_3s():
    selector = SceneSelector()
    ip = "192.168.1.162"
    seen = {t: choose(selector, now=100.0 + t, message="G2", ip=ip) for t in (0, 11.9, 12, 14.9)}
    assert seen[0] == text_scene(READY_TEXT)
    assert seen[11.9] == text_scene(READY_TEXT)
    assert seen[12] == text_scene(ip, tiny=True)
    assert seen[14.9] == text_scene(ip, tiny=True)
    assert choose(selector, now=115.0, message="G2", ip=ip) == text_scene(READY_TEXT)


def test_idle_cycle_starts_from_both_startup_messages():
    # Alcune G2-Configs mandano "G2 Ready" all'avvio invece di "G2".
    for message in ("G2", "G2 Ready"):
        selector = SceneSelector()
        choose(selector, now=0.0, message=message, ip="10.0.0.2")
        assert choose(selector, now=13.0, message=message, ip="10.0.0.2") == text_scene(
            "10.0.0.2", tiny=True
        )


def test_idle_cycle_restarts_from_ready_after_another_message():
    selector = SceneSelector()
    choose(selector, now=0.0, message="G2", ip="10.0.0.2")
    choose(selector, now=5.0, message="Finish")
    # Tornando a riposo il ciclo riparte da "G2 Ready", non a metà.
    assert choose(selector, now=13.0, message="G2", ip="10.0.0.2") == text_scene(READY_TEXT)


def test_loading_while_booting():
    # Appena acceso: Kalico non ha ancora mandato niente e Moonraker non risponde.
    assert choose(message=None, printer=None, ip=None) == text_scene(LOADING_TEXT)
    # Kalico si avvia (anche dopo un FIRMWARE_RESTART), qualunque sia l'ultimo messaggio.
    assert choose(message="G2 Ready", printer=STARTUP) == text_scene(LOADING_TEXT)
    assert choose(message="Finish", printer=STARTUP) == text_scene(LOADING_TEXT)


def test_ready_only_when_kalico_ready_and_connected():
    assert choose(message="G2 Ready", printer=None) == text_scene(LOADING_TEXT)
    assert choose(message="G2 Ready", ip=None) == text_scene(LOADING_TEXT)
    assert choose(message="G2 Ready") == text_scene(READY_TEXT)
    # Un errore all'avvio si vede subito, non resta nascosto dietro "Loading...".
    shutdown = PrinterStatus("shutdown", "standby", 0.0)
    assert choose(message=None, printer=shutdown) == ERROR_SCENE


def test_loading_does_not_hide_other_messages_when_moonraker_is_slow():
    # Moonraker che non risponde un momento durante una stampa non deve far comparire
    # "Loading...": resta il messaggio della macro.
    assert choose(message="Starting", printer=None) == text_scene("Starting")


def test_idle_cycle_starts_from_ready_once_loaded():
    selector = SceneSelector()
    choose(selector, now=0.0, message="G2 Ready", printer=STARTUP)
    choose(selector, now=40.0, message="G2 Ready", printer=STARTUP)
    assert choose(selector, now=50.0, message="G2 Ready") == text_scene(READY_TEXT)
    assert choose(selector, now=62.0, message="G2 Ready") == text_scene("10.0.0.9", tiny=True)


def test_parse_printer_status_and_rounding():
    payload = {
        "result": {
            "status": {
                "webhooks": {"state": "ready"},
                "print_stats": {"state": "printing"},
                "virtual_sdcard": {"progress": 0.995},
            }
        }
    }
    status = parse_printer_status(payload)
    assert status == PrinterStatus("ready", "printing", 0.995)
    assert status.percent == 99  # il 100% non esiste: si passa a Finish
    assert parse_printer_status({}).percent == 0


def test_config_from_env():
    config = MatrixConfig.from_env(
        {"MATRIX_IDLE_MESSAGE": "Ciao", "MATRIX_MOONRAKER_URL": "http://h:1/"}
    )
    assert config == MatrixConfig(
        progress_message="Printing", idle_messages=("Ciao",), moonraker_url="http://h:1"
    )
    assert config.finish_messages == ("Finish", "Cancel")


def test_scroll_only_beyond_width():
    assert scroll_offset(57, 64, 10.0) == 0
    # 84 px su 64: 20 px di troppo, 2 s fermo, 2 s di scorrimento, 2 s fermo.
    assert scroll_offset(84, 64, 1.0) == 0
    assert scroll_offset(84, 64, 3.0) == 10
    assert scroll_offset(84, 64, 4.5) == 20
    assert scroll_offset(84, 64, 6.5) == 0  # ricominciato: di nuovo fermo
    assert scroll_offset(84, 64, 8.5) == 5


def settings(**kwargs):
    return MatrixSettings(**kwargs)


@pytest.mark.parametrize(
    ("display", "expected"),
    [
        ("text", text_scene("Printing")),
        ("percent", text_scene("47%")),
        ("bar", Scene("bar", percent=47)),
        ("percentBar", Scene("progress", percent=47)),
    ],
)
def test_print_displays(display, expected):
    chosen = choose(message="Printing", printer=PRINTING, settings=settings(print_display=display))
    assert chosen == expected


def test_elapsed_and_remaining_like_gingerview():
    # 2 h di stampa al 40%: totale stimato 5 h, ne mancano 3.
    printer = PrinterStatus("ready", "printing", 0.4, print_duration=7200)
    elapsed = choose(
        message="Printing", printer=printer, settings=settings(print_display="elapsed")
    )
    remaining = choose(
        message="Printing", printer=printer, settings=settings(print_display="remaining")
    )
    assert elapsed == text_scene("2h 00m")
    assert remaining == text_scene("-3h 00m")


def test_remaining_uses_slicer_estimate_at_start_then_falls_back_to_text():
    early = PrinterStatus("ready", "printing", 0.0, print_duration=60, estimated_time=3 * 3600)
    unknown = PrinterStatus("ready", "printing", 0.0)
    s = settings(print_display="remaining")
    assert choose(message="Printing", printer=early, settings=s) == text_scene("-2h 59m")
    assert choose(message="Printing", printer=unknown, settings=s) == text_scene("Printing")


def test_format_duration():
    assert format_duration(59) == "0m"
    assert format_duration(45 * 60) == "45m"
    assert format_duration(3 * 3600 + 12 * 60 + 59) == "3h 12m"


def test_idle_items_order_durations_and_serial():
    s = settings(
        idle_items=(
            IdleItem("serial", True, 4),
            IdleItem("ready", True, 6),
            IdleItem("ip", False, 3),
        )
    )
    selector = SceneSelector()
    at = lambda t, serial=None: choose(  # noqa: E731
        selector, now=t, message="G2", ip="10.0.0.2", settings=s, serial=serial
    )
    assert at(0) == text_scene("G2-0001-26", tiny=True)  # segnaposto senza /etc/g2/serial
    assert at(3.9, serial="G2-0042-26") == text_scene("G2-0042-26", tiny=True)
    assert at(4) == text_scene(READY_TEXT)
    assert at(9.9) == text_scene(READY_TEXT)
    assert at(10) == text_scene("G2-0001-26", tiny=True)  # niente IP: è spento


def test_idle_falls_back_to_ready_when_nothing_can_be_shown():
    all_off = settings(
        idle_items=(
            IdleItem("ready", False, 5),
            IdleItem("ip", False, 3),
            IdleItem("serial", False, 5),
        )
    )
    assert choose(now=1.0, message="G2", settings=all_off) == text_scene(READY_TEXT)


def test_settings_from_raw_is_tolerant():
    assert MatrixSettings.from_raw(None) == MatrixSettings()
    raw = {
        "brightness": 30,
        "printDisplay": "boh",
        "idleItems": [
            {"id": "ip", "enabled": True, "seconds": 99},
            {"id": "ip", "enabled": False, "seconds": 2},
            {"id": "altro", "enabled": True, "seconds": 2},
        ],
    }
    parsed = MatrixSettings.from_raw(raw, default_brightness=4)
    assert parsed.brightness == 4
    assert parsed.print_display == "percentBar"
    # IP in testa con la sua durata di default; le voci mancanti in coda, coi default.
    assert [i.id for i in parsed.idle_items] == ["ip", "ready", "serial", "custom"]
    assert parsed.idle_items[0] == IdleItem("ip", True, 3)


def test_custom_text_in_idle_cycle():
    s = settings(
        idle_items=(
            IdleItem("custom", True, 5),
            IdleItem("ready", False, 12),
            IdleItem("ip", False, 3),
            IdleItem("serial", False, 5),
        ),
        custom_text="Stand B12",
    )
    assert choose(now=1.0, message="G2", settings=s).text == "Stand B12"


FINISHED = PrinterStatus("ready", "complete", 1.0, print_duration=5 * 3600 + 12 * 60)


@pytest.mark.parametrize(
    ("display", "now", "expected"),
    [
        ("message", 0.0, "Finish"),
        ("duration", 0.0, "5h 12m"),
        ("both", 1.0, "Finish"),
        ("both", 5.0, "5h 12m"),
    ],
)
def test_after_print(display, now, expected):
    s = settings(after_print_display=display)
    assert choose(now=now, message="Finish", printer=FINISHED, settings=s).text == expected


def test_after_print_without_duration_keeps_message():
    s = settings(after_print_display="duration")
    assert choose(message="Cancel", printer=None, settings=s).text == "Cancel"


def test_return_to_idle_after_minutes():
    s = settings(return_to_idle_minutes=30)
    selector = SceneSelector()
    early = choose(selector, now=0.0, message="Finish", settings=s, message_age=29 * 60)
    late = choose(selector, now=1.0, message="Finish", settings=s, message_age=30 * 60)
    assert early.text == "Finish"
    assert late.text == READY_TEXT
    # 0 = mai; età sconosciuta = non si torna.
    never = settings(return_to_idle_minutes=0)
    assert choose(message="Finish", settings=never, message_age=99999).text == "Finish"
    assert choose(message="Finish", settings=s, message_age=None).text == "Finish"


def test_scroll_speed_goes_into_text_scenes():
    fast = choose(message="Finish", settings=settings(scroll_speed="fast"))
    assert fast.scroll_px == 12.5
    assert choose(message="Printing", printer=PRINTING).scroll_px == 10.0


def test_finish_messages_from_env():
    config = MatrixConfig.from_env({"MATRIX_FINISH_MESSAGES": "Fine, Annullata"})
    assert config.finish_messages == ("Fine", "Annullata")

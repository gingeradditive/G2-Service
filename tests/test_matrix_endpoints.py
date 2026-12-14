"""`/service/matrix`: mock in memoria e implementazione reale sui file (docs 06 — API)."""

import asyncio
import json

import pytest
import scene

from src.models.matrix import MatrixRequest, MatrixStatus, default_idle_items
from src.services.matrix.real import FileMatrixService
from src.settings import Settings

DEFAULT = {
    "enabled": True,
    "brightness": 1,
    "printDisplay": "percentBar",
    "idleItems": [
        {"id": "ready", "enabled": True, "seconds": 12},
        {"id": "ip", "enabled": True, "seconds": 3},
        {"id": "serial", "enabled": False, "seconds": 5},
        {"id": "custom", "enabled": False, "seconds": 5},
    ],
    "customText": "Ginger Additive",
    "afterPrintDisplay": "message",
    "returnToIdleMinutes": 0,
    "scrollSpeed": "normal",
}


def test_default(client):
    response = client.get("/service/matrix")
    assert response.status_code == 200
    assert response.json() == DEFAULT


def test_partial_update_keeps_other_fields(client):
    assert client.post("/service/matrix", json={"brightness": 7}).json() == {
        **DEFAULT,
        "brightness": 7,
    }
    assert client.post("/service/matrix", json={"enabled": False}).json() == {
        **DEFAULT,
        "enabled": False,
        "brightness": 7,
    }
    items = [
        {"id": "serial", "enabled": True, "seconds": 4},
        {"id": "custom", "enabled": True, "seconds": 6},
        {"id": "ready", "enabled": True, "seconds": 10},
        {"id": "ip", "enabled": False, "seconds": 3},
    ]
    body = {
        "printDisplay": "remaining",
        "idleItems": items,
        "customText": "Stand B12",
        "afterPrintDisplay": "both",
        "returnToIdleMinutes": 30,
        "scrollSpeed": "fast",
    }
    expected = {**DEFAULT, "enabled": False, "brightness": 7, **body}
    assert client.post("/service/matrix", json=body).json() == expected
    assert client.get("/service/matrix").json() == expected


def _items(**overrides):
    items = [dict(item) for item in DEFAULT["idleItems"]]
    for item in items:
        item.update(overrides.get(item["id"], {}))
    return items


@pytest.mark.parametrize(
    "body",
    [
        {"brightness": 16},
        {"brightness": -1},
        {"enabled": "boh"},
        {"printDisplay": "eta"},
        {"idleItems": _items(ready={"enabled": False}, ip={"enabled": False})},
        {"customText": "   "},
        {"customText": "a" * 41},
        {"customText": "riga\nnuova"},
        {"afterPrintDisplay": "eta"},
        {"returnToIdleMinutes": 241},
        {"returnToIdleMinutes": -1},
        {"scrollSpeed": "turbo"},
        {"idleItems": _items(ip={"seconds": 0})},
        {"idleItems": _items(ip={"seconds": 61})},
        {"idleItems": DEFAULT["idleItems"][:2]},
        {"idleItems": DEFAULT["idleItems"] + [DEFAULT["idleItems"][0]]},
    ],
)
def test_invalid_values_are_rejected(client, body):
    assert client.post("/service/matrix", json=body).status_code == 422


def test_defaults_match_the_matrix_service():
    """Il servizio della matrice ha i suoi default per quando matrix.json manca: devono essere
    gli stessi che l'API mostra a GingerView, o la pagina direbbe una cosa e la matrice
    ne farebbe un'altra."""
    from src.models import matrix as m

    api = MatrixStatus(
        enabled=True,
        brightness=m.DEFAULT_BRIGHTNESS,
        print_display=m.DEFAULT_PRINT_DISPLAY,
        idle_items=default_idle_items(),
        custom_text=m.DEFAULT_CUSTOM_TEXT,
        after_print_display=m.DEFAULT_AFTER_PRINT_DISPLAY,
        return_to_idle_minutes=m.DEFAULT_RETURN_TO_IDLE_MINUTES,
        scroll_speed=m.DEFAULT_SCROLL_SPEED,
    )
    defaults = scene.MatrixSettings()
    assert api.brightness == defaults.brightness == scene.DEFAULT_BRIGHTNESS
    assert api.print_display == defaults.print_display
    assert api.custom_text == defaults.custom_text
    assert api.after_print_display == defaults.after_print_display
    assert api.return_to_idle_minutes == defaults.return_to_idle_minutes
    assert api.scroll_speed == defaults.scroll_speed
    assert set(m.IDLE_ITEM_IDS) == set(scene.IDLE_ITEM_IDS)
    assert m.CUSTOM_TEXT_MAX == scene.CUSTOM_TEXT_MAX
    assert m.RETURN_TO_IDLE_MAX_MINUTES == scene.RETURN_TO_IDLE_MAX_MINUTES
    assert [(i.id, i.enabled, i.seconds) for i in api.idle_items] == [
        (i.id, i.enabled, i.seconds) for i in defaults.idle_items
    ]


@pytest.fixture
def real_service(tmp_path) -> FileMatrixService:
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        mock=False,
        mock_scenario=None,
        etc_dir=tmp_path / "etc" / "g2",
        printer_data_dir=tmp_path / "printer_data",
        media_dir=tmp_path / "media",
        matrix_run_dir=tmp_path / "run" / "g2-matrix",
    )
    return FileMatrixService(settings)


def test_real_off_is_a_file_in_run(real_service, tmp_path):
    off = tmp_path / "run" / "g2-matrix" / "off"
    status = asyncio.run(real_service.update(MatrixRequest(enabled=False)))
    assert status.enabled is False
    assert off.exists()
    status = asyncio.run(real_service.update(MatrixRequest(enabled=True)))
    assert status.enabled is True
    assert not off.exists()


def test_real_settings_persist_in_etc_and_the_daemon_reads_them(real_service, tmp_path):
    asyncio.run(real_service.update(MatrixRequest(brightness=9, print_display="elapsed")))
    saved = tmp_path / "etc" / "g2" / "matrix.json"
    assert json.loads(saved.read_text()) == {"brightness": 9, "printDisplay": "elapsed"}
    assert oct(saved.stat().st_mode & 0o777) == "0o644"
    assert asyncio.run(real_service.status()).brightness == 9
    # Il formato del file è un contratto con matrix/scene.py.
    read_back = scene.MatrixSettings.from_raw(json.loads(saved.read_text()))
    assert (read_back.brightness, read_back.print_display) == (9, "elapsed")


def test_real_corrupted_settings_fall_back_to_default(real_service, tmp_path):
    saved = tmp_path / "etc" / "g2" / "matrix.json"
    saved.parent.mkdir(parents=True)
    saved.write_text("{rovinato")
    assert asyncio.run(real_service.status()).brightness == 1
    # Un campo sbagliato non si porta dietro gli altri.
    saved.write_text(json.dumps({"brightness": 5, "printDisplay": "boh", "idleItems": "x"}))
    status = asyncio.run(real_service.status())
    assert (status.brightness, status.print_display) == (5, "percentBar")
    assert status.idle_items == default_idle_items()


def test_old_settings_file_gains_the_new_idle_item(real_service, tmp_path):
    """Un matrix.json scritto prima della voce `custom` non perde le scelte fatte."""
    saved = tmp_path / "etc" / "g2" / "matrix.json"
    saved.parent.mkdir(parents=True)
    old = [
        {"id": "ip", "enabled": True, "seconds": 7},
        {"id": "ready", "enabled": False, "seconds": 12},
        {"id": "serial", "enabled": True, "seconds": 5},
    ]
    saved.write_text(json.dumps({"idleItems": old}))
    items = asyncio.run(real_service.status()).idle_items
    assert [(i.id, i.enabled, i.seconds) for i in items] == [
        ("ip", True, 7),
        ("ready", False, 12),
        ("serial", True, 5),
        ("custom", False, 5),
    ]


def test_frame(client, real_service, tmp_path):
    assert client.get("/service/matrix/frame").json()["available"] is False
    run = tmp_path / "run" / "g2-matrix"
    run.mkdir(parents=True)
    rows = ["1" + "0" * 63] * 8
    (run / "frame").write_text(
        json.dumps({"width": 64, "height": 8, "rows": rows, "brightness": 3})
    )
    frame = client.get("/service/matrix/frame").json()
    assert frame == {"available": True, "width": 64, "height": 8, "rows": rows, "brightness": 3}

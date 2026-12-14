"""Implementazione di `MatrixService` sopra i file che legge `g2-matrix`.

Vale sia sulla macchina sia in sviluppo: scrive solo due file, e in mock `Settings` li porta in
`.devdata` (docs 06 — Provarla in locale).
"""

import json
import logging
import os
import tempfile
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from src.errors import InternalError
from src.models.matrix import (
    BRIGHTNESS_MAX,
    BRIGHTNESS_MIN,
    CUSTOM_TEXT_MAX,
    DEFAULT_AFTER_PRINT_DISPLAY,
    DEFAULT_BRIGHTNESS,
    DEFAULT_CUSTOM_TEXT,
    DEFAULT_PRINT_DISPLAY,
    DEFAULT_RETURN_TO_IDLE_MINUTES,
    DEFAULT_SCROLL_SPEED,
    RETURN_TO_IDLE_MAX_MINUTES,
    AfterPrintDisplay,
    IdleItem,
    MatrixFrame,
    MatrixRequest,
    MatrixStatus,
    PrintDisplay,
    ScrollSpeed,
    default_idle_items,
)
from src.settings import Settings

logger = logging.getLogger(__name__)

_PRINT_DISPLAY = TypeAdapter(PrintDisplay)
_AFTER_PRINT = TypeAdapter(AfterPrintDisplay)
_SCROLL_SPEED = TypeAdapter(ScrollSpeed)
_IDLE_ITEM = TypeAdapter(IdleItem)


class FileMatrixService:
    def __init__(self, settings: Settings) -> None:
        self._off_file = settings.matrix_run_dir / "off"
        self._frame_file = settings.matrix_run_dir / "frame"
        self._settings_file = settings.matrix_settings_file

    async def status(self) -> MatrixStatus:
        stored = self._read_settings()
        return MatrixStatus(
            enabled=not self._off_file.exists(),
            brightness=_brightness(stored.get("brightness")),
            print_display=_print_display(stored.get("printDisplay")),
            idle_items=_idle_items(stored.get("idleItems")),
            custom_text=_custom_text(stored.get("customText")),
            after_print_display=_choice(
                _AFTER_PRINT, stored.get("afterPrintDisplay"), DEFAULT_AFTER_PRINT_DISPLAY
            ),
            return_to_idle_minutes=_minutes(stored.get("returnToIdleMinutes")),
            scroll_speed=_choice(_SCROLL_SPEED, stored.get("scrollSpeed"), DEFAULT_SCROLL_SPEED),
        )

    async def frame(self) -> MatrixFrame:
        """Il frame che `g2-matrix` ha pubblicato per ultimo in `<run>/frame`."""
        try:
            raw = json.loads(self._frame_file.read_text(encoding="utf-8"))
            return MatrixFrame(available=True, **raw)
        except (OSError, ValueError, TypeError):
            # Servizio non attivo (o file a metà, non dovrebbe succedere: è scritto atomico).
            return MatrixFrame(available=False, width=64, height=8, rows=[], brightness=0)

    async def update(self, request: MatrixRequest) -> MatrixStatus:
        changes = request.model_dump(by_alias=True, exclude_none=True, exclude={"enabled"})
        try:
            if request.enabled is not None:
                self._set_enabled(request.enabled)
            if changes:
                self._write_settings({**self._read_settings(), **changes})
        except OSError as exc:
            raise InternalError(f"Impostazioni della matrice non salvate: {exc}") from exc
        logger.info("Matrice: %s", request.model_dump(exclude_none=True))
        return await self.status()

    def _set_enabled(self, enabled: bool) -> None:
        if enabled:
            self._off_file.unlink(missing_ok=True)
            return
        # Di norma la cartella la crea systemd per g2-matrix; se il servizio non è ancora
        # partito la si crea qui, e lo spegnimento vale comunque appena parte.
        self._off_file.parent.mkdir(parents=True, exist_ok=True)
        self._off_file.touch()

    def _read_settings(self) -> dict:
        try:
            raw = json.loads(self._settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Assente (mai impostata) o rovinato da uno spegnimento brusco: valgono i default.
            return {}
        return raw if isinstance(raw, dict) else {}

    def _write_settings(self, data: dict) -> None:
        """Scrittura atomica: file temporaneo nella stessa cartella, fsync, rename. Una SD
        spenta subito dopo un salvataggio non deve lasciare un JSON a metà (docs 08)."""
        path: Path = self._settings_file
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            # Leggibile da g2-matrix, che gira come `pi` mentre questo servizio è root.
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


# Ogni campo si legge per conto suo: un valore rovinato prende il default senza trascinarsi
# dietro gli altri, come fa `MatrixSettings.from_raw` nel servizio della matrice.


def _brightness(value: object) -> int:
    if isinstance(value, int) and BRIGHTNESS_MIN <= value <= BRIGHTNESS_MAX:
        return value
    return DEFAULT_BRIGHTNESS


def _print_display(value: object) -> PrintDisplay:
    return _choice(_PRINT_DISPLAY, value, DEFAULT_PRINT_DISPLAY)


def _choice(adapter: TypeAdapter, value: object, default):
    try:
        return adapter.validate_python(value)
    except ValidationError:
        return default


def _custom_text(value: object) -> str:
    if isinstance(value, str) and 0 < len(value.strip()) <= CUSTOM_TEXT_MAX:
        return value.strip()
    return DEFAULT_CUSTOM_TEXT


def _minutes(value: object) -> int:
    if isinstance(value, int) and 0 <= value <= RETURN_TO_IDLE_MAX_MINUTES:
        return value
    return DEFAULT_RETURN_TO_IDLE_MINUTES


def _idle_items(value: object) -> list[IdleItem]:
    """Come `_parse_idle_items` di `matrix/scene.py`: voci valide nell'ordine salvato, quelle
    mancanti in coda coi default. Così una voce nuova (come `custom`) compare da sola anche in
    un `matrix.json` scritto da una versione precedente, senza perdere le scelte fatte."""
    items: list[IdleItem] = []
    for entry in value if isinstance(value, list) else []:
        try:
            item = _IDLE_ITEM.validate_python(entry)
        except ValidationError:
            continue
        if all(existing.id != item.id for existing in items):
            items.append(item)
    items += [d for d in default_idle_items() if all(i.id != d.id for i in items)]
    return items

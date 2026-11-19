"""Schemi della matrice LED (docs 06 — API).

I default devono restare uguali a quelli di `matrix/scene.py`, che il servizio della matrice
usa quando `matrix.json` manca o è rovinato: lo verifica `tests/test_matrix_endpoints.py`.
"""

from typing import Literal

from pydantic import Field, field_validator

from src.models.base import CamelModel

# I 16 livelli del registro intensità del MAX7219.
BRIGHTNESS_MIN = 0
BRIGHTNESS_MAX = 15
DEFAULT_BRIGHTNESS = 1

#: Cosa mostrare durante la stampa al posto di "Printing".
PrintDisplay = Literal["text", "percent", "bar", "percentBar", "elapsed", "remaining"]
DEFAULT_PRINT_DISPLAY: PrintDisplay = "percentBar"

#: Dopo Finish/Cancel: il messaggio, la durata della stampa conclusa, o i due alternati.
AfterPrintDisplay = Literal["message", "duration", "both"]
DEFAULT_AFTER_PRINT_DISPLAY: AfterPrintDisplay = "message"
#: Minuti dopo Finish/Cancel per tornare al ciclo di riposo; 0 = mai.
RETURN_TO_IDLE_MAX_MINUTES = 240
DEFAULT_RETURN_TO_IDLE_MINUTES = 0

#: Velocità di scorrimento dei testi più larghi della matrice.
ScrollSpeed = Literal["slow", "normal", "fast"]
DEFAULT_SCROLL_SPEED: ScrollSpeed = "normal"

#: Le voci del ciclo a stampante pronta. `custom` mostra `customText`.
IdleItemId = Literal["ready", "ip", "serial", "custom"]
IDLE_ITEM_IDS: tuple[IdleItemId, ...] = ("ready", "ip", "serial", "custom")
IDLE_SECONDS_MIN = 1
IDLE_SECONDS_MAX = 60

CUSTOM_TEXT_MAX = 40
DEFAULT_CUSTOM_TEXT = "Ginger Additive"


class IdleItem(CamelModel):
    id: IdleItemId
    enabled: bool
    seconds: int = Field(ge=IDLE_SECONDS_MIN, le=IDLE_SECONDS_MAX)


def default_idle_items() -> list[IdleItem]:
    return [
        IdleItem(id="ready", enabled=True, seconds=12),
        IdleItem(id="ip", enabled=True, seconds=3),
        IdleItem(id="serial", enabled=False, seconds=5),
        IdleItem(id="custom", enabled=False, seconds=5),
    ]


class MatrixStatus(CamelModel):
    # `false` = spenta fino al prossimo riavvio, qualunque messaggio arrivi.
    enabled: bool
    brightness: int = Field(ge=BRIGHTNESS_MIN, le=BRIGHTNESS_MAX)
    print_display: PrintDisplay
    # Nell'ordine in cui si alternano sulla matrice.
    idle_items: list[IdleItem]
    custom_text: str
    after_print_display: AfterPrintDisplay
    return_to_idle_minutes: int = Field(ge=0, le=RETURN_TO_IDLE_MAX_MINUTES)
    scroll_speed: ScrollSpeed


class MatrixRequest(CamelModel):
    """Aggiornamento parziale: i campi assenti restano come sono."""

    enabled: bool | None = None
    brightness: int | None = Field(default=None, ge=BRIGHTNESS_MIN, le=BRIGHTNESS_MAX)
    print_display: PrintDisplay | None = None
    idle_items: list[IdleItem] | None = None
    custom_text: str | None = Field(default=None, max_length=CUSTOM_TEXT_MAX)
    after_print_display: AfterPrintDisplay | None = None
    return_to_idle_minutes: int | None = Field(default=None, ge=0, le=RETURN_TO_IDLE_MAX_MINUTES)
    scroll_speed: ScrollSpeed | None = None

    @field_validator("custom_text")
    @classmethod
    def _printable_text(cls, text: str | None) -> str | None:
        if text is None:
            return None
        text = text.strip()
        if not text:
            raise ValueError("il testo non può essere vuoto")
        # Una riga sola: niente a capo né caratteri di controllo. I caratteri che la matrice
        # non ha (fuori dalla code page 437) li mostra come "?", non serve rifiutarli.
        if any(not ch.isprintable() for ch in text):
            raise ValueError("il testo contiene caratteri non stampabili")
        return text

    @field_validator("idle_items")
    @classmethod
    def _complete_and_not_empty(cls, items: list[IdleItem] | None) -> list[IdleItem] | None:
        if items is None:
            return None
        ids = [item.id for item in items]
        # Tutte le voci, ognuna una volta: l'elenco è anche l'ordine del ciclo.
        if sorted(ids) != sorted(IDLE_ITEM_IDS):
            raise ValueError(f"servono tutte le voci una volta sola: {', '.join(IDLE_ITEM_IDS)}")
        if not any(item.enabled for item in items):
            raise ValueError("almeno una voce deve essere attiva")
        return items


class MatrixFrame(CamelModel):
    """Quello che la matrice mostra adesso, per l'anteprima di GingerView."""

    # `false` se il servizio della matrice non ha ancora pubblicato niente (non attivo).
    available: bool
    width: int
    height: int
    # Una stringa per riga, `"1"` = LED acceso.
    rows: list[str]
    brightness: int

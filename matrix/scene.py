"""Cosa mostrare sulla matrice, deciso senza toccare l'hardware (docs 06 — Cosa mostra).

Qui non si importa luma né si apre niente: entrano lo stato letto dai file e da Moonraker,
esce una *scena* (testo, barra, matrice vuota). Così la logica si prova con pytest su
qualsiasi macchina, e il demone si limita a disegnare la scena che riceve.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

READY_TEXT = "G2 Ready"
ERROR_TEXT = "Error"
PAUSED_TEXT = "Paused"
# Mentre la stampante si avvia: "G2 Ready" solo quando Kalico è pronto e c'è la rete.
LOADING_TEXT = "Loading..."

# Finché la stampante non ha un seriale scritto in `/etc/g2/serial` (FAC-1) si mostra questo.
SERIAL_PLACEHOLDER = "G2-0001-26"

# Stati di Kalico (`webhooks.state`) e della stampa (`print_stats.state`) che valgono "errore".
KLIPPY_ERROR_STATES = frozenset({"shutdown", "error"})

# Scorrimento dei testi più larghi della matrice: fermo all'inizio, scorre, fermo alla fine.
# Pixel al secondo. A 9600 baud un frame dura circa 72 ms: oltre i 13 px/s non ne passa più uno
# per pixel, e il testo avanzerebbe a salti.
SCROLL_SPEEDS = {"slow": 6.0, "normal": 10.0, "fast": 12.5}
SCROLL_PX_PER_SECOND = SCROLL_SPEEDS["normal"]
SCROLL_PAUSE_SECONDS = 2.0

# Dopo una stampa, con "messaggio e durata", ognuno resta per questi secondi.
AFTER_PRINT_ALTERNATE_SECONDS = 4.0

# ---- Impostazioni scelte dall'utente (GingerView → G2-Service → /etc/g2/matrix.json) --------

#: Cosa mostrare durante la stampa al posto di "Printing".
PRINT_DISPLAYS = ("text", "percent", "bar", "percentBar", "elapsed", "remaining")
#: Cosa mostrare dopo Finish/Cancel: il messaggio, la durata della stampa, o i due alternati.
AFTER_PRINT_DISPLAYS = ("message", "duration", "both")
#: Le voci del ciclo a stampante pronta.
IDLE_ITEM_IDS = ("ready", "ip", "serial", "custom")
IDLE_SECONDS_MIN = 1
IDLE_SECONDS_MAX = 60
BRIGHTNESS_MAX = 15
CUSTOM_TEXT_MAX = 40
RETURN_TO_IDLE_MAX_MINUTES = 240


@dataclass(frozen=True)
class IdleItem:
    id: str
    enabled: bool
    seconds: int


# I default devono restare uguali a quelli di `src/models/matrix.py` (lo verifica un test).
DEFAULT_BRIGHTNESS = 1
DEFAULT_PRINT_DISPLAY = "percentBar"
DEFAULT_IDLE_ITEMS = (
    IdleItem("ready", True, 12),
    IdleItem("ip", True, 3),
    IdleItem("serial", False, 5),
    IdleItem("custom", False, 5),
)
DEFAULT_CUSTOM_TEXT = "Ginger Additive"
DEFAULT_AFTER_PRINT_DISPLAY = "message"
DEFAULT_RETURN_TO_IDLE_MINUTES = 0  # 0 = resta sul messaggio finché non arriva altro
DEFAULT_SCROLL_SPEED = "normal"


@dataclass(frozen=True)
class MatrixSettings:
    brightness: int = DEFAULT_BRIGHTNESS
    print_display: str = DEFAULT_PRINT_DISPLAY
    idle_items: tuple[IdleItem, ...] = DEFAULT_IDLE_ITEMS
    custom_text: str = DEFAULT_CUSTOM_TEXT
    after_print_display: str = DEFAULT_AFTER_PRINT_DISPLAY
    return_to_idle_minutes: int = DEFAULT_RETURN_TO_IDLE_MINUTES
    scroll_speed: str = DEFAULT_SCROLL_SPEED

    @classmethod
    def from_raw(cls, raw: object, default_brightness: int = DEFAULT_BRIGHTNESS) -> MatrixSettings:
        """Legge `matrix.json` senza mai fallire: un valore assente o non valido (file scritto a
        mano, SD rovinata) prende il default, e il resto del file vale comunque."""
        data = raw if isinstance(raw, Mapping) else {}

        brightness = data.get("brightness")
        if not (isinstance(brightness, int) and 0 <= brightness <= BRIGHTNESS_MAX):
            brightness = default_brightness

        print_display = data.get("printDisplay")
        if print_display not in PRINT_DISPLAYS:
            print_display = DEFAULT_PRINT_DISPLAY

        custom_text = data.get("customText")
        if not (isinstance(custom_text, str) and 0 < len(custom_text.strip()) <= CUSTOM_TEXT_MAX):
            custom_text = DEFAULT_CUSTOM_TEXT

        after_print = data.get("afterPrintDisplay")
        if after_print not in AFTER_PRINT_DISPLAYS:
            after_print = DEFAULT_AFTER_PRINT_DISPLAY

        minutes = data.get("returnToIdleMinutes")
        if not (isinstance(minutes, int) and 0 <= minutes <= RETURN_TO_IDLE_MAX_MINUTES):
            minutes = DEFAULT_RETURN_TO_IDLE_MINUTES

        scroll_speed = data.get("scrollSpeed")
        if scroll_speed not in SCROLL_SPEEDS:
            scroll_speed = DEFAULT_SCROLL_SPEED

        return cls(
            brightness=brightness,
            print_display=print_display,
            idle_items=_parse_idle_items(data.get("idleItems")),
            custom_text=custom_text.strip(),
            after_print_display=after_print,
            return_to_idle_minutes=minutes,
            scroll_speed=scroll_speed,
        )


def _parse_idle_items(raw: object) -> tuple[IdleItem, ...]:
    if not isinstance(raw, list):
        return DEFAULT_IDLE_ITEMS
    defaults = {item.id: item for item in DEFAULT_IDLE_ITEMS}
    items: list[IdleItem] = []
    for entry in raw:
        if not isinstance(entry, Mapping) or entry.get("id") not in defaults:
            continue
        item_id = entry["id"]
        if any(item.id == item_id for item in items):
            continue
        seconds = entry.get("seconds")
        if not (isinstance(seconds, int) and IDLE_SECONDS_MIN <= seconds <= IDLE_SECONDS_MAX):
            seconds = defaults[item_id].seconds
        items.append(IdleItem(item_id, bool(entry.get("enabled")), seconds))
    # Voci mancanti in coda, con i loro default: l'ordine scelto resta, niente sparisce.
    items += [item for item in DEFAULT_IDLE_ITEMS if all(i.id != item.id for i in items)]
    return tuple(items)


def _message_list(value: str | None) -> tuple[str, ...]:
    return tuple(m.strip() for m in (value or "").split(",") if m.strip())


@dataclass(frozen=True)
class MatrixConfig:
    """Opzioni della singola macchina, da `/etc/g2/matrix.env` (mai dalla config Kalico)."""

    progress_message: str = "Printing"
    # Il messaggio di avvio (STARTUP_GCODE): fa partire il ciclo di riposo. Le G2-Configs in giro
    # ne mandano due versioni diverse, e vanno riconosciute entrambe.
    idle_messages: tuple[str, ...] = ("G2", READY_TEXT)
    # I messaggi di fine stampa (END_PRINT, CANCEL_PRINT): dopo questi valgono le scelte
    # "dopo la stampa" (durata, ritorno al ciclo di riposo).
    finish_messages: tuple[str, ...] = ("Finish", "Cancel")
    moonraker_url: str = "http://127.0.0.1:7125"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> MatrixConfig:
        environ = os.environ if env is None else env
        default = cls()
        return cls(
            progress_message=environ.get("MATRIX_PROGRESS_MESSAGE") or default.progress_message,
            idle_messages=_message_list(environ.get("MATRIX_IDLE_MESSAGE"))
            or default.idle_messages,
            finish_messages=_message_list(environ.get("MATRIX_FINISH_MESSAGES"))
            or default.finish_messages,
            moonraker_url=(environ.get("MATRIX_MOONRAKER_URL") or default.moonraker_url).rstrip(
                "/"
            ),
        )


# ---- Stato della stampante -------------------------------------------------------------------


@dataclass(frozen=True)
class PrinterStatus:
    """Il poco che serve di Moonraker. `None` al posto dell'intero oggetto = non risponde."""

    klippy_state: str
    print_state: str
    progress: float  # 0.0–1.0, `virtual_sdcard.progress` come in GingerView
    print_duration: float = 0.0  # secondi di stampa, pause escluse (`print_stats`)
    filename: str = ""
    estimated_time: float | None = None  # stima dello slicer, dai metadati del file

    @property
    def percent(self) -> int:
        # Stesso arrotondamento di GingerView (`Math.round`), così i due numeri coincidono. Si
        # ferma a 99: una stampa in corso non è mai al 100%, quando finisce arriva "Finish".
        return min(99, int(min(max(self.progress, 0.0), 1.0) * 100 + 0.5))

    @property
    def remaining_seconds(self) -> float | None:
        """Come `DashboardPrintJobPanel` di GingerView: dal ritmo reale appena c'è un minimo
        di avanzamento, prima dalla stima dello slicer, altrimenti sconosciuto."""
        if self.progress > 0.001 and self.print_duration > 0:
            return max(0.0, self.print_duration / self.progress - self.print_duration)
        if self.estimated_time and self.estimated_time > 0:
            return max(0.0, self.estimated_time - self.print_duration)
        return None


def parse_printer_status(payload: Mapping) -> PrinterStatus:
    """Legge la risposta di `/printer/objects/query?webhooks&print_stats&virtual_sdcard`."""
    status = payload.get("result", {}).get("status", {})
    print_stats = status.get("print_stats", {})
    return PrinterStatus(
        klippy_state=str(status.get("webhooks", {}).get("state", "")),
        print_state=str(print_stats.get("state", "")),
        progress=float(status.get("virtual_sdcard", {}).get("progress") or 0.0),
        print_duration=float(print_stats.get("print_duration") or 0.0),
        filename=str(print_stats.get("filename") or ""),
    )


def format_duration(seconds: float) -> str:
    """`3h 12m`, `45m`: sulla matrice bastano i minuti, e cambia al massimo una volta al minuto."""
    minutes = int(seconds // 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


# ---- Scene -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scene:
    """Una cosa da disegnare: `kind` è `blank`, `text`, `bar` o `progress` (% e barra)."""

    kind: str
    text: str = ""
    # Il font piccolo (4 px a carattere) serve a IP e seriale, che col normale non stanno.
    tiny: bool = False
    percent: int = 0
    # Velocità dello scorrimento, per i testi più larghi della matrice.
    scroll_px: float = SCROLL_PX_PER_SECOND
    # In negativo: sfondo acceso e scritta spenta, per ciò che si deve notare da lontano.
    inverted: bool = False


BLANK = Scene("blank")


def text_scene(text: str, *, tiny: bool = False) -> Scene:
    return Scene("text", text=text, tiny=tiny) if text else BLANK


ERROR_SCENE = Scene("text", text=ERROR_TEXT, inverted=True)


def print_scene(display: str, printer: PrinterStatus, fallback: str) -> Scene:
    """La scena di una stampa in corso, secondo la scelta dell'utente."""
    if display == "percent":
        return text_scene(f"{printer.percent}%")
    if display == "bar":
        return Scene("bar", percent=printer.percent)
    if display == "percentBar":
        return Scene("progress", percent=printer.percent)
    if display == "elapsed":
        return text_scene(format_duration(printer.print_duration))
    if display == "remaining":
        remaining = printer.remaining_seconds
        # Il meno distingue il conto alla rovescia dal tempo trascorso, in 64 px.
        return (
            text_scene(f"-{format_duration(remaining)}")
            if remaining is not None
            else (text_scene(fallback))
        )
    return text_scene(fallback)


@dataclass
class SceneSelector:
    """Sceglie la scena a ogni giro del demone.

    Ha un solo pezzo di stato: da quando è iniziato il ciclo di riposo, perché il ciclo parta
    sempre dalla prima voce e non a metà.
    """

    config: MatrixConfig = field(default_factory=MatrixConfig)
    _idle_since: float | None = None

    def choose(
        self,
        *,
        now: float,
        enabled: bool,
        message: str | None,
        printer: PrinterStatus | None,
        ip: str | None,
        settings: MatrixSettings | None = None,
        serial: str | None = None,
        message_age: float | None = None,
    ) -> Scene:
        """`message_age`: secondi da quando è arrivato il messaggio (dall'mtime del file,
        così vale anche dopo un riavvio del servizio); `None` se non si sa."""
        settings = settings or MatrixSettings()
        scene = self._choose(now, enabled, message, printer, ip, settings, serial, message_age)
        if scene.kind == "text":
            return replace(scene, scroll_px=SCROLL_SPEEDS[settings.scroll_speed])
        return scene

    def _choose(
        self,
        now: float,
        enabled: bool,
        message: str | None,
        printer: PrinterStatus | None,
        ip: str | None,
        settings: MatrixSettings,
        serial: str | None,
        message_age: float | None,
    ) -> Scene:
        finished = message in self.config.finish_messages
        back_to_idle = (
            finished
            and settings.return_to_idle_minutes > 0
            and message_age is not None
            and message_age >= settings.return_to_idle_minutes * 60
        )
        # Nessun messaggio = Kalico non ha ancora mandato quello di avvio: si sta accendendo.
        idle = message is None or message in self.config.idle_messages or back_to_idle
        if not idle:
            self._idle_since = None

        # Priorità: spenta → errore → pausa → stampa → avvio → riposo → fine stampa → ultimo
        # messaggio.
        if not enabled:
            return BLANK
        if printer is not None:
            if printer.klippy_state in KLIPPY_ERROR_STATES or printer.print_state == "error":
                return ERROR_SCENE
            if printer.print_state == "paused":
                return text_scene(PAUSED_TEXT)
            if message == self.config.progress_message and printer.print_state == "printing":
                return print_scene(settings.print_display, printer, message)
        if self._loading(idle, printer, ip):
            # Il ciclo di riposo parte da capo quando la stampante è davvero pronta.
            self._idle_since = None
            return text_scene(LOADING_TEXT)
        if idle:
            if self._idle_since is None:
                self._idle_since = now
            return self._idle_scene(now - self._idle_since, settings, ip, serial)
        if finished:
            return after_print_scene(settings.after_print_display, message, printer, now)
        return text_scene(message or "")

    @staticmethod
    def _loading(idle: bool, printer: PrinterStatus | None, ip: str | None) -> bool:
        """La stampante si sta ancora avviando: Kalico non è pronto, o (a riposo) Moonraker non
        risponde o manca la rete. Senza rete GingerView non si apre, quindi non è "pronta".

        TODO(AP-4): se la rete non arriva, la stampante aprirà l'Access Point e qui si mostrerà
        "WiFi setup" (docs/TODO.md).
        """
        if printer is not None and printer.klippy_state == "startup":
            return True
        return idle and (printer is None or printer.klippy_state != "ready" or not ip)

    @staticmethod
    def _idle_scene(
        elapsed: float, settings: MatrixSettings, ip: str | None, serial: str | None
    ) -> Scene:
        cycle: list[tuple[Scene, int]] = []
        for item in settings.idle_items:
            if not item.enabled:
                continue
            if item.id == "ready":
                cycle.append((text_scene(READY_TEXT), item.seconds))
            elif item.id == "ip" and ip:  # senza rete la voce si salta
                cycle.append((text_scene(ip, tiny=True), item.seconds))
            elif item.id == "serial":
                cycle.append((text_scene(serial or SERIAL_PLACEHOLDER, tiny=True), item.seconds))
            elif item.id == "custom":
                cycle.append((text_scene(settings.custom_text), item.seconds))
        if not cycle:
            # Nessuna voce mostrabile (tutte spente): meglio dire che la stampante è pronta che
            # lasciare la matrice vuota come se fosse rotta.
            return text_scene(READY_TEXT)
        t = elapsed % sum(seconds for _, seconds in cycle)
        for scene, seconds in cycle:
            if t < seconds:
                return scene
            t -= seconds
        return cycle[-1][0]


def after_print_scene(
    display: str, message: str, printer: PrinterStatus | None, now: float
) -> Scene:
    """Dopo Finish/Cancel: il messaggio, la durata della stampa appena finita, o i due
    alternati. Senza una durata nota (Moonraker giù) resta il messaggio."""
    duration = printer.print_duration if printer is not None else 0.0
    if display == "message" or duration <= 0:
        return text_scene(message)
    duration_scene = text_scene(format_duration(duration))
    if display == "duration":
        return duration_scene
    phase = now % (2 * AFTER_PRINT_ALTERNATE_SECONDS)
    return text_scene(message) if phase < AFTER_PRINT_ALTERNATE_SECONDS else duration_scene


def scroll_offset(
    text_width: int,
    matrix_width: int,
    elapsed: float,
    px_per_second: float = SCROLL_PX_PER_SECOND,
) -> int:
    """Di quanti pixel spostare a sinistra un testo, `elapsed` secondi dopo che è comparso.

    Un testo che sta nella matrice non si muove (lo si centra altrove). Uno più largo resta
    fermo all'inizio, scorre finché la sua fine arriva al bordo destro, resta fermo e
    ricomincia: si legge tutto senza mai vedere la matrice vuota.
    """
    overflow = text_width - matrix_width
    if overflow <= 0:
        return 0
    travel = overflow / px_per_second
    cycle = SCROLL_PAUSE_SECONDS + travel + SCROLL_PAUSE_SECONDS
    t = elapsed % cycle
    if t < SCROLL_PAUSE_SECONDS:
        return 0
    if t < SCROLL_PAUSE_SECONDS + travel:
        return int((t - SCROLL_PAUSE_SECONDS) * px_per_second)
    return overflow

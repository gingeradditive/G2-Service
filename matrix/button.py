"""Il pulsante su GPIO4 (docs 09): informazioni sulla matrice e reset di rete.

Due parti separate, come `scene.py` e `display.py`:

- `ButtonPanel` è la logica: riceve pressioni e rilasci con il loro istante e dice quale scena
  mostrare al posto di quella normale. Niente hardware, si prova con un orologio finto;
- `GpioButton` legge il pin con libgpiod e chiama il pannello.

Il reset di rete è **solo un segnaposto**: mostra un messaggio e non tocca la rete.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta

from scene import (
    SCROLL_PAUSE_SECONDS,
    SCROLL_SPEEDS,
    SERIAL_PLACEHOLDER,
    MatrixSettings,
    PrinterStatus,
    Scene,
    text_scene,
)

logger = logging.getLogger("g2-matrix")

GPIO_CHIP = "/dev/gpiochip0"
GPIO_LINE = 4  # pin 7; l'altro contatto va a GND (pin 9)
DEBOUNCE = timedelta(milliseconds=30)

# Fra i due limiti non succede niente: è chi ha iniziato una pressione lunga e ci ha ripensato.
SHORT_PRESS_MAX_SECONDS = 1.0
LONG_PRESS_SECONDS = 5.0

# Prima il titolo (che cosa si sta per leggere), poi il valore. Passato anche quello, senza altri
# tocchi, la matrice torna a quello che mostrerebbe da sola.
TITLE_SECONDS = 2.0
INFO_SECONDS = 10.0
NETWORK_RESET_SECONDS = 5.0

NETWORK_RESET_TEXT = "WiFi setup"
ETHERNET_TEXT = "Ethernet"
# Font piccolo per i due avvisi: col normale superano di pochi pixel i 64 della matrice.
_NO_NETWORK = text_scene("No network", tiny=True)

#: Le informazioni, nell'ordine in cui le scorre la pressione breve.
INFO_ITEMS = ("ip", "network", "serial")
# Tutti nel font piccolo: "IP address" col normale non sta nei 64 pixel.
INFO_TITLES = {"ip": "IP address", "network": "Network", "serial": "Serial"}

# Con una stampa in corso o in pausa la pressione lunga si ignora.
BUSY_PRINT_STATES = frozenset({"printing", "paused"})


class ButtonPanel:
    """Trasforma i gesti in scene. `press` e `release` arrivano dal thread del GPIO, `scene`
    dal ciclo di disegno: da qui il lock."""

    def __init__(self, text_width: Callable[[Scene], int], matrix_width: int) -> None:
        self._text_width = text_width
        self._matrix_width = matrix_width
        self._lock = threading.Lock()
        self._pressed_at: float | None = None
        self._long_done = False
        self._item: int | None = None
        self._item_since = 0.0
        self._reset_since: float | None = None

    def press(self, now: float) -> None:
        with self._lock:
            self._pressed_at = now
            self._long_done = False

    def release(self, now: float) -> None:
        with self._lock:
            # Senza una pressione vista prima (pulsante già chiuso all'avvio, disturbo) il
            # rilascio non vale niente.
            if self._pressed_at is None:
                return
            duration = now - self._pressed_at
            self._pressed_at = None
            if duration < SHORT_PRESS_MAX_SECONDS:
                self._item = 0 if self._item is None else (self._item + 1) % len(INFO_ITEMS)
                self._item_since = now
                self._reset_since = None

    def scene(
        self,
        now: float,
        *,
        enabled: bool,
        settings: MatrixSettings,
        printer: PrinterStatus | None,
        ip: str | None,
        network: str | None,
        serial: str | None,
    ) -> Scene | None:
        """La scena chiesta con il pulsante, o `None` se vale quella normale."""
        with self._lock:
            self._check_long_press(now, printer)
            if not enabled:
                # Spenta da GingerView: resta spenta, e le pressioni fatte nel frattempo non
                # devono ricomparire quando si riaccende.
                self._item = self._reset_since = None
                return None
            if self._reset_since is not None:
                if now - self._reset_since < NETWORK_RESET_SECONDS:
                    return self._with_speed(text_scene(NETWORK_RESET_TEXT, tiny=True), settings)
                self._reset_since = None
            if self._item is None:
                return None
            shown = now - self._item_since
            if shown < TITLE_SECONDS:
                title = text_scene(INFO_TITLES[INFO_ITEMS[self._item]], tiny=True)
                return self._with_speed(title, settings)
            scene = self._with_speed(
                _info_scene(INFO_ITEMS[self._item], ip, network, serial), settings
            )
            if shown - TITLE_SECONDS >= self._info_seconds(scene):
                self._item = None
                return None
            return scene

    def _check_long_press(self, now: float, printer: PrinterStatus | None) -> None:
        if self._pressed_at is None or self._long_done:
            return
        if now - self._pressed_at < LONG_PRESS_SECONDS:
            return
        self._long_done = True  # una volta sola, anche se si continua a tenere premuto
        if printer is not None and printer.print_state in BUSY_PRINT_STATES:
            logger.info("Pulsante: pressione lunga ignorata, stampa in corso")
            return
        # SEGNAPOSTO (BTN-4): il reset vero arriva insieme all'Access Point, perché cancellare
        # le reti senza averlo lascerebbe la stampante irraggiungibile via WiFi.
        logger.info("Pulsante: reset di rete richiesto (segnaposto, la rete non viene toccata)")
        self._item = None
        self._reset_since = now

    def _info_seconds(self, scene: Scene) -> float:
        """Un testo che scorre resta almeno il tempo di leggerlo tutto una volta."""
        overflow = self._text_width(scene) - self._matrix_width
        if overflow <= 0:
            return INFO_SECONDS
        return max(INFO_SECONDS, 2 * SCROLL_PAUSE_SECONDS + overflow / scene.scroll_px)

    @staticmethod
    def _with_speed(scene: Scene, settings: MatrixSettings) -> Scene:
        return replace(scene, scroll_px=SCROLL_SPEEDS[settings.scroll_speed])


def _info_scene(item: str, ip: str | None, network: str | None, serial: str | None) -> Scene:
    # Senza rete la voce non si salta, come fa invece il ciclo di riposo: a chi ha appena premuto
    # il pulsante sembrerebbe rotto.
    if item == "ip":
        return text_scene(ip, tiny=True) if ip else _NO_NETWORK
    if item == "network":
        return text_scene(network) if network else _NO_NETWORK
    return text_scene(serial or SERIAL_PLACEHOLDER, tiny=True)


# ---- Nome della rete -------------------------------------------------------------------------


def _nmcli(*args: str) -> str:
    # LC_ALL=C: nmcli è tradotto (docs 03 — Due trappole di nmcli).
    return subprocess.run(
        ["nmcli", *args],
        capture_output=True,
        text=True,
        timeout=3,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    ).stdout


def detect_network_name() -> str | None:
    """`Ethernet` col cavo, altrimenti l'SSID. Se ci sono entrambe vince il cavo, come per l'IP.

    Si legge l'SSID dal profilo e non il nome del profilo: quello creato da `headless_nm` si
    chiama `preconfigured`.
    """
    try:
        uuids = {}
        for line in _nmcli("-t", "-f", "TYPE,STATE,CON-UUID", "device").splitlines():
            kind, _, rest = line.partition(":")
            state, _, uuid = rest.rpartition(":")
            if state == "connected":
                uuids.setdefault(kind, uuid)
        if "ethernet" in uuids:
            return ETHERNET_TEXT
        if "wifi" not in uuids:
            return None
        ssid = _nmcli("-g", "802-11-wireless.ssid", "connection", "show", "uuid", uuids["wifi"])
        # In questo formato `:` e `\` dentro un valore sono protetti da `\`.
        return re.sub(r"\\(.)", r"\1", ssid.rstrip("\n")) or None
    except (OSError, subprocess.SubprocessError):
        return None


# ---- GPIO ------------------------------------------------------------------------------------


class GpioButton(threading.Thread):
    """Legge il pulsante: chiude verso GND, con la pull-up interna, quindi basso = premuto.

    Gli istanti sono quelli del kernel (CLOCK_MONOTONIC, lo stesso di `time.monotonic`): la
    durata della pressione non risente dei ritardi del processo.
    """

    def __init__(self, panel: ButtonPanel, on_change: Callable[[], None]) -> None:
        super().__init__(name="button", daemon=True)
        self._panel = panel
        self._on_change = on_change

    def run(self) -> None:
        # Senza pulsante la matrice deve funzionare lo stesso: qualunque problema è un avviso.
        try:
            import gpiod
            from gpiod.line import Bias, Direction, Edge

            request = gpiod.request_lines(
                GPIO_CHIP,
                consumer="g2-matrix",
                config={
                    GPIO_LINE: gpiod.LineSettings(
                        direction=Direction.INPUT,
                        edge_detection=Edge.BOTH,
                        bias=Bias.PULL_UP,
                        debounce_period=DEBOUNCE,
                    )
                },
            )
        except (ImportError, OSError) as exc:
            logger.warning("Pulsante non disponibile su GPIO%d: %s", GPIO_LINE, exc)
            return
        logger.info("Pulsante in ascolto su GPIO%d", GPIO_LINE)
        with request:
            while True:
                try:
                    events = request.read_edge_events()
                except OSError as exc:
                    logger.warning("Lettura del pulsante interrotta: %s", exc)
                    return
                for event in events:
                    now = event.timestamp_ns / 1e9
                    if event.event_type is event.Type.FALLING_EDGE:
                        self._panel.press(now)
                    else:
                        self._panel.release(now)
                self._on_change()

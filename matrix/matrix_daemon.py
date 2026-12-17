#!/usr/bin/env python3
"""Servizio della matrice LED: l'unico processo che la pilota (docs 06).

Gira sempre, avviato da `g2-matrix.service`. Ascolta tre fonti e decide cosa mostrare:

- `<run>/message` — l'ultimo `LED_MESSAGE`, scritto da `run_display.sh` (Kalico);
- `<run>/off` — se esiste, la matrice resta spenta. Lo crea G2-Service da GingerView; sta in
  `/run`, che è in RAM, quindi sparisce da solo a ogni riavvio e la matrice torna accesa;
- `/etc/g2/matrix.json` — impostazioni persistenti (luminosità), scritte da G2-Service;
- Moonraker, interrogato ogni pochi secondi per avanzamento, pausa ed errori;
- il pulsante su GPIO4 (`button.py`, docs 09), che mostra IP, rete e seriale.

Niente di tutto questo passa dalla configurazione Kalico: G2-Configs viene sovrascritta dagli
aggiornamenti, `90_matrix.cfg` resta identico.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from button import ButtonPanel, GpioButton, detect_network_name
from scene import (
    MatrixConfig,
    MatrixSettings,
    PrinterStatus,
    Scene,
    SceneSelector,
    parse_printer_status,
)

logger = logging.getLogger("g2-matrix")

DEFAULT_RUN_DIR = Path("/run/g2-matrix")
DEFAULT_SETTINGS_FILE = Path("/etc/g2/matrix.json")

# Con `--preview` (matrice virtuale in locale) gli stessi file che G2-Service usa in mock: così
# GingerView → G2-Service → matrice funziona tutto sul Mac (docs 06 — Provarla in locale).
DEV_DATA_DIR = Path(__file__).resolve().parent.parent / ".devdata"
PREVIEW_RUN_DIR = DEV_DATA_DIR / "run" / "g2-matrix"
PREVIEW_SETTINGS_FILE = DEV_DATA_DIR / "etc" / "g2" / "matrix.json"

# Livello di luminosità quando nessuno l'ha scelto: è il `--brightness 16` storico (16 >> 4).
DEFAULT_LEVEL = 1

# Ogni quanto si rileggono i file e si ridisegna. Con meno di 10 messaggi al minuto mezzo
# secondo di ritardo non si nota; mentre un testo scorre si va più veloci.
STATIC_TICK_SECONDS = 0.5
# Margine dopo l'istante in cui il testo avanza di un pixel, per non svegliarsi appena prima.
SCROLL_MARGIN_SECONDS = 0.002

# Il frame si rimanda anche se non è cambiato: un reset dell'ESP o un frame perso dai disturbi
# si sistemano da soli entro questo tempo.
RESEND_SECONDS = 5.0

MOONRAKER_POLL_SECONDS = 5.0
MOONRAKER_TIMEOUT_SECONDS = 2.0
MOONRAKER_QUERY = "/printer/objects/query?webhooks&print_stats&virtual_sdcard"
MOONRAKER_METADATA = "/server/files/metadata?filename="
IP_REFRESH_SECONDS = 30.0


class Backend(Protocol):
    width: int

    def show(self, image, level: int) -> None: ...


# ---- Lettura dello stato ---------------------------------------------------------------------


@dataclass(frozen=True)
class LocalState:
    enabled: bool
    message: str | None
    settings: MatrixSettings = MatrixSettings()
    serial: str | None = None
    message_age: float | None = None  # secondi da quando è arrivato il messaggio

    @property
    def level(self) -> int:
        return self.settings.brightness


def read_local_state(run_dir: Path, settings_file: Path, default_level: int) -> LocalState:
    """Legge messaggio, interruttore, impostazioni e seriale. Ogni file può mancare o essere
    rovinato (una SD spenta di colpo): in quel caso vale il default, non si ferma la matrice."""
    message = _read_text(run_dir / "message")
    try:
        # Dall'mtime e non dall'orologio del servizio: vale anche dopo un suo riavvio.
        message_age = max(0.0, time.time() - (run_dir / "message").stat().st_mtime)
    except OSError:
        message_age = None
    try:
        raw = json.loads(settings_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    return LocalState(
        enabled=not (run_dir / "off").exists(),
        message=message,
        settings=MatrixSettings.from_raw(raw, default_brightness=default_level),
        # Il seriale di fabbrica (docs 04, FAC-1) sta accanto a matrix.json in /etc/g2.
        serial=_read_text(settings_file.parent / "serial"),
        message_age=message_age,
    )


def write_frame(run_dir: Path, image, level: int) -> None:
    """Pubblica il frame mostrato in `<run>/frame`, per l'anteprima di GingerView (via
    G2-Service). Scrittura atomica: chi legge vede sempre un frame intero. `/run` è in RAM,
    quindi anche dieci scritture al secondo durante lo scorrimento non costano niente."""
    width, height = image.size
    pixels = image.load()
    rows = ["".join("1" if pixels[x, y] else "0" for x in range(width)) for y in range(height)]
    data = json.dumps({"width": width, "height": height, "rows": rows, "brightness": level})
    tmp = run_dir / ".frame.tmp"
    try:
        tmp.write_text(data, encoding="utf-8")
        tmp.chmod(0o644)
        tmp.replace(run_dir / "frame")
    except OSError as exc:
        logger.debug("Frame non pubblicato: %s", exc)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _get_json(url: str):
    with urllib.request.urlopen(url, timeout=MOONRAKER_TIMEOUT_SECONDS) as response:
        return json.load(response)


def fetch_printer_status(base_url: str) -> PrinterStatus | None:
    try:
        return parse_printer_status(_get_json(base_url + MOONRAKER_QUERY))
    except (OSError, ValueError) as exc:
        # Normale all'avvio (Moonraker o Kalico non ancora pronti) e quando Kalico è
        # disconnesso: si mostrano i messaggi come se Moonraker non ci fosse.
        logger.debug("Moonraker non risponde: %s", exc)
        return None


def fetch_estimated_time(base_url: str, filename: str) -> float | None:
    """Stima dello slicer per il file in stampa: serve al tempo rimanente nei primi minuti,
    quando l'avanzamento è ancora troppo piccolo per dedurlo (come fa GingerView)."""
    try:
        payload = _get_json(base_url + MOONRAKER_METADATA + urllib.parse.quote(filename))
        value = payload.get("result", {}).get("estimated_time")
        return float(value) if value else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def detect_ip() -> str | None:
    """L'indirizzo con cui la stampante esce in rete, quello da aprire nel browser.

    Il `connect` di un socket UDP non manda niente: chiede solo al kernel quale interfaccia
    userebbe. Senza una rotta verso l'esterno (rete solo locale) si ripiega su `hostname -I`.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        out = subprocess.run(
            ["hostname", "-I"], capture_output=True, text=True, timeout=2, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for candidate in out.split():
        if "." in candidate and not candidate.startswith("127."):
            return candidate
    return None


class PrinterPoller(threading.Thread):
    """Interroga Moonraker e rileva l'IP fuori dal ciclo di disegno: una richiesta lenta non
    deve far scattare lo scorrimento."""

    def __init__(self, base_url: str) -> None:
        super().__init__(name="printer-poller", daemon=True)
        self._base_url = base_url
        self._lock = threading.Lock()
        self._printer: PrinterStatus | None = None
        self._ip: str | None = None
        self._network: str | None = None
        self._stop = threading.Event()

    def snapshot(self) -> tuple[PrinterStatus | None, str | None]:
        with self._lock:
            return self._printer, self._ip

    def network(self) -> str | None:
        with self._lock:
            return self._network

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        next_ip = 0.0
        # La stima dello slicer si chiede una volta per file, non a ogni giro.
        estimates: dict[str, float | None] = {}
        while not self._stop.is_set():
            printer = fetch_printer_status(self._base_url)
            if printer is not None and printer.filename:
                if printer.filename not in estimates:
                    estimates = {
                        printer.filename: fetch_estimated_time(self._base_url, printer.filename)
                    }
                printer = replace(printer, estimated_time=estimates[printer.filename])
            refresh_ip = time.monotonic() >= next_ip
            if refresh_ip:
                # Senza rete resta `None` e la matrice mostra solo "G2 Ready".
                ip = detect_ip()
                network = detect_network_name()
                next_ip = time.monotonic() + IP_REFRESH_SECONDS
            with self._lock:
                self._printer = printer
                if refresh_ip:
                    self._ip = ip
                    self._network = network
            self._stop.wait(MOONRAKER_POLL_SECONDS)


# ---- Ciclo principale ------------------------------------------------------------------------


class MatrixDaemon:
    """Un giro (`step`) = leggi lo stato, scegli la scena, disegnala se è cambiata.

    Il tempo e le fonti esterne entrano come parametri: i test fanno girare `step` con un
    orologio finto e un backend che registra le immagini.
    """

    def __init__(
        self,
        backend: Backend,
        selector: SceneSelector,
        read_state: Callable[[], LocalState],
        printer_snapshot: Callable[[], tuple[PrinterStatus | None, str | None]],
        render: Callable[[int, Scene, float], object],
        is_scrolling: Callable[[int, Scene], bool],
        publish: Callable[[object, int], None] | None = None,
        button: ButtonPanel | None = None,
        network_name: Callable[[], str | None] = lambda: None,
    ) -> None:
        self.backend = backend
        self.selector = selector
        self._read_state = read_state
        self._printer_snapshot = printer_snapshot
        self._render = render
        self._is_scrolling = is_scrolling
        self._publish = publish
        self._button = button
        self._network_name = network_name
        self._scene: Scene | None = None
        self._scene_since = 0.0
        self._last_frame: tuple[bytes, int] | None = None
        self._last_sent = 0.0
        self._last_message: str | None = None

    def step(self, now: float) -> float:
        """Esegue un giro e restituisce fra quanti secondi, contati da `now`, fare il prossimo."""
        state = self._read_state()
        printer, ip = self._printer_snapshot()
        if state.message != self._last_message:
            logger.info("Messaggio: %r", state.message)
            self._last_message = state.message

        scene = self.selector.choose(
            now=now,
            enabled=state.enabled,
            message=state.message,
            printer=printer,
            ip=ip,
            settings=state.settings,
            serial=state.serial,
            message_age=state.message_age,
        )
        if self._button is not None:
            # Chi preme il pulsante sta chiedendo quell'informazione: per qualche secondo passa
            # davanti a tutto, tranne alla matrice spenta da GingerView.
            requested = self._button.scene(
                now,
                enabled=state.enabled,
                settings=state.settings,
                printer=printer,
                ip=ip,
                network=self._network_name(),
                serial=state.serial,
            )
            scene = requested or scene
        if scene != self._scene:
            # Debug: a riposo cambia a ogni voce del ciclo, a livello info riempirebbe il journal.
            logger.debug("Scena: %s", scene)
            self._scene = scene
            self._scene_since = now

        image = self._render(self.backend.width, scene, now - self._scene_since)
        frame = (image.tobytes(), state.level)
        if frame != self._last_frame or now - self._last_sent >= RESEND_SECONDS:
            self.backend.show(image, state.level)
            if self._publish is not None and frame != self._last_frame:
                self._publish(image, state.level)
            self._last_frame = frame
            self._last_sent = now

        if self._is_scrolling(self.backend.width, scene):
            # Un giro per pixel, agganciato al momento in cui il testo avanza: i passi restano
            # tutti uguali anche se l'invio dura quasi quanto l'intervallo.
            period = 1 / scene.scroll_px
            return period - (now - self._scene_since) % period + SCROLL_MARGIN_SECONDS
        return STATIC_TICK_SECONDS


def build_backend(args: argparse.Namespace) -> Backend:
    import display

    if args.uart:
        logger.info("Matrice via seriale %s, %d moduli", args.uart, args.cascaded)
        return display.UartBackend(args.uart, args.cascaded)
    logger.info("Matrice via SPI a %d kHz, %d moduli", args.spi_speed, args.cascaded)
    return display.SpiBackend(args.cascaded, args.spi_speed)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    # Le stesse opzioni dello script storico: `MATRIX_ARGS` in /etc/g2/matrix.env resta valido.
    parser = argparse.ArgumentParser(description="Servizio della matrice LED della Stampante G2.")
    parser.add_argument("--cascaded", "-n", type=int, default=8, help="Moduli MAX7219 (8).")
    parser.add_argument(
        "--brightness",
        "-b",
        type=int,
        default=DEFAULT_LEVEL << 4,
        choices=range(0, 256),
        metavar="[0-255]",
        help="Luminosità di partenza, se GingerView non ne ha impostata una (16).",
    )
    parser.add_argument("--spi-speed", type=int, default=500, metavar="KHZ")
    parser.add_argument("--uart", metavar="DEVICE", default=None)
    parser.add_argument("--run-dir", type=Path, default=None)
    parser.add_argument("--settings-file", type=Path, default=None)
    parser.add_argument(
        "--preview",
        type=int,
        metavar="PORT",
        default=None,
        help="Solo sviluppo: matrice virtuale e Moonraker finto su http://localhost:PORT.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    args = parse_args(argv)
    preview = args.preview is not None
    run_dir = args.run_dir or Path(
        os.environ.get("MATRIX_RUN_DIR") or (PREVIEW_RUN_DIR if preview else DEFAULT_RUN_DIR)
    )
    settings_file = args.settings_file or Path(
        os.environ.get("MATRIX_SETTINGS_FILE")
        or (PREVIEW_SETTINGS_FILE if preview else DEFAULT_SETTINGS_FILE)
    )
    config = MatrixConfig.from_env()

    import display

    if preview:
        from preview import PreviewBackend

        # Sulla macchina systemd crea la cartella; qui la si crea a mano.
        run_dir.mkdir(parents=True, exist_ok=True)
        backend: Backend = PreviewBackend(args.cascaded, args.preview, run_dir, settings_file)
        if not os.environ.get("MATRIX_MOONRAKER_URL"):
            config = replace(config, moonraker_url=f"http://127.0.0.1:{args.preview}")
        logger.info("Matrice virtuale su http://localhost:%d", args.preview)
    else:
        backend = build_backend(args)
    poller = PrinterPoller(config.moonraker_url)
    poller.start()

    # Sveglia il ciclo prima della fine dell'attesa: per un pulsante premuto o per uscire.
    wake = threading.Event()
    button = ButtonPanel(
        text_width=lambda scene: display.text_width(scene.text, tiny=scene.tiny),
        matrix_width=backend.width,
    )
    if preview:
        backend.connect_button(button, wake.set)
    else:
        GpioButton(button, wake.set).start()
    daemon = MatrixDaemon(
        backend=backend,
        selector=SceneSelector(config),
        read_state=lambda: read_local_state(run_dir, settings_file, args.brightness >> 4),
        printer_snapshot=poller.snapshot,
        render=display.render_scene,
        is_scrolling=display.is_scrolling,
        publish=lambda image, level: write_frame(run_dir, image, level),
        button=button,
        network_name=poller.network,
    )

    stopping = threading.Event()

    def stop(*_args) -> None:
        stopping.set()
        wake.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info("Avviato: run=%s, impostazioni=%s, %s", run_dir, settings_file, config)
    while not stopping.is_set():
        started = time.monotonic()
        try:
            delay = daemon.step(started)
        except OSError as exc:
            # La seriale o lo SPI possono sparire per un momento: si riprova, non si esce.
            logger.warning("Scrittura sulla matrice non riuscita: %s", exc)
            delay = 1.0
        # L'attesa comprende il tempo già speso a disegnare e spedire il frame.
        wake.wait(max(0.0, started + delay - time.monotonic()))
        wake.clear()
    poller.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

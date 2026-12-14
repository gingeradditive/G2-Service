#!/usr/bin/env python3
"""Prova a mano della matrice LED, senza il servizio (docs 06 — Prove a mano).

In esercizio la matrice la pilota `g2-matrix` (matrix_daemon.py) e i messaggi arrivano da
`run_display.sh`. Questo script scrive un testo direttamente sull'hardware, per verificare
cablaggio e backend: **va fermato prima il servizio** (`sudo systemctl stop g2-matrix`),
altrimenti i due si contendono SPI o seriale.

    venv/bin/python matrix/led_matrix_display.py "Prova"
    venv/bin/python matrix/led_matrix_display.py --uart /dev/serial0 --progress 47

Resta acceso finché non lo si interrompe (luma spegne il display quando il processo termina;
con la seriale il frame viene rimandato ogni 5 secondi).
"""

import argparse
import sys
import time

import display
from scene import Scene, text_scene

RESEND_SECONDS = 5


def main() -> int:
    parser = argparse.ArgumentParser(description="Scrive un testo sulla matrice MAX7219.")
    parser.add_argument("text", nargs="?", default=None, help="Testo; se manca, da stdin.")
    parser.add_argument("--cascaded", "-n", type=int, default=8, help="Moduli MAX7219 (8).")
    parser.add_argument(
        "--brightness", "-b", type=int, default=16, choices=range(0, 256), metavar="[0-255]"
    )
    parser.add_argument(
        "--spi-speed",
        type=int,
        default=display.DEFAULT_SPI_SPEED_KHZ,
        choices=display.SPI_SPEEDS_KHZ,
        metavar="KHZ",
    )
    parser.add_argument("--uart", metavar="DEVICE", default=None)
    parser.add_argument("--tiny", action="store_true", help="Font piccolo (quello dell'IP).")
    parser.add_argument("--progress", type=int, metavar="0-100", help="Mostra la barra.")
    args = parser.parse_args()

    if args.progress is not None:
        scene = Scene("progress", percent=args.progress)
    else:
        message = args.text if args.text else sys.stdin.read().strip()
        if not message:
            parser.error("Nessun testo.")
        scene = text_scene(message, tiny=args.tiny)

    if args.uart:
        backend = display.UartBackend(args.uart, args.cascaded)
    else:
        backend = display.SpiBackend(args.cascaded, args.spi_speed)
    level = args.brightness >> 4

    print(f"Mostro {scene}")
    start = time.monotonic()
    last_sent = 0.0
    while True:
        now = time.monotonic()
        image = display.render_scene(backend.width, scene, now - start)
        scrolling = display.is_scrolling(backend.width, scene)
        if scrolling or now - last_sent >= RESEND_SECONDS:
            backend.show(image, level)
            last_sent = now
        time.sleep(0.1 if scrolling else 0.5)


if __name__ == "__main__":
    sys.exit(main())

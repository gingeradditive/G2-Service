#!/usr/bin/env python3
"""Prova del pulsante di reset su GPIO4 (docs 09): stampa pressioni, rilasci e durata.

Legge soltanto: non esegue nessun reset. Gira con il Python di sistema, che su G2-OS ha
`python3-libgpiod`, e non con il venv di G2-Service.
"""

import argparse
import sys
import time
from datetime import datetime, timedelta

try:
    import gpiod
    from gpiod.line import Bias, Direction, Edge, Value
except ImportError:
    sys.exit("Manca gpiod: usa il Python di sistema (python3) e installa python3-libgpiod")

CHIP = "/dev/gpiochip0"
# Il pulsante chiude verso GND: con la pull-up, livello basso vuol dire premuto.
PRESSED = Value.INACTIVE


def log(message: str) -> None:
    print(f"{datetime.now():%H:%M:%S.%f}"[:-3], message, flush=True)


def watch(request: gpiod.LineRequest, pin: int, seconds: float | None) -> int:
    """Stampa gli eventi fino alla scadenza o a Ctrl+C. Restituisce le pressioni viste."""
    presses = 0
    pressed_at = None
    if request.get_value(pin) == PRESSED:
        log("ATTENZIONE: risulta già premuto all'avvio (corto o pulsante normalmente chiuso?)")
    else:
        log("rilasciato: in attesa, premi il pulsante")

    deadline = None if seconds is None else time.monotonic() + seconds
    try:
        while deadline is None or time.monotonic() < deadline:
            if not request.wait_edge_events(timedelta(seconds=0.2)):
                continue
            for event in request.read_edge_events():
                # Durata dai timestamp del kernel: non risente dei ritardi di questo script.
                if event.event_type is event.Type.FALLING_EDGE:
                    presses += 1
                    pressed_at = event.timestamp_ns
                    log(f"PREMUTO     (n. {presses})")
                elif pressed_at is None:
                    log("RILASCIATO")
                else:
                    duration = (event.timestamp_ns - pressed_at) / 1e9
                    pressed_at = None
                    log(f"RILASCIATO  dopo {duration:.3f} s")
    except KeyboardInterrupt:
        print()
    return presses


def main() -> None:
    parser = argparse.ArgumentParser(description="Prova del pulsante di reset (sola lettura)")
    parser.add_argument("--pin", type=int, default=4, help="numero GPIO (default 4, cioè pin 7)")
    parser.add_argument(
        "--debounce", type=int, default=30, help="filtro in ms; 0 mostra rimbalzi e disturbi"
    )
    parser.add_argument("--seconds", type=float, help="durata (default: fino a Ctrl+C)")
    args = parser.parse_args()

    settings = gpiod.LineSettings(
        direction=Direction.INPUT,
        edge_detection=Edge.BOTH,
        bias=Bias.PULL_UP,
        debounce_period=timedelta(milliseconds=args.debounce),
    )
    try:
        request = gpiod.request_lines(CHIP, consumer="g2-test-button", config={args.pin: settings})
    except PermissionError:
        sys.exit(f"Permesso negato su {CHIP}: l'utente deve essere nel gruppo gpio")
    except OSError as error:
        sys.exit(f"GPIO{args.pin} non disponibile, forse lo usa g2-matrix (docs 09): {error}")

    print(f"GPIO{args.pin}, filtro {args.debounce} ms. Ctrl+C per uscire.")
    with request:
        presses = watch(request, args.pin, args.seconds)
    print(f"Pressioni viste: {presses}")


if __name__ == "__main__":
    main()

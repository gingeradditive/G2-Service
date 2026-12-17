"""Disegno delle scene e invio alla matrice MAX7219 (docs 06 e 08).

Due backend con la stessa interfaccia `show(image, level)`:

- **SPI** (default): la catena di MAX7219 è collegata direttamente al Raspberry Pi.
- **UART** (`--uart /dev/serial0`): un microcontrollore accanto alla matrice (ESP32-C3) la
  pilota e riceve la bitmap su una sola linea seriale lenta. Serve dove il cavo è troppo lungo
  e disturbato per lo SPI (docs 08).

La luminosità è sempre un **livello 0–15**, i 16 valori del registro intensità del MAX7219.

Cablaggio SPI (https://pinout.xyz/pinout/pin24_gpio8/):
  VCC → 5V (pin 2), GND → GND (pin 6), DIN → MOSI/GPIO10 (pin 19),
  CS → CE0/GPIO8 (pin 24), CLK → SCLK/GPIO11 (pin 23)
"""

from __future__ import annotations

import os
import termios

from luma.core.legacy import text, textsize
from luma.core.legacy.font import CP437_FONT, TINY_FONT, proportional
from PIL import Image, ImageChops, ImageDraw
from scene import Scene, scroll_offset

HEIGHT = 8

# Clock SPI in kHz. Il default di luma è 8 MHz, troppo per i cavi lunghi della G2: i fronti di
# CLK/DIN arrivano degradati, i MAX7219 leggono dati sporchi e la matrice si accende tutta rossa.
# Per un messaggio statico la velocità non conta, quindi si sta al minimo che luma accetta.
SPI_SPEEDS_KHZ = (500, 1000, 2000, 4000, 8000)
DEFAULT_SPI_SPEED_KHZ = 500

# Backend UART: un frame contiene l'intera bitmap, così il microcontrollore non deve sapere
# niente di font e testo. Formato:
#   A5 5A | moduli (1 byte) | intensità 0-15 (1 byte) | 8 righe x moduli byte | CRC-8
# Riga per riga, un byte per modulo; bit b = colonna b del modulo, a partire da sinistra.
# Il CRC-8 (polinomio 0x07) copre moduli, intensità e bitmap: un frame rovinato dai
# disturbi viene scartato e la matrice tiene l'ultimo messaggio valido.
UART_BAUD = termios.B9600
UART_HEADER = b"\xa5\x5a"

# Il font normale è proporzionale (le "i" sono strette); quello piccolo a larghezza fissa,
# perché un IP con le cifre tutte larghe uguali si legge meglio.
_NORMAL_FONT = proportional(CP437_FONT)

# Avanzamento: il numero occupa sempre lo spazio di due cifre (il 100% non esiste, vedi
# `PrinterStatus.percent`), la barra il resto.
_PERCENT_SLOT = "99%"
_PERCENT_GAP = 2


def _font(tiny: bool):
    return TINY_FONT if tiny else _NORMAL_FONT


def to_font_charset(message: str) -> str:
    """Il testo come lo vogliono i font di luma: un carattere per glifo, indicizzato con la
    posizione nella code page 437.

    luma usa `ord(c)` come indice in una tabella di 256 glifi: "€" (8364) solleverebbe un
    IndexError che fermerebbe il servizio, e "ù" (249 in Unicode) prenderebbe il glifo 249 di
    CP437, che è un altro simbolo. Si codifica in CP437 (accenti italiani compresi) e ciò che
    non esiste diventa "?".
    """
    return message.encode("cp437", errors="replace").decode("latin-1")


def text_width(message: str, *, tiny: bool = False) -> int:
    return textsize(to_font_charset(message), font=_font(tiny))[0]


def render_text(width: int, message: str, *, tiny: bool = False, offset: int = 0) -> Image.Image:
    """Testo centrato se sta nella matrice; altrimenti allineato a sinistra e spostato di
    `offset` pixel (lo scorrimento lo calcola `scene.scroll_offset`)."""
    image = Image.new("1", (width, HEIGHT))
    draw = ImageDraw.Draw(image)
    font = _font(tiny)
    message = to_font_charset(message)
    text_w, text_h = textsize(message, font=font)
    x = (width - text_w) // 2 if text_w <= width else -offset
    y = max(0, (HEIGHT - text_h) // 2)
    text(draw, (x, y), message, fill="white", font=font)
    return image


def render_progress(width: int, percent: int) -> Image.Image:
    """Una barra che si riempie e, alla sua destra, `47%`."""
    image = Image.new("1", (width, HEIGHT))
    draw = ImageDraw.Draw(image)
    label = f"{percent}%"
    slot = textsize(_PERCENT_SLOT, font=_NORMAL_FONT)[0]
    label_w = textsize(label, font=_NORMAL_FONT)[0]
    # Allineata a destra: la barra non si sposta quando si passa da 9% a 10%.
    text(draw, (width - label_w, 0), label, fill="white", font=_NORMAL_FONT)

    right = width - slot - _PERCENT_GAP - 1
    if right >= 4:  # su una matrice troppo corta resta solo la percentuale
        _draw_bar(draw, 0, right, percent)
    return image


def render_bar(width: int, percent: int) -> Image.Image:
    """Solo la barra, su tutta la larghezza: si legge da lontano meglio di un numero."""
    image = Image.new("1", (width, HEIGHT))
    _draw_bar(ImageDraw.Draw(image), 0, width - 1, percent)
    return image


def _draw_bar(draw: ImageDraw.ImageDraw, left: int, right: int, percent: int) -> None:
    """Contorno alto 6 righe fra `left` e `right`, riempito in proporzione."""
    draw.rectangle((left, 1, right, HEIGHT - 2), outline="white")
    inner = right - left - 1
    filled = round(inner * min(max(percent, 0), 100) / 100)
    if filled > 0:
        draw.rectangle((left + 1, 2, left + filled, HEIGHT - 3), fill="white")


def render_scene(width: int, scene: Scene, elapsed: float = 0.0) -> Image.Image:
    """Disegna una scena; `elapsed` sono i secondi da quando è comparsa, per lo scorrimento."""
    if scene.kind == "progress":
        return render_progress(width, scene.percent)
    if scene.kind == "bar":
        return render_bar(width, scene.percent)
    if scene.kind == "text":
        offset = scroll_offset(
            text_width(scene.text, tiny=scene.tiny), width, elapsed, scene.scroll_px
        )
        image = render_text(width, scene.text, tiny=scene.tiny, offset=offset)
        return ImageChops.invert(image) if scene.inverted else image
    return Image.new("1", (width, HEIGHT))


def is_scrolling(width: int, scene: Scene) -> bool:
    return scene.kind == "text" and text_width(scene.text, tiny=scene.tiny) > width


# ---- Backend UART ----------------------------------------------------------------------------


def crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def build_uart_frame(image: Image.Image, cascaded: int, level: int) -> bytes:
    """Codifica l'immagine come frame UART per il microcontrollore della matrice."""
    pixels = image.load()
    body = bytearray([cascaded, level & 0x0F])
    for y in range(HEIGHT):
        for module in range(cascaded):
            byte = 0
            for bit in range(8):
                if pixels[module * 8 + bit, y]:
                    byte |= 1 << bit
            body.append(byte)
    return UART_HEADER + bytes(body) + bytes([crc8(body)])


def open_uart(path: str) -> int:
    """Apre la seriale in modo raw, 9600 8N1, senza pyserial."""
    fd = os.open(path, os.O_WRONLY | os.O_NOCTTY)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0  # iflag
    attrs[1] = 0  # oflag: niente traduzioni
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL  # cflag: 8N1
    attrs[3] = 0  # lflag: raw
    attrs[4] = attrs[5] = UART_BAUD
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return fd


class UartBackend:
    def __init__(self, path: str, cascaded: int) -> None:
        self.path = path
        self.cascaded = cascaded
        self.width = cascaded * 8
        self._fd = open_uart(path)

    def show(self, image: Image.Image, level: int) -> None:
        os.write(self._fd, build_uart_frame(image, self.cascaded, level))
        # A 9600 baud un frame da 8 moduli dura circa 70 ms: aspettare che sia uscito tiene il
        # ritmo dello scorrimento allineato a quello che si vede.
        termios.tcdrain(self._fd)


# ---- Backend SPI -----------------------------------------------------------------------------


class SpiBackend:
    def __init__(self, cascaded: int, spi_speed_khz: int = DEFAULT_SPI_SPEED_KHZ) -> None:
        # Importati qui: esistono solo sul Raspberry (marker in requirements.txt), mentre il
        # rendering sopra serve anche ai test su qualsiasi macchina.
        from luma.core.interface.serial import noop, spi
        from luma.led_matrix.device import max7219

        serial = spi(port=0, device=0, gpio=noop(), bus_speed_hz=spi_speed_khz * 1000)
        self.device = max7219(serial, cascaded=cascaded, block_orientation=-90, rotate=0)
        self.width = self.device.width
        self._level: int | None = None

    def show(self, image: Image.Image, level: int) -> None:
        if level != self._level:
            # luma vuole un contrasto 0–255 e lo divide per 16: il livello va moltiplicato.
            self.device.contrast(level << 4)
            self._level = level
        self.device.display(image)

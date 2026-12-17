"""Matrice virtuale per provare il servizio in locale, senza stampante (docs 06).

`matrix_daemon.py --preview 8765` usa questo backend al posto di SPI o seriale e apre una
pagina su http://localhost:8765 che:

- disegna la matrice 64×8 com'è adesso, luminosità compresa;
- fa da **Moonraker finto**: stato di Kalico, stato della stampa e avanzamento si scelgono
  dalla pagina, e il servizio li legge da `/printer/objects/query` come farebbe sulla G2;
- manda i messaggi con `run_display.sh`, lo stesso comando che usa Kalico per `LED_MESSAGE`;
- ha il pulsante della stampante (docs 09), da premere o tenere premuto.

Solo per lo sviluppo: sulla macchina non viene mai avviato.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from button import ButtonPanel

RUN_DISPLAY = Path(__file__).resolve().parent / "run_display.sh"


class PreviewBackend:
    """Tiene l'ultimo frame in memoria; la pagina lo chiede ogni 100 ms."""

    def __init__(self, cascaded: int, port: int, run_dir: Path, settings_file: Path) -> None:
        self.width = cascaded * 8
        self.run_dir = run_dir
        self.settings_file = settings_file
        self.lock = threading.Lock()
        self.rows = ["0" * self.width] * 8
        self.level = 0
        self.frames = 0
        # Moonraker finto: quello che risponderebbe la stampante.
        # `hours` è la durata stimata del file: da lì tempo trascorso e stima dello slicer.
        self.printer = {"klippy": "ready", "print": "standby", "progress": 0.0, "hours": 6.0}
        self._button: ButtonPanel | None = None
        self._on_button: Callable[[], None] = lambda: None
        server = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        threading.Thread(target=server.serve_forever, name="preview", daemon=True).start()

    def connect_button(self, panel: ButtonPanel, on_change: Callable[[], None]) -> None:
        self._button, self._on_button = panel, on_change

    def press_button(self, pressed: bool) -> None:
        if self._button is None:
            return
        (self._button.press if pressed else self._button.release)(time.monotonic())
        self._on_button()

    def show(self, image, level: int) -> None:
        pixels = image.load()
        rows = ["".join("1" if pixels[x, y] else "0" for x in range(self.width)) for y in range(8)]
        with self.lock:
            self.rows, self.level = rows, level
            self.frames += 1

    def snapshot(self) -> dict:
        try:
            message = (self.run_dir / "message").read_text(encoding="utf-8").strip()
        except OSError:
            message = None
        with self.lock:
            return {
                "rows": self.rows,
                "level": self.level,
                "frames": self.frames,
                "message": message,
                "enabled": not (self.run_dir / "off").exists(),
                "printer": dict(self.printer),
            }

    def moonraker_payload(self) -> dict:
        with self.lock:
            printer = dict(self.printer)
        active = printer["print"] in {"printing", "paused", "complete", "error"}
        return {
            "result": {
                "status": {
                    "webhooks": {"state": printer["klippy"]},
                    "print_stats": {
                        "state": printer["print"],
                        "filename": "prova.gcode" if active else "",
                        # Come se la stampa andasse esattamente al ritmo stimato.
                        "print_duration": printer["progress"] * printer["hours"] * 3600,
                    },
                    "virtual_sdcard": {"progress": printer["progress"]},
                }
            }
        }

    def metadata_payload(self) -> dict:
        with self.lock:
            return {"result": {"estimated_time": self.printer["hours"] * 3600}}

    def set_printer(self, data: dict) -> None:
        with self.lock:
            if data.get("klippy") in {"ready", "startup", "shutdown", "error"}:
                self.printer["klippy"] = data["klippy"]
            if data.get("print") in {"standby", "printing", "paused", "complete", "error"}:
                self.printer["print"] = data["print"]
            if isinstance(data.get("progress"), (int, float)):
                self.printer["progress"] = min(max(float(data["progress"]), 0.0), 1.0)
            if isinstance(data.get("hours"), (int, float)) and 0 < data["hours"] <= 200:
                self.printer["hours"] = float(data["hours"])

    def send_message(self, text: str) -> None:
        # Come Kalico: il messaggio passa da run_display.sh, spezzato sugli spazi.
        subprocess.run(
            ["/bin/bash", str(RUN_DISPLAY), *text.split()],
            env={"MATRIX_RUN_DIR": str(self.run_dir), "PATH": "/usr/bin:/bin"},
            check=False,
            timeout=5,
        )


def _handler(backend: PreviewBackend) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:  # la pagina chiede un frame ogni 100 ms
            pass

        def _json(self, body: dict, status: int = 200) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path == "/":
                data = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == "/api/frame":
                self._json(backend.snapshot())
            elif self.path.startswith("/printer/objects/query"):
                self._json(backend.moonraker_payload())
            elif self.path.startswith("/server/files/metadata"):
                self._json(backend.metadata_payload())
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                body = {}
            if self.path == "/api/message" and str(body.get("text", "")).strip():
                backend.send_message(str(body["text"]).strip())
                self._json({"ok": True})
            elif self.path == "/api/printer":
                backend.set_printer(body)
                self._json({"ok": True})
            elif self.path == "/api/button":
                backend.press_button(bool(body.get("pressed")))
                self._json({"ok": True})
            else:
                self._json({"error": "bad request"}, 400)

    return Handler


PAGE = """<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Matrice virtuale</title>
<style>
  :root { color-scheme: dark; --bg:#141414; --panel:#1f1f1f; --text:#eee; --muted:#999;
          --red:#e3312d; --line:#333; }
  * { box-sizing: border-box; }
  body { margin:0; padding:24px 16px; background:var(--bg); color:var(--text);
         font:15px/1.4 system-ui, sans-serif; }
  main { max-width: 820px; margin: 0 auto; display:grid; gap:16px; }
  h1 { font-size: 1.2rem; margin: 0; }
  .matrix { background:#000; border-radius:12px; padding:14px; overflow-x:auto; }
  canvas { display:block; width:100%; max-width:780px; image-rendering:pixelated; }
  .status { color:var(--muted); font-size:.9rem; display:flex; gap:16px; flex-wrap:wrap; }
  .status b { color:var(--text); font-weight:600; }
  section { background:var(--panel); border-radius:12px; padding:16px; display:grid; gap:12px; }
  h2 { font-size:.95rem; margin:0; }
  .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  button, select, input[type=text] { font:inherit; color:var(--text); background:#2b2b2b;
          border:1px solid var(--line); border-radius:8px; padding:8px 12px; }
  button { cursor:pointer; }
  button:hover { border-color:var(--red); }
  input[type=text] { flex:1; min-width:160px; }
  input[type=range] { flex:1; accent-color:var(--red); }
  .hint { color:var(--muted); font-size:.85rem; margin:0; }
</style>
</head>
<body>
<main>
  <h1>Matrice virtuale G2</h1>
  <div class="matrix"><canvas id="m" width="780" height="98"></canvas></div>
  <div class="status">
    <span>Messaggio: <b id="msg">—</b></span>
    <span>Matrice: <b id="en">—</b></span>
    <span>Luminosità: <b id="lvl">—</b>/15</span>
    <span>Frame inviati: <b id="fr">0</b></span>
  </div>

  <section>
    <h2>LED_MESSAGE (come Kalico, via run_display.sh)</h2>
    <div class="row" id="presets"></div>
    <div class="row">
      <input type="text" id="custom"
             placeholder="Messaggio libero, anche lungo per lo scorrimento">
      <button id="send">Invia</button>
    </div>
  </section>

  <section>
    <h2>Pulsante (GPIO4)</h2>
    <div class="row"><button id="button">Premi o tieni premuto</button></div>
    <p class="hint">Breve: IP, rete, seriale. 5 s: reset di rete (segnaposto).</p>
  </section>

  <section>
    <h2>Moonraker finto</h2>
    <div class="row">
      <label>Kalico <select id="klippy">
        <option>ready</option><option>startup</option><option>shutdown</option>
        <option>error</option></select></label>
      <label>Stampa <select id="print">
        <option>standby</option><option>printing</option><option>paused</option>
        <option>complete</option><option>error</option></select></label>
    </div>
    <div class="row">
      <label>Durata stimata della stampa (ore)
        <input type="text" id="hours" value="6" size="4" inputmode="decimal"></label>
    </div>
    <div class="row">
      <span>Avanzamento</span>
      <input type="range" id="progress" min="0" max="100" value="0">
      <b id="pct">0%</b>
    </div>
    <p class="hint">Il servizio interroga Moonraker ogni 5 s, come sulla stampante: i cambi
      qui compaiono sulla matrice entro qualche secondo.</p>
  </section>
</main>
<script>
const W = 64, H = 8, C = 780 / W;
const ctx = document.getElementById('m').getContext('2d');
const $ = (id) => document.getElementById(id);
const post = (url, body) => fetch(url, { method: 'POST', body: JSON.stringify(body) });

for (const text of ['G2', 'Starting', 'Printing', 'Finish', 'Cancel']) {
  const b = document.createElement('button');
  b.textContent = text;
  b.onclick = () => post('/api/message', { text });
  $('presets').append(b);
}
$('send').onclick = () =>
  $('custom').value.trim() && post('/api/message', { text: $('custom').value });
$('custom').onkeydown = (e) => e.key === 'Enter' && $('send').onclick();
let held = false;
const setButton = (pressed) => {
  if (pressed === held) return;
  held = pressed;
  post('/api/button', { pressed });
};
$('button').onpointerdown = () => setButton(true);
window.addEventListener('pointerup', () => setButton(false));
window.addEventListener('pointercancel', () => setButton(false));
const sendPrinter = () => post('/api/printer', {
  klippy: $('klippy').value, print: $('print').value, progress: $('progress').value / 100,
  hours: parseFloat($('hours').value.replace(',', '.')) || 6 });
$('hours').onchange = () => sendPrinter();
$('klippy').onchange = $('print').onchange = sendPrinter;
$('progress').oninput = () => { $('pct').textContent = $('progress').value + '%'; };
$('progress').onchange = sendPrinter;

let synced = false;
async function tick() {
  try {
    const s = await (await fetch('/api/frame')).json();
    // Luminosità: il MAX7219 a livello 0 è fioco ma acceso, a 15 pieno.
    const on = `rgba(255, 50, 40, ${0.35 + 0.65 * s.level / 15})`;
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, 780, 98);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      ctx.fillStyle = s.rows[y][x] === '1' ? on : '#2a0b0a';
      ctx.beginPath();
      ctx.arc(x * C + C / 2, y * C + C / 2 + 1, C * 0.38, 0, Math.PI * 2);
      ctx.fill();
    }
    $('msg').textContent = s.message ?? '—';
    $('en').textContent = s.enabled ? 'accesa' : 'spenta (fino al riavvio)';
    $('lvl').textContent = s.level;
    $('fr').textContent = s.frames;
    if (!synced) {
      $('klippy').value = s.printer.klippy; $('print').value = s.printer.print;
      $('progress').value = Math.round(s.printer.progress * 100);
      $('hours').value = s.printer.hours;
      $('pct').textContent = $('progress').value + '%';
      synced = true;
    }
  } catch {}
  setTimeout(tick, 100);
}
tick();
</script>
</body>
</html>
"""

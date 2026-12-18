"""Zone escluse negli angoli superiori del volume di stampa (docs 10).

Plugin di Kalico: `install.sh` lo collega in `~/klipper/klippy/plugins/`, la cartella che
Kalico carica come `klippy/extras/` ma che git ignora. Si attiva con una sezione nella
configurazione della stampante:

    [corner_exclusion]
    size_x: 300
    size_y: 300
    size_z: 500

Le zone sono 4 cubi uguali, ognuno con un vertice su un vertice superiore del volume di
stampa (i limiti degli assi, `position_min`/`position_max`). Un movimento che **finisce**
dentro una zona viene rifiutato con un errore, come uno fuori dai limiti degli assi e in
inglese come i messaggi di Kalico; durante una stampa la stampa si ferma. Il punto di
partenza non serve controllarlo: ogni movimento parte da dove è finito il precedente.

Il controllo si aggancia a `check_move` della cinematica, che `toolhead.move()` chiama per
ogni movimento: G0/G1, archi, macro, movimenti manuali e anche quelli dell'homing.

I bordi delle zone sono fuori: un punto esattamente sul bordo è permesso, così le macro
possono parcheggiare lì (`END_PRINT`).
"""


class CornerExclusion:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.size_x = config.getfloat("size_x", above=0.0)
        self.size_y = config.getfloat("size_y", above=0.0)
        self.size_z = config.getfloat("size_z", above=0.0)
        self.kin = None
        # Valori calcolati alla connessione, quando i limiti degli assi sono noti. Prima di
        # allora il controllo non è attivo: nessun movimento parte prima di klippy:connect.
        self.clear_x = self.clear_y = None
        self.z_start = None
        self.printer.register_event_handler("klippy:connect", self._handle_connect)

    def _handle_connect(self):
        toolhead = self.printer.lookup_object("toolhead")
        self.kin = kin = toolhead.get_kinematics()
        status = kin.get_status(self.printer.get_reactor().monotonic())
        amin, amax = status["axis_minimum"], status["axis_maximum"]

        for axis, size, lo, hi in (
            ("x", self.size_x, amin.x, amax.x),
            ("y", self.size_y, amin.y, amax.y),
        ):
            # Due cubi sullo stesso asse che si toccano coprirebbero tutto il lato: non è più
            # una zona d'angolo, è quasi certamente un errore di configurazione.
            if 2.0 * size >= hi - lo:
                raise self.printer.config_error(
                    "corner_exclusion: size_%s (%.1f) must be less than half the travel"
                    " of axis %s (%.1f-%.1f)" % (axis, size, axis.upper(), lo, hi)
                )
        if self.size_z >= amax.z - amin.z:
            raise self.printer.config_error(
                "corner_exclusion: size_z (%.1f) must be less than the travel of axis Z"
                " (%.1f-%.1f)" % (self.size_z, amin.z, amax.z)
            )

        # Fascia di X (e di Y) fuori da tutti i cubi, a qualunque altezza.
        self.clear_x = (amin.x + self.size_x, amax.x - self.size_x)
        self.clear_y = (amin.y + self.size_y, amax.y - self.size_y)
        self.z_start = amax.z - self.size_z

        original_check_move = kin.check_move

        def check_move(move):
            original_check_move(move)
            self._check_move(move)

        kin.check_move = check_move

    # ------------------------------------------------------------------ controllo

    def in_zone(self, pos):
        """Vero se il punto (x, y, z) è dentro una zona. I bordi sono fuori."""
        x, y, z = pos[:3]
        if z <= self.z_start:
            return False
        if self.clear_x[0] <= x <= self.clear_x[1]:
            return False
        return not self.clear_y[0] <= y <= self.clear_y[1]

    def _check_move(self, move):
        # Prima la geometria, che costa pochi confronti e quasi sempre basta (la stampa sta
        # sotto le zone); lo stato dell'homing solo per i punti che cadono in una zona.
        if not self.in_zone(move.end_pos):
            return
        # Con un asse non azzerato le coordinate non dicono dove si trova davvero
        # l'estrusore: il controllo non avrebbe senso (docs 10 — Homing).
        homed = self.kin.get_status(self.printer.get_reactor().monotonic())["homed_axes"]
        if not all(axis in homed for axis in "xyz"):
            return
        raise move.move_error("Move into corner exclusion zone (%s)" % self._corner_name(move))

    def _corner_name(self, move):
        x, y = move.end_pos[:2]
        side_x = "X min" if x < self.clear_x[0] else "X max"
        side_y = "Y min" if y < self.clear_y[0] else "Y max"
        return "%s, %s" % (side_x, side_y)

    # ------------------------------------------------------------------ stato per le macro

    def get_status(self, eventtime):
        """`printer.corner_exclusion` nelle macro, per esempio per il parcheggio di END_PRINT.

        - `z_start`: quota da cui partono le zone. Sotto (o esattamente lì) non c'è niente
          da evitare.
        - `clear_x_min`/`clear_x_max`: fascia di X fuori da tutte le zone (bordi compresi).
        - `clear_y_min`/`clear_y_max`: lo stesso per Y.
        """
        status = {"size_x": self.size_x, "size_y": self.size_y, "size_z": self.size_z}
        if self.z_start is not None:
            status.update(
                z_start=self.z_start,
                clear_x_min=self.clear_x[0],
                clear_x_max=self.clear_x[1],
                clear_y_min=self.clear_y[0],
                clear_y_max=self.clear_y[1],
            )
        return status


def load_config(config):
    return CornerExclusion(config)

#!/usr/bin/env bash
#
# Consegna un messaggio alla matrice LED. È il comando che Kalico invoca da
# `[gcode_shell_command LED_MSG]` (vedi docs/06-matrice-led.md):
#
#   command: /bin/bash /home/pi/G2-Service/matrix/run_display.sh
#
# Non disegna niente: scrive il messaggio in /run/g2-matrix/message e termina subito. La
# matrice la pilota il servizio `g2-matrix` (matrix_daemon.py), che rilegge il file ogni mezzo
# secondo e decide cosa mostrare (avanzamento, pausa, spenta da GingerView, ...).
#
# Il messaggio arriva **spezzato in più argomenti** — Kalico passa i PARAMS separati dagli
# spazi — quindi si ricompone con "$*", altrimenti `LED_MESSAGE MSG="STAMPA IN CORSO"`
# mostrerebbe solo "STAMPA".
#
# Esce sempre con 0 tranne che senza messaggio: un errore qui diventerebbe un errore gcode e
# fermerebbe START_PRINT. Meglio una matrice che non si aggiorna di una stampa che non parte.

set -uo pipefail

MSG="$*"
RUN_DIR="${MATRIX_RUN_DIR:-/run/g2-matrix}"

if [ -z "$MSG" ]; then
	echo "run_display.sh: nessun messaggio da mostrare" >&2
	exit 1
fi

# La cartella la crea systemd all'avvio di g2-matrix: se manca, il servizio non è mai partito.
if [ ! -d "$RUN_DIR" ]; then
	echo "run_display.sh: $RUN_DIR assente, il servizio g2-matrix non è attivo" >&2
	exit 0
fi

# File temporaneo + mv nella stessa cartella: il servizio legge o il messaggio vecchio o quello
# nuovo, mai uno scritto a metà.
TMP="$(mktemp "$RUN_DIR/.message.XXXXXX")" || {
	echo "run_display.sh: non riesco a scrivere in $RUN_DIR" >&2
	exit 0
}
printf '%s\n' "$MSG" >"$TMP" && chmod 0644 "$TMP" && mv -f "$TMP" "$RUN_DIR/message" || {
	rm -f "$TMP"
	echo "run_display.sh: messaggio non consegnato" >&2
}
exit 0

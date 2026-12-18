# 06 — Matrice LED

> **Stato**: il primo modello (un processo per messaggio) è stato verificato sulla macchina vera.
> Il servizio sempre attivo `g2-matrix` descritto qui, con spegnimento da GingerView,
> avanzamento, stati automatici, "G2 Ready"/IP, luminosità e scorrimento, è implementato e
> provato con i test e il rendering in locale; **manca la verifica su una G2** (`MTX-6`).

## Cos'è

Sulla stampante è montata una **matrice di LED MAX7219** collegata al Raspberry Pi via SPI. Serve
a mostrare messaggi durante la stampa ("HEATING", "LAYER 42", il nome del job), scritti dal gcode
tramite una macro Kalico.

Non è un display di sistema e non è un'interfaccia: è un canale di output che la stampante usa
per parlare a chi le sta davanti.

La matrice è **di serie su tutte le Stampanti G2**, ed è fatta di **8 moduli MAX7219 in cascata**
(il default `--cascaded 8` del programma): non è un accessorio opzionale, e su una macchina G2
l'assenza dell'hardware è un guasto, non una configurazione.

Cablaggio (rif. [pinout.xyz](https://pinout.xyz/pinout/pin24_gpio8/)):

| Matrice | Raspberry Pi |
|---|---|
| VCC | 5V (pin 2) |
| GND | GND (pin 6) |
| DIN | MOSI / GPIO10 (pin 19) |
| CS | CE0 / GPIO8 (pin 24) |
| CLK | SCLK / GPIO11 (pin 23) |

### Clock SPI

Lo script apre lo SPI a **500 kHz**, non agli 8 MHz che `luma` usa di default. Sulla G2 i cavi
fra Raspberry e matrice sono molto lunghi: a 8 MHz i fronti di CLK e DIN arrivano degradati, i
MAX7219 leggono dati sporchi e la matrice resta **tutta rossa** invece di mostrare il messaggio.
Per un testo statico la velocità non conta (un aggiornamento di 8 moduli sono pochi kbit),
quindi si sta al minimo che `luma` accetta.

Si cambia con `--spi-speed` (in kHz: 500, 1000, 2000, 4000, 8000).

Il clock basso da solo **non basta** se il telaio non è a terra. Sulla macchina del 2026-11-09
la matrice restava rossa anche a 500 kHz, e si è sistemata solo **mettendo a terra il telaio**:
erano disturbi elettromagnetici (EMI) indotti sui cavi lunghi. Quindi, se la matrice è tutta rossa:

1. verificare che il **telaio sia a terra**;
2. poi il resto del cablaggio: massa comune fra Raspberry e matrice, CLK lontano dai cavi di
   potenza, alimentazione a 5 V che cede sugli ultimi moduli.

Il clock a 500 kHz resta comunque: non costa niente e lascia più margine contro i disturbi.

Su cavi lunghi (circa 5 m) nemmeno questo basta: le prove e la soluzione con un ESP32-C3
accanto alla matrice, collegato in seriale, sono in [08 — Matrice LED su cavo lungo](08-matrice-led-cavo-lungo.md).

## Perché sta in G2-Service

La matrice è **hardware dell'host**, non della stampante: si pilota da GPIO/SPI con privilegi di
sistema, esattamente come rete e orologio. Kalico non la conosce e Moonraker non la espone —
è lo spazio che G2-Service occupa per definizione ([01 — Cos'è G2-Service](01-panoramica.md#cosè-g2-service)).

La ragione pratica pesa quanto quella di principio: così il codice della matrice **si aggiorna
da solo**. Il blocco `[update_manager g2-service]` che è già su ogni macchina
([05](05-deploy-e-sviluppo.md#aggiornamento-tramite-lupdate_manager-di-moonraker)) fa `git pull`
e reinstalla le dipendenze: la matrice entra in quel giro senza aggiungere né un repository né
un blocco `update_manager`. Moonraker però non esegue `Scripts/install.sh`: le modifiche alla
unit `g2-matrix` o a SPI arrivano sulle macchine già installate solo rilanciando lo script a
mano. Il suo servizio systemd
(`g2-matrix`) è legato a `g2-service` con `PartOf=`: quando Moonraker riavvia `g2-service` dopo
un aggiornamento si riavvia anche la matrice, senza toccare `managed_services`.

L'alternativa — un repo `G2-MatrixController` con un proprio `update_manager` — significherebbe un
secondo venv, un secondo install script e un secondo blocco da mantenere in `moonraker.conf`, per
due file.

## Come funziona

Un solo processo possiede la matrice: **`g2-matrix`**, un servizio systemd sempre attivo
(`matrix/matrix_daemon.py`, utente `pi`). Gli altri gli lasciano dei file e lui li rilegge ogni
mezzo secondo:

```
Kalico ── LED_MESSAGE ──▶ run_display.sh ──▶ /run/g2-matrix/message
GingerView ──▶ G2-Service  POST /service/matrix ──▶ /run/g2-matrix/off
                                                └─▶ /etc/g2/matrix.json   (luminosità)
Moonraker ◀── ogni 5 s ── g2-matrix ──▶ SPI  oppure  seriale → ESP32-C3 (docs 08)
```

- **`/run/g2-matrix/message`**: l'ultimo `LED_MESSAGE`. `run_display.sh` lo scrive in modo
  atomico (file temporaneo + `mv`) e termina subito.
- **`/run/g2-matrix/off`**: se esiste, la matrice resta spenta. `/run` è in RAM: **lo
  spegnimento sparisce da solo a ogni riavvio** e la matrice torna accesa, senza logica di reset.
  La cartella è la `RuntimeDirectory` di `g2-matrix`, con `RuntimeDirectoryPreserve=yes`: un
  riavvio del solo servizio (un aggiornamento) non la svuota.
- **`/etc/g2/matrix.json`**: impostazioni che devono durare, oggi solo la luminosità
  (`{"brightness": 4}`). La scrive G2-Service, che gira come root, con permessi 0644.
- **Moonraker** (`/printer/objects/query?webhooks&print_stats&virtual_sdcard`), interrogato in
  un thread a parte ogni 5 s: una risposta lenta non fa scattare lo scorrimento.

**Niente di tutto questo sta nella configurazione Kalico.** G2-Configs viene sovrascritta dagli
aggiornamenti: `90_matrix.cfg` e le chiamate `LED_MESSAGE` nelle macro restano quelle di sempre.

## Cosa mostra

In ordine di priorità, vince la prima che vale (`matrix/scene.py`):

1. **spenta da GingerView** → matrice vuota, qualunque cosa succeda. Subito dopo, per qualche
   secondo, viene ciò che si chiede col **pulsante** ([09](09-pulsante-reset.md));
2. **"Error"**, in negativo (sfondo acceso, scritta spenta) perché si noti, se Kalico è in `shutdown`/`error` o la stampa è in errore;
3. **"Paused"** se la stampa è in pausa;
4. **la stampa** al posto del messaggio `Printing`, se la stampa è in corso, come scelto in
   GingerView (`printDisplay`):
   - `text` — la scritta `Printing`;
   - `percent` — `47%`;
   - `bar` — una barra su tutta la larghezza;
   - `percentBar` (default) — la barra e, alla sua destra, `47%`;
   - `elapsed` — tempo trascorso, `3h 12m`;
   - `remaining` — tempo rimanente, `-2h 48m` (il meno lo distingue dal trascorso in 64 px).

   Numeri identici a GingerView: percentuale da `virtual_sdcard.progress` con lo stesso
   arrotondamento (ma mai oltre 99%: a fine stampa si passa a Finish), trascorso da `print_stats.print_duration`, rimanente come
   `DashboardPrintJobPanel` (dal ritmo reale appena l'avanzamento supera lo 0,1%, prima dalla
   stima dello slicer nei metadati del file; se non c'è nessuna delle due, `Printing`). I tempi
   sono al minuto;
5. **"Loading..."** mentre la stampante si avvia: prima che Kalico mandi il messaggio di avvio,
   mentre Kalico è in `startup` (anche dopo un `FIRMWARE_RESTART`) e, al posto del ciclo di
   riposo, finché Moonraker non risponde o non c'è un indirizzo di rete. "G2 Ready" compare
   solo quando la stampante è pronta **e** raggiungibile da GingerView. Se la rete non arriva,
   un domani la stampante aprirà l'Access Point e qui comparirà `WiFi setup` (`AP-4`);
6. **il ciclo di riposo** al posto del messaggio di avvio `G2` o `G2 Ready` (e dopo Finish/Cancel, se è
   scaduto il tempo scelto in `returnToIdleMinutes`): le voci scelte in GingerView
   (`idleItems`), ognuna per i suoi secondi, nell'ordine dell'elenco. Default: "G2 Ready" 12 s,
   IP 3 s, seriale spento (5 s), testo personalizzato spento (5 s).
   - **Testo personalizzato** (`customText`, 1–40 caratteri, default "Ginger Additive"): per
     esempio il nome dello stand in fiera. Se è più largo della matrice scorre.
   - **IP**: senza schermo è il modo più rapido per sapere dove aprire GingerView. Senza rete
     la voce si salta.
   - **Seriale**: letto da `/etc/g2/serial` (FAC-1); finché manca si mostra il segnaposto
     `G2-0001-26`.
   - IP e seriale usano il font piccolo di luma (4 px a carattere) per stare fermi nei 64 px.
   - Se nessuna voce si può mostrare resta "G2 Ready";
7. **dopo una stampa**, con i messaggi `Finish`/`Cancel` (configurabili con
   `MATRIX_FINISH_MESSAGES`): il messaggio, la durata della stampa conclusa
   (`print_stats.print_duration`, `5h 12m`) o i due alternati ogni 4 s (`afterPrintDisplay`).
   Senza una durata nota resta il messaggio. Con `returnToIdleMinutes` > 0, passati quei minuti
   dall'arrivo del messaggio si torna al ciclo di riposo; l'età del messaggio si legge
   dall'mtime di `/run/g2-matrix/message`, quindi vale anche dopo un riavvio del servizio;
8. **l'ultimo messaggio** (`Starting`, …).

**Caratteri.** I font di luma hanno 256 glifi della code page 437 e li cercano con `ord(c)`:
un "€" faceva cadere il servizio (IndexError) e "ù" usciva come un altro simbolo. I testi si
convertono in CP437 (accenti italiani compresi) e i caratteri che non esistono diventano "?".

Se Moonraker non risponde (all'avvio, o con Kalico disconnesso) si salta agli ultimi due: la
matrice mostra i messaggi come se Moonraker non ci fosse.

I testi più larghi della matrice **scorrono**: fermi 2 s all'inizio, scorrono finché la fine
arriva al bordo, fermi 2 s, da capo. La velocità si sceglie in GingerView (`scrollSpeed`:
`slow` 6, `normal` 10, `fast` 12,5 px/s: di più non passa a 9600 baud). Quelli che ci stanno restano centrati e fermi.

Il frame si manda quando cambia e comunque ogni 5 s: un reset dell'ESP o un frame perso si
sistemano da soli.

## API: spegnimento e luminosità

`GET /service/matrix` →

```json
{
  "enabled": true,
  "brightness": 1,
  "printDisplay": "percentBar",
  "idleItems": [
    { "id": "ready", "enabled": true, "seconds": 12 },
    { "id": "ip", "enabled": true, "seconds": 3 },
    { "id": "serial", "enabled": false, "seconds": 5 }
  ]
}
```

`POST /service/matrix` con i soli campi da cambiare (stessa convenzione di `/service/timezone`):

- `enabled: false` spegne la matrice **fino al prossimo riavvio** (riprese per i social);
  `true` la riaccende e mostra subito quello che mostrerebbe adesso;
- `brightness` 0–15, i livelli del registro intensità del MAX7219. Se non è mai stata
  impostata vale `--brightness` di `MATRIX_ARGS` (default 16, cioè livello 1);
- `printDisplay`: `text`, `percent`, `bar`, `percentBar`, `elapsed`, `remaining`;
- `idleItems`: **tutte** le voci (`ready`, `ip`, `serial`, `custom`) una volta sola,
  nell'ordine del ciclo, con `enabled` e `seconds` 1–60; almeno una attiva. In lettura, un
  `matrix.json` di una versione precedente riceve le voci nuove in coda, coi default;
- `customText` 1–40 caratteri, una riga;
- `afterPrintDisplay`: `message`, `duration`, `both`;
- `returnToIdleMinutes` 0–240 (0 = mai);
- `scrollSpeed`: `slow`, `normal`, `fast`.

`GET /service/matrix/frame` restituisce quello che la matrice mostra adesso
(`{available, width, height, rows, brightness}`, una stringa di `0`/`1` per riga): il servizio
della matrice lo pubblica in `/run/g2-matrix/frame` a ogni cambio, e GingerView lo usa per
l'anteprima dal vivo in cima alla pagina. `available: false` se il servizio non è attivo.

Tutto tranne `enabled` resta salvato in `/etc/g2/matrix.json` (stesse chiavi camelCase) anche
dopo riavvii e aggiornamenti. Il servizio della matrice legge ogni campo per conto suo: un
valore rovinato prende il default senza trascinarsi dietro gli altri. I default stanno sia in
`src/models/matrix.py` sia in `matrix/scene.py`, e un test verifica che coincidano.

Valori fuori intervallo sono `422`. In mock scrive gli stessi file sotto `.devdata`. In GingerView sta in
*Settings → LED matrix*.

## Opzioni per macchina

In **`/etc/g2/matrix.env`**, fuori dal repository e dalla config Kalico, letto da systemd
(`EnvironmentFile`). Tutte facoltative:

| Variabile | Default | A cosa serve |
|---|---|---|
| `MATRIX_ARGS` | — | opzioni del programma, es. `--uart /dev/serial0` (docs 08), `--cascaded`, `--brightness`, `--spi-speed` |
| `MATRIX_PROGRESS_MESSAGE` | `Printing` | messaggio sostituito dall'avanzamento |
| `MATRIX_IDLE_MESSAGE` | `G2,G2 Ready` | messaggi di avvio sostituiti dal ciclo di riposo |
| `MATRIX_FINISH_MESSAGES` | `Finish,Cancel` | messaggi di fine stampa, per le scelte "dopo la stampa" |
| `MATRIX_MOONRAKER_URL` | `http://127.0.0.1:7125` | dove interrogare Moonraker |

Dopo averlo cambiato: `sudo systemctl restart g2-matrix`.

## Struttura nel repository

```
G2-Service/
├── requirements.txt          include le dipendenze della matrice, con i marker (sotto)
├── Scripts/g2-matrix.service unit systemd, installata da install.sh
└── matrix/
    ├── run_display.sh        invocato da Kalico: consegna il messaggio e termina — eseguibile
    ├── matrix_daemon.py      il servizio: legge i file e Moonraker, disegna
    ├── scene.py              cosa mostrare (priorità, ciclo di riposo, scorrimento), senza luma
    ├── display.py            disegno con i font di luma e backend SPI/UART
    ├── led_matrix_display.py prova a mano dell'hardware, a servizio fermo
    ├── preview.py            matrice virtuale e Moonraker finto, solo sviluppo (--preview)
    └── esp32/                firmware dell'ESP32-C3 per il cavo lungo (docs 08)
```

`matrix/` sta **alla radice** e non sotto `src/`: `src/` è l'applicazione FastAPI, con la sua
struttura router/services/models ([02](02-architettura.md#organizzazione-del-codice)), e la
matrice non ne fa parte. Sono due processi distinti che condividono il repository, il venv e i
file sopra; l'API (`src/routers/matrix.py`) scrive soltanto quei file.

`matrix/` non è un pacchetto: i moduli si importano per nome (`import scene`) e i test la
aggiungono al path (`pythonpath` in `pyproject.toml`). `scene.py` non importa luma, così la
logica si prova ovunque; `display.py` sì, e per i test su macOS `requirements-dev.txt` installa
`luma.core` senza marker.

### Provarla in locale

Senza stampante, sul Mac, tre terminali:

```bash
./rundev.sh                                          # G2-Service in mock, porta 8000
venv/bin/python matrix/matrix_daemon.py --preview 8765
cd ../GingerView && ./rundev.sh --sim --service localhost:8000
```

- **http://localhost:8765** è la matrice virtuale: mostra i LED come sulla G2, manda i
  messaggi con `run_display.sh` come Kalico, e fa da **Moonraker finto** (stato di Kalico,
  stato della stampa, avanzamento), letto dal servizio ogni 5 s come sulla macchina.
- **http://localhost:5173/settings/matrix** è GingerView, con la stampante simulata e la
  matrice vera: l'interruttore e la luminosità passano da G2-Service ai file in `.devdata`.

Con `--preview` il servizio usa `.devdata/run/g2-matrix` e `.devdata/etc/g2/matrix.json`, gli
stessi che G2-Service usa in mock: per questo la matrice non ha un'implementazione mock, scrive
solo due file e funziona uguale ovunque. `matrix/preview.py` è solo per lo sviluppo e richiede
`requirements-dev.txt` (luma.core).

### Prove a mano

```bash
sudo systemctl stop g2-matrix
venv/bin/python matrix/led_matrix_display.py "Prova"            # SPI
venv/bin/python matrix/led_matrix_display.py --uart /dev/serial0 --progress 47
sudo systemctl start g2-matrix
```

Log del servizio: `journalctl -u g2-matrix -f` (scrive ogni messaggio ricevuto).

## Come lo chiama Kalico

Nelle configurazioni della stampante (`G2-Configs/90_matrix.cfg`, che vive in **G2-Printers** —
vedi [04](04-proposta-api-configurazioni.md)):

```ini
[gcode_shell_command LED_MSG]
command: /bin/bash /home/pi/G2-Service/matrix/run_display.sh
timeout: 10
verbose: True

[gcode_macro LED_MESSAGE]
gcode:
  {% if params.MSG is defined %}
    RUN_SHELL_COMMAND CMD=LED_MSG PARAMS="{params.MSG}"
  {% else %}
    RESPOND TYPE=error MSG="Parametro MSG mancante"
  {% endif %}
```

Dal gcode: `LED_MESSAGE MSG="STAMPA IN CORSO"`.

**Lo script si lancia tramite `/bin/bash`, non direttamente.** `RUN_SHELL_COMMAND` solleva un
errore gcode solo quando non riesce ad avviare l'eseguibile, e un errore dentro una macro ferma
tutta la macro: con `command:` puntato direttamente allo script, uno script assente blocca
`START_PRINT` alla prima riga `LED_MESSAGE`, e nessuna stampa può partire. È successo con
l'immagine nuova, che non aveva più `~/G2-MatrixController` mentre `90_matrix.cfg` puntava ancora
lì. `/bin/bash` invece esiste sempre: se lo script manca, bash esce con un codice d'errore, che
Kalico si limita a riportare. La matrice resta spenta e la stampa parte comunque.

`[gcode_shell_command]` non richiede niente da installare: su **Kalico è nel core del firmware**,
a differenza di Klipper dove è l'estensione *G-Code Shell Command* da copiare a mano in
`klippy/extras/`. Nessuna dipendenza aggiuntiva sull'immagine, e niente che un aggiornamento di
Kalico possa portarsi via.

**Il percorso è assoluto e cablato nella configurazione**, quindi è un contratto fra due
repository: `/home/pi/G2-Service/matrix/run_display.sh`. È lo stesso `~/G2-Service` che
l'`update_manager` si aspetta, quindi non introduce un vincolo nuovo — ma spostare o rinominare
`matrix/` significa aggiornare anche `90_matrix.cfg` su G2-Printers.

### Perché un wrapper `.sh`

`gcode_shell_command` vuole un **singolo eseguibile** a cui accoda i `PARAMS`: non ci si può
infilare la riga `venv/bin/python …`. Il wrapper ricompone il messaggio (Kalico lo passa spezzato
sugli spazi, quindi `"$*"`), lo scrive in `/run/g2-matrix/message` ed esce. Esce con 0 anche se
il servizio non è attivo: un errore diventerebbe un errore gcode dentro `START_PRINT`, e una
matrice che non si aggiorna è meglio di una stampa che non parte.

### Perché un servizio sempre attivo

Il primo modello lanciava **un processo Python per messaggio**, che restava vivo (luma spegne il
display quando il processo termina) e veniva chiuso dal messaggio successivo con PID file e
`pkill`. Andava bene per un testo fisso, ma:

- **l'avanzamento** richiede qualcuno che interroghi Moonraker per tutta la stampa, non solo
  quando arriva un messaggio;
- **lo spegnimento** da GingerView passa da G2-Service, che gira come root: avrebbe dovuto
  uccidere e rilanciare processi di `pi`, con le stesse gare fra messaggi ravvicinati che il PID
  file già faticava a evitare;
- ogni messaggio costava circa un secondo di import prima di arrivare alla matrice.

Con un solo processo che possiede la matrice spariscono PID file, `pkill` e gare. Il prezzo è
un'unit systemd in più, installata da `install.sh` e legata a `g2-service` (sopra).

## Dipendenze e venv

**Un solo venv**, quello di G2-Service, con le dipendenze della matrice dentro
`requirements.txt` e **marker di ambiente** PEP 508:

```
luma.led_matrix>=1.7.0 ; sys_platform == "linux" and (platform_machine == "aarch64" or "arm" in platform_machine)
luma.core>=2.4.0 ; sys_platform == "linux" and (platform_machine == "aarch64" or "arm" in platform_machine)
spidev>=3.5 ; sys_platform == "linux" and (platform_machine == "aarch64" or "arm" in platform_machine)
RPi.GPIO>=0.7.0 ; sys_platform == "linux" and (platform_machine == "aarch64" or "arm" in platform_machine)
```

Il marker copre sia `aarch64` sia `armv7l` perché non è detto quale delle due immagini gira:
`"arm" in platform_machine` da solo **non** basterebbe, `aarch64` non contiene `arm`.

È l'unico modo per avere **entrambe** le cose che servono:

- **Moonraker aggiorna anche la matrice.** L'`update_manager` reinstalla `requirements` a ogni
  aggiornamento, ma installa *un solo* file di requirements in *un solo* venv, quelli dichiarati
  nel blocco. Dipendenze messe altrove (un `matrix/requirements.txt`, un `matrix/venv`) dovrebbe
  aggiornarle `install.sh`, che Moonraker non esegue mai (ne legge solo le righe `PKGLIST`):
  andrebbe rilanciato a mano su ogni macchina, un giro più fragile per nessun vantaggio.
- **Il repository resta installabile fuori dal Raspberry.** I marker escludono quei quattro
  pacchetti su macOS e su Linux x86, dove non compilano nemmeno: `pip install -r requirements.txt`
  continua a funzionare per lo sviluppo del servizio web, che con la matrice non c'entra.

Il prezzo è che il `requirements.txt` di un servizio HTTP contiene `RPi.GPIO`. È accettabile:
sono due eseguibili della stessa unità di deploy, e la riga con il marker si spiega da sé.

## Cosa aggiunge `install.sh`

Ai cinque passi già elencati in [05](05-deploy-e-sviluppo.md#scriptsinstallsh) se ne aggiungono
quattro, con la stessa regola di sempre — **idempotenti** e senza far fallire l'installazione su una
macchina che la matrice non ce l'ha:

6. **Abilitare SPI**, con `raspi-config nonint do_spi 0` se `raspi-config` c'è (è già così
   nell'install script attuale della matrice). Il comando è idempotente e vuole un riavvio per
   avere effetto, che nel percorso normale — immagine G2-OS costruita e poi avviata — arriva da
   solo. Se `raspi-config` manca, si **avvisa** e si va avanti: la matrice c'è su tutte le G2, ma
   `install.sh` deve poter girare anche su un checkout fatto a mano o su una macchina che non è
   una stampante, e la matrice non è una ragione per fermare l'installazione del servizio di rete.
7. **Garantire il bit di esecuzione** su `matrix/run_display.sh` (`chmod +x`). Git lo conserva,
   ma un checkout fatto male o un `umask` strano no, e il sintomo sarebbe un
   `gcode_shell_command` che fallisce senza dire perché.
8. **Chiudere i processi `led_matrix_display.py`** rimasti dal modello precedente, che
   tengono occupati SPI o seriale.
9. **Installare e abilitare `g2-matrix.service`** accanto a `g2-service` (percorso del
   repository e utente sostituiti nel template) e riavviarlo alla fine. Un errore qui è solo
   un avviso: senza matrice il servizio di rete deve restare su.

Non serve niente per i **permessi**: il servizio gira come l'utente di Kalico (`pi`), che su
Raspberry Pi OS è già nei gruppi `spi`, `gpio` e `dialout` — verificato sulla macchina vera. Se
non fosse così, il rimedio è nel modulo di G2-OS, non qui.

L'abilitazione di SPI potrebbe stare, in alternativa, nel modulo `69-G2-Service` di G2-OS
insieme alle `DEPS`. Sta in `install.sh` perché così vale anche per le macchine già in campo, che
il modulo non lo rieseguono mai più. Su quelle però `install.sh` va lanciato a mano: Moonraker
non lo esegue.

## Migrazione dalla macchina attuale

Sulla macchina di sviluppo esiste `~/G2-MatrixController` con un venv proprio, installato a mano.
Dopo il passaggio va **rimosso**, e `90_matrix.cfg` va aggiornato al nuovo percorso: se
restassero tutti e due, il vecchio continuerebbe a funzionare e nasconderebbe un aggiornamento
del nuovo che non ha mai avuto effetto.

Le macchine che hanno già il modello "un processo per messaggio" passano al servizio con un
aggiornamento **seguito da un lancio a mano** di `sudo bash Scripts/install.sh`: è lo script che
chiude il vecchio processo, installa e avvia `g2-matrix`, e Moonraker non lo esegue. Con il solo
aggiornamento da Moonraker la unit `g2-matrix` non viene installata.
`run_display.sh` cambia comportamento ma non percorso, quindi `90_matrix.cfg` resta com'è.

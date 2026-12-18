# 10 — Zone escluse negli angoli superiori

> Plugin provato sulla macchina di sviluppo il 2026-12-18 con i cubi di prova (vedi
> [Prove sulla macchina di sviluppo](#prove-sulla-macchina-di-sviluppo)). Le modifiche alla
> configurazione (homing, `END_PRINT`, sezione `[corner_exclusion]`) sono state applicate ai
> file della macchina. Mancano le misure reali delle zone.
> Codice: [`kalico/corner_exclusion.py`](../kalico/corner_exclusion.py), test:
> [`tests/test_corner_exclusion.py`](../tests/test_corner_exclusion.py).

## Il problema

Il volume di stampa della G2 è un parallelepipedo (X 0–1100, Y 0–1000, Z fino a 1050). Nei
**4 angoli superiori** l'estrusore può urtare il frame della macchina. Geometricamente queste
zone sono delle piramidi.

Negli angoli in basso il problema non c'è.

Regola: l'estrusore **non deve iniziare né finire un movimento** dentro una di queste zone.

## Decisioni

### Si controlla solo il punto di arrivo

Non controlliamo i movimenti che attraversano una zona. Le zone sono molto in alto e la
probabilità di passarci in mezzo è praticamente nulla.

Basta controllare il **punto di arrivo**. Ogni movimento parte dal punto in cui è finito il
precedente, quindi controllando gli arrivi sono coperti anche gli inizi.

### Cubi al posto delle piramidi

Ogni zona viene approssimata con un parallelepipedo allineato agli assi che contiene la
piramide. Il controllo diventa un semplice confronto di X, Y e Z con dei limiti.

Il cubo è più prudente della piramide: blocca anche qualche punto che non toccherebbe il
frame. Visto che le zone sono così in alto, è un compromesso accettabile.

### Plugin Python in Kalico, non override di G1

L'idea iniziale era fare l'override di `G1` con una macro. L'abbiamo scartata:

- **Prestazioni.** Una stampa contiene centinaia di migliaia di G1. Passare ognuno da una
  macro Jinja carica l'host e rischia pause o artefatti.
- **Copertura parziale.** Il controllo varrebbe solo per G1. Resterebbero fuori G0, gli archi
  G2/G3, i movimenti manuali e quelli generati da altre macro.

Scelta: un plugin Python che si aggancia al controllo dei limiti della cinematica
(`check_move`). `toolhead.move()` lo chiama per ogni movimento, da qualunque comando arrivi,
homing compreso. Il costo per movimento è di pochi confronti.

### Configurazione: `[corner_exclusion]`

Le 4 zone sono **uguali** e partono sempre dai vertici superiori del volume di stampa. I valori
stanno in una sezione della configurazione di Kalico, non nel codice. Bastano le 3 dimensioni
del cubo:

```ini
[corner_exclusion]
size_x: 300
size_y: 300
size_z: 500
```

Il plugin ricava i 4 cubi dai limiti degli assi (`position_min`/`position_max`): ogni cubo ha
un vertice coincidente con un vertice superiore del volume. La quota da cui partono le zone è
`position_max` di Z meno `size_z`.

I **bordi sono fuori** dalle zone: un punto esattamente sul bordo è permesso, così le macro
possono parcheggiare lì.

All'avvio il plugin rifiuta zone troppo grandi: in X e in Y ogni cubo deve essere meno della
metà della corsa (due cubi che si toccano chiuderebbero tutto il lato), in Z meno della corsa.

### Movimento rifiutato: errore e stampa ferma

Se un movimento finisce in una zona, Kalico dà errore come quando si superano i limiti degli
assi, e durante una stampa la **stampa si ferma**. Saltare il movimento in silenzio
rovinerebbe il pezzo senza avvisare nessuno.

Il messaggio è in inglese come quelli di Kalico e indica angolo e coordinate:

```
Move into corner exclusion zone (X min, Y max): 10.000 990.000 900.000 [0.000]
```

Se il movimento è anche fuori dai limiti degli assi, vince l'errore di Kalico
(`Move out of range`).

### Assi non azzerati: nessun controllo

Il controllo è attivo solo quando **X, Y e Z sono tutti azzerati**. Con un asse non azzerato
le coordinate non dicono dove si trova davvero l'estrusore.

Il Z hop dell'homing (`_HOMING_Z_HOP_MOVE`) imposta per un momento Z=0 con
`SET_KINEMATIC_POSITION ... SET_HOMED=Z`: anche se in quel momento i tre assi risultano
azzerati, Z è finto e basso, quindi non viene mai bloccato.

### Movimenti di homing

Verificato nel codice di Kalico: l'homing muove con `drip_move`, che passa da
`toolhead.move()` e quindi dal controllo. L'arrivo dell'homing di un asse viene controllato
come ogni altro movimento, se gli altri due assi sono già azzerati.

Esempio: `G28 X` con Z alto e Y=1000 porta a X0 Y1000, dentro una zona, e viene rifiutato
prima di muovere. Kalico, quando un homing fallisce, spegne i motori. È una protezione in più,
ma per questo `END_PRINT` non deve più parcheggiare con `G28 X` quando è in alto (vedi sotto).

### Fuori scope

Modificare lo slicer per bloccare gli slicing che entrano nelle zone escluse.

## Installazione e aggiornamenti

G2-OS crea l'immagine e deve restare senza codice applicativo: il plugin vive in
**G2-Service**, nella cartella `kalico/`.

Kalico carica i plugin da `klippy/plugins/` come quelli di `klippy/extras/`, e il suo
`.gitignore` esclude quella cartella. `Scripts/install.sh` (passo `link_kalico_plugins`) ci
collega con un symlink ogni `kalico/*.py`. Così gli aggiornamenti di Kalico non lo toccano e
Moonraker non segna il repository come "dirty".

Quando nasce il symlink:

- **Immagini nuove:** alla creazione dell'immagine, perché il modulo `69-G2-Service` di G2-OS
  lancia `install.sh`. Kalico è già installato, perché il suo modulo (`50-kalico`) gira prima.
- **Macchine già installate:** serve **un lancio a mano**, `sudo bash Scripts/install.sh`.
  Moonraker non esegue `install.sh` durante gli aggiornamenti: legge `install_script` solo
  per estrarre i pacchetti di sistema dalle righe `PKGLIST` (verificato nel sorgente di
  Moonraker, `update_manager/app_deploy.py`). Serve `sudo` perché le immagini G2-OS tolgono
  il sudo senza password.

Una volta creato il symlink, gli aggiornamenti del plugin arrivano con quelli di G2-Service,
perché il symlink punta al file nel repository. Un plugin **nuovo** in `kalico/` richiede
invece un altro lancio di `install.sh`.

`install.sh` **non riavvia Kalico**: lanciato durante una stampa la interromperebbe. Allo
stesso modo, un aggiornamento di G2-Service da Moonraker non riavvia Kalico. La versione
nuova del plugin entra in funzione al riavvio successivo.

Il plugin si appoggia a un'interfaccia interna di Kalico (`check_move` e lo stato della
cinematica). Se cambiasse andrebbe adattato; il plugin è di poche decine di righe e un
errore si vedrebbe subito all'avvio di Kalico.

## Stato per le macro

`printer.corner_exclusion` nelle macro:

| Campo | Significato |
|---|---|
| `size_x`, `size_y`, `size_z` | dimensioni del cubo, come in configurazione |
| `z_start` | quota da cui partono le zone: a questa quota o sotto non c'è niente da evitare |
| `clear_x_min`, `clear_x_max` | fascia di X fuori da tutte le zone, bordi compresi |
| `clear_y_min`, `clear_y_max` | lo stesso per Y |

Con i cubi di prova 300 × 300 × 500: `z_start` 550, X libera 300–800, Y libera 300–700.

## Modifiche alla configurazione della stampante

In `config/G2-Configs/`: `[homing_override]` in `40_probe.cfg`, `END_PRINT` in
`80_system.cfg`, `[corner_exclusion]` in fondo a `10_kinematics.cfg`.

### Homing

Si azzera **prima Z**, così l'homing di X e Y non entra mai in una zona esclusa.

- L'`[homing_override]` attuale fa: Z hop, `G28 X`, `G28 Y`, spostamento a X500 Y500, `G28 Z`.
- L'endstop X è a X=0 e quello Y a Y=1000: l'homing X/Y porta l'estrusore nell'angolo X0
  Y1000, uno degli angoli critici.
- L'endstop Z è in basso (`position_endstop` 34.7) e **fisso sul frame**: funziona in
  qualunque posizione X/Y. Il probe serve solo per il bed leveling. Lo spostamento a X500 Y500
  è un residuo della stampante precedente e si toglie.

Sequenza per l'homing completo:

1. Z hop come oggi (`_HOMING_Z_HOP`). Serve perché sotto la fascia di scatto l'endstop risulta
   libero.
2. `G28 Z` nella posizione attuale, senza spostarsi in X/Y.
3. `G28 X` e `G28 Y`, che a quel punto avvengono in basso, lontano dalle zone.

Rischio accettato: con Z non azzerato il Z hop sale di circa 45 mm senza conoscere l'altezza.
Se all'accensione l'estrusore è appena sotto una zona, ci può entrare. Succede solo se è stato
spostato a mano o se la corrente è saltata durante un movimento.

### Parcheggio a fine stampa

`END_PRINT` parcheggia con `G28 X`. Con una stampa alta e Y vicino a 1000 andrebbe verso X0
restando in alto, dentro l'angolo X0 Y1000: ora il plugin lo rifiuta e spegne i motori.

- **Sollevamento:** se l'ugello è in un angolo (X e Y fuori dalle fasce libere) e sotto
  `z_start`, i 10 mm di sollevamento si fermano a `z_start`, sul bordo della zona.
- **Z fino a `z_start`:** parcheggio come oggi, con `G28 X`.
- **Z sopra `z_start`:** `G1 X{printer.corner_exclusion.clear_x_min}`, sul bordo del cubo,
  invece che a X0. A quell'altezza l'ugello è per forza in una fascia libera in X o in Y,
  quindi lo spostamento solo in X non attraversa nessuna zona.

Senza la sezione `[corner_exclusion]` la macro si comporta come prima
(`'corner_exclusion' in printer` è falso).

## Prove sulla macchina di sviluppo

Cubi "giganti", alti mezza stampante, così da essere sicuramente più grandi delle zone vere:
`size_x: 300`, `size_y: 300`, `size_z: 500` (zone da Z 550, X libera 300–800, Y libera
300–700). I valori reali si mettono alla fine.

Prove del 2026-12-18 sulla 192.168.1.112, tutte riuscite:

| # | Comando | Risultato |
|---|---|---|
| 1 | `G28` | Z per primo, poi X e Y: fine in X0 Y1000 Z48, in basso |
| 2 | `G1 X500 Y500`, `G1 Z600` | consentito, in alto al centro |
| 3 | `G1 X100 Y900` a Z600 | rifiutato, nessun movimento: `Move into corner exclusion zone (X min, Y max): 100.000 900.000 600.000 [0.000]` |
| 4 | `G1 X300 Y900` a Z600 | consentito, sul bordo |
| 5 | `G28 X` da X300 Y900 Z600 | rifiutato (`Error during homing move: ...`), motori spenti |
| 6 | `END_PRINT` da X500 Y900 Z600 | alza a 610 e parcheggia con `G1 X300` |
| 7 | `END_PRINT` da X100 Y900 Z545 | alza solo fino a 550, poi `G28 X` fino a X0 sul bordo |

Nella prova 5 Kalico riporta X0 come posizione: dopo un homing fallito imposta come
posizione l'arrivo previsto, anche se il movimento è stato rifiutato prima di generare
passi. La testa resta dov'era e gli assi risultano non azzerati.

Sulla macchina di sviluppo Kalico è in `~/kalico` e `sudo` chiede la password: `install.sh`
va lanciato come root (`sudo bash Scripts/install.sh`).

## Punti aperti

- **Misure del cubo:** le dimensioni X, Y e Z **vanno ancora prese** sulla macchina.

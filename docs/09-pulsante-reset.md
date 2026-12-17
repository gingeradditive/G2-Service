# 09 — Pulsante (info e reset di rete)

> **Stato.** Pressione breve e segnaposto del reset sono implementati (`matrix/button.py`) e
> provati su una G2 con la matrice vera (2026-12-17). Il reset di rete vero non esiste ancora
> (`BTN-4`).

## A cosa serve

La G2 non ha uno schermo: si usa solo da GingerView, quindi dalla rete. Il pulsante, insieme alla
matrice LED, dà a chi sta davanti alla macchina due cose che da GingerView non può avere quando la
rete non va:

- **pressione breve**: leggere sulla matrice IP, nome della rete e seriale;
- **pressione lunga**: reset della rete, per collegare la stampante a un altro WiFi.

## Comportamento

| Gesto | Cosa succede |
|---|---|
| Pressione breve | la matrice mostra la prossima informazione |
| Pressione lunga | reset della rete (**per ora solo un segnaposto**) |
| Nessun tocco per un po' | la matrice torna a quello che mostrerebbe da sola |

Tempi: breve sotto 1 s, lunga da 5 s. Fra 1 e 5 s non succede niente: è chi ha iniziato una pressione lunga e ci ha ripensato.

### Pressione breve: le informazioni

Ogni pressione passa alla voce successiva, poi si ricomincia. Prima compare per 2 s il **titolo**,
che dice cosa si sta per leggere, poi per 10 s il **valore**, e infine la matrice torna normale:

| Pressione | Titolo | Valore |
|---|---|---|
| 1ª | `IP address` | l'IP |
| 2ª | `Network` | il nome del WiFi, oppure `Ethernet` se è collegato il cavo |
| 3ª | `Serial` | il seriale, da `/etc/g2/serial` |

- Chi preme mentre c'è il titolo passa subito al titolo successivo: si arriva alla voce che serve
  senza aspettare.

- La prima pressione mostra sempre l'IP, quella che serve più spesso.
- Le voci ci sono tutte, anche se spente nel ciclo di riposo di GingerView: chi preme le sta
  chiedendo.
- Senza rete si mostra `No network` al posto di IP e nome: saltare la voce, come fa il ciclo di
  riposo, farebbe sembrare il pulsante rotto.
- Un nome più largo della matrice scorre. Il tempo per tornare indietro parte dopo una lettura
  completa.
- Finito il tempo si torna alle regole di sempre ([06](06-matrice-led.md#cosa-mostra)): "G2 Ready"
  o il ciclo impostato in GingerView, oppure l'avanzamento se c'è una stampa.
- Funziona anche durante una stampa, in pausa e in errore: è solo lettura.
- Se la matrice è spenta da GingerView **resta spenta**, e le pressioni non contano.
- Finché manca `/etc/g2/serial` si vede il segnaposto `G2-0001-26`, come nel ciclo di riposo.
- IP e nome della rete si aggiornano ogni 30 s: subito dopo un cambio di rete possono essere
  vecchi.

### Pressione lunga: reset della rete

Comportamento finale:

1. si cancellano le reti WiFi salvate;
2. la stampante apre il proprio **Access Point**;
3. l'utente ci si collega e sceglie il WiFi da GingerView;
4. collegata la rete, l'Access Point si chiude.

I passi 2–4 sono l'onboarding già previsto in
[03](03-proposta-api-rete-timezone.md#6-onboarding-di-rete-futuro--non-ora) (`AP-1`…`AP-3`), che
non esiste ancora. Senza, una macchina resettata si raggiungerebbe solo con il cavo Ethernet.

**Per ora c'è solo il segnaposto**: raggiunti i 5 s la matrice mostra `WiFi setup` per qualche
secondo e poi torna normale. Durante una stampa, anche in pausa, la pressione lunga viene
ignorata. **Non cancella reti e non apre niente.** Il reset vero arriva insieme
all'Access Point, mai prima.

### Protezioni

- Un impulso isolato non deve far partire il reset: serve una pressione continua.
- Se il pulsante risulta **già premuto all'avvio** si ignora finché non viene rilasciato: un corto
  nel cavo non deve resettare la rete a ogni accensione.

## Il codice

Sta nel servizio **`g2-matrix`**: possiede la matrice, conosce già IP e seriale, e gira come `pi`,
che è nel gruppo `gpio`. Un secondo processo dovrebbe contendersi il display.

- `ButtonPanel` (`matrix/button.py`) trasforma i gesti in scene, senza hardware. La sua scena passa
  davanti a quella scelta da `scene.py`.
- `GpioButton` legge il pin con `gpiod` in un thread, con un filtro da 30 ms, e sveglia il ciclo di
  disegno. Se il pin non è disponibile scrive un avviso e la matrice funziona come prima.

In locale si prova con la matrice virtuale ([06](06-matrice-led.md#provarla-in-locale)), che ha un
pulsante da premere o tenere premuto.

Il reset vero richiede root: lo farà G2-Service, chiamato da `g2-matrix`.

## Cablaggio

Pulsante **normalmente aperto** fra due pin vicini, sulla stessa fila del connettore
(rif. [pinout.xyz](https://pinout.xyz/pinout/pin7_gpio4/)):

| Pulsante | Raspberry Pi |
|---|---|
| Contatto 1 | GPIO4 (pin 7) |
| Contatto 2 | GND (pin 9) |

| Pulsante | Livello su GPIO4 |
|---|---|
| Rilasciato | alto (3,3 V, dalla pull-up interna) |
| Premuto | basso (GND) |

- **Non serve una resistenza esterna per la prova**: GPIO4 ha la pull-up interna attiva già
  all'accensione.
- **Mai collegare il pulsante ai 5 V**: i GPIO non li tollerano.
- **GPIO4 è libero.** La matrice usa SPI (GPIO7–11) oppure la seriale (GPIO14), e G2-OS abilita
  anche I2C (GPIO2–3). Verificato su una G2 il 2026-12-17: ingresso, pull-up attiva, nessun
  processo che lo occupa.
- **Non abilitare 1-Wire** (`dtoverlay=w1-gpio`): di default usa proprio GPIO4.

### Disturbi

Con la matrice abbiamo visto che i cavi lunghi vicino all'elettronica di potenza raccolgono
impulsi ([08](08-matrice-led-cavo-lungo.md#cause)). La pull-up interna è debole (circa 50 kΩ),
quindi un falso "premuto" è possibile. Due difese:

- **software**: un reset parte solo dopo una pressione continua di alcuni secondi, mai da un
  singolo impulso;
- **hardware**, se la prova a macchina accesa mostra eventi falsi: pull-up esterna da 4,7 kΩ verso
  3,3 V (pin 1) e condensatore da 100 nF fra GPIO4 e GND, vicino al Raspberry.

## Provare il pulsante

`Scripts/test_button.py` legge il pulsante e stampa pressioni, rilasci e durata. **Legge
soltanto**: non cancella niente e non tocca la rete. Usa il Python di sistema con
`python3-libgpiod`, non il venv.

Il pin si può leggere da un programma solo alla volta: prima va fermato `g2-matrix`.

```bash
sudo systemctl stop g2-matrix
python3 ~/G2-Service/Scripts/test_button.py               # Ctrl+C per uscire
python3 ~/G2-Service/Scripts/test_button.py --debounce 0  # mostra anche rimbalzi e disturbi
sudo systemctl start g2-matrix
```

Cosa provare:

1. pressione breve e pressione lunga: un evento "premuto" e uno "rilasciato" ciascuna;
2. con `--debounce 0`, macchina accesa e motori in movimento, **senza toccare il pulsante**: non
   deve comparire nessun evento.

| Sintomo | Causa probabile |
|---|---|
| Nessun evento | filo staccato o pin sbagliato |
| Sempre premuto | pulsante normalmente chiuso, oppure corto verso GND |
| Eventi senza toccarlo | disturbi sul cavo, vedi sopra |
| `GPIO4 non disponibile` | `g2-matrix` è attivo, oppure un overlay occupa il pin |

### Prova del 2026-12-17

Ascolto di 30 s senza filtro: 9 pressioni riconosciute, 7 brevi (circa 0,2 s) e 2 lunghe (2,5 e
5,5 s), lette senza interruzioni. In due rilasci il contatto ha rimbalzato per circa 1 ms: il filtro
da 30 ms è più che sufficiente.

Quasi 5 s prima della prima pressione è comparso un "rilasciato" isolato: un tocco leggerissimo o
un disturbo. Resta da fare la prova a macchina in movimento (`BTN-1`).

## Factory reset

L'idea iniziale comprendeva anche il reset dei dati della stampante. Non fa parte del
comportamento attuale e non ha un gesto assegnato (Q39). Se si farà, vanno **conservati** i dati
che descrivono l'esemplare e non l'utente: il seriale (`/etc/g2/serial`), l'hardware della matrice
(`/etc/g2/matrix.env`) e la taratura (`SAVE_CONFIG` in `printer.cfg`).

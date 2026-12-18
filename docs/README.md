# Documentazione G2-Service

- [01 — Panoramica](01-panoramica.md) — cos'è G2-Service, perché esiste, di cosa si occupa (e di cosa no)
- [02 — Architettura](02-architettura.md) — collocazione nello stack G2, convenzioni comuni a tutte le API (prefisso, errori, job asincroni), privilegi, organizzazione del codice
- [03 — API: Rete e Timezone](03-proposta-api-rete-timezone.md) — endpoint WiFi/Ethernet, timezone, health
- [04 — API: Configurazioni stampante](04-proposta-api-configurazioni.md) — sincronizzazione da G2-Printers, seriale di fabbrica (deciso, futuro)
- [05 — Deploy e sviluppo](05-deploy-e-sviluppo.md) — porta, nginx, update_manager di Moonraker, `install.sh`, `rundev.sh`, mock, test
- [06 — Matrice LED](06-matrice-led.md) — lo script che scrive i messaggi sulla matrice MAX7219, chiamato da Kalico
- [07 — API: Chiavetta USB](07-proposta-api-usb.md) — presenza della chiavetta, navigazione, import dei G-code nella memoria interna
- [08 — Matrice LED su cavo lungo](08-matrice-led-cavo-lungo.md) — prove del 2026-11-09, cause della matrice tutta rossa, soluzione con ESP32-C3 via seriale, indicazioni per la produzione
- [09 — Pulsante](09-pulsante-reset.md) — pulsante su GPIO4: pressione breve per IP, rete e seriale sulla matrice, pressione lunga per il reset di rete (per ora un segnaposto)
- [10 — Zone escluse](10-zone-escluse.md) — plugin Kalico che rifiuta i movimenti che finiscono negli angoli superiori del volume di stampa, installazione, homing e parcheggio
- [TODO.md](TODO.md) — gli step di sviluppo in ordine, divisi tra implementazione corrente e implementazioni future
- [Q&A.md](Q&A.md) — solo le domande ancora aperte. Quando una riceve risposta, esce da qui ed entra nella documentazione

Lo stato di implementazione è uno solo: c'è **la struttura trasversale** (prefisso `/service`,
`camelCase`, modello degli errori, job asincroni, selezione reale/mock) e **tutti gli endpoint
di [03](03-proposta-api-rete-timezone.md)** — health, rete, fuso orario — **più il deploy**
(unit systemd, nginx, `install.sh`). Quello che manca è la verifica su una macchina vera: le
configurazioni stampante ([04](04-proposta-api-configurazioni.md)) e la matrice LED
([06](06-matrice-led.md)) sono decisioni prese, non codice esistente.

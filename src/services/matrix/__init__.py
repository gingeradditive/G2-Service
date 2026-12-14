"""Servizio della matrice LED (docs 06 — API).

G2-Service non disegna niente sulla matrice: lo fa il processo `g2-matrix`. Qui si scrivono
solo i due file che quel processo rilegge di continuo:

- `<run>/off` — interruttore. `/run` è in RAM, quindi lo spegnimento si perde da solo al
  riavvio e la matrice torna accesa, come richiesto per le riprese;
- `/etc/g2/matrix.json` — impostazioni che devono sopravvivere a riavvii e aggiornamenti
  (luminosità). Non stanno nella config Kalico, che G2-Configs sovrascrive.
"""

from typing import Protocol

from src.models.matrix import MatrixFrame, MatrixRequest, MatrixStatus


class MatrixService(Protocol):
    async def status(self) -> MatrixStatus: ...

    async def update(self, request: MatrixRequest) -> MatrixStatus: ...

    async def frame(self) -> MatrixFrame: ...

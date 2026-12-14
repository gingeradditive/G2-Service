"""`GET`/`POST /service/matrix` (docs 06 — API)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from src.dependencies import get_matrix_service
from src.errors import InternalError, error_responses
from src.models.matrix import MatrixFrame, MatrixRequest, MatrixStatus
from src.services.matrix import MatrixService

router = APIRouter(tags=["matrix"])

MatrixDep = Annotated[MatrixService, Depends(get_matrix_service)]


@router.get("/matrix", summary="Stato della matrice LED")
async def get_matrix(matrix: MatrixDep) -> MatrixStatus:
    return await matrix.status()


@router.post(
    "/matrix",
    summary="Accende/spegne la matrice LED e ne cambia le impostazioni",
    description=(
        "Aggiornamento parziale: si mandano solo i campi da cambiare.\n\n"
        "- `enabled: false` spegne la matrice **fino al prossimo riavvio**, qualunque "
        "messaggio arrivi da Kalico; al riavvio torna accesa da sola.\n"
        "- `brightness` (0–15, i livelli del MAX7219).\n"
        "- `printDisplay`: cosa mostrare durante la stampa al posto di `Printing` — `text` "
        "(la scritta), `percent`, `bar`, `percentBar`, `elapsed` (tempo trascorso), "
        "`remaining` (tempo rimanente).\n"
        "- `idleItems`: le voci alternate a stampante pronta, nell'ordine del ciclo, ognuna "
        "con `enabled` e `seconds` (1–60). Vanno mandate tutte (`ready`, `ip`, `serial`, "
        "`custom`) e almeno una attiva.\n"
        "- `customText`: il testo della voce `custom` (1–40 caratteri, una riga).\n"
        "- `afterPrintDisplay`: dopo Finish/Cancel — `message`, `duration` (durata della "
        "stampa), `both` (alternati).\n"
        "- `returnToIdleMinutes`: dopo quanti minuti da Finish/Cancel tornare al ciclo di "
        "riposo (0 = mai, massimo 240).\n"
        "- `scrollSpeed`: `slow`, `normal`, `fast`.\n\n"
        "Tutto tranne `enabled` resta salvato anche dopo riavvii e aggiornamenti."
    ),
    responses=error_responses(InternalError),
)
async def set_matrix(matrix: MatrixDep, request: MatrixRequest) -> MatrixStatus:
    return await matrix.update(request)


@router.get(
    "/matrix/frame",
    summary="Quello che la matrice mostra adesso",
    description=(
        "Il frame pubblicato dal servizio della matrice, per l'anteprima dal vivo: una stringa "
        "per riga, `1` = LED acceso. `available: false` se il servizio non è attivo."
    ),
)
async def get_matrix_frame(matrix: MatrixDep) -> MatrixFrame:
    return await matrix.frame()

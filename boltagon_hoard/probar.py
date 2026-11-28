"""The local dictation test page and its reference phrases."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from .hoard_link.agentkit import AppError, Tool, ann

PACKAGE = Path(__file__).resolve().parent
router = APIRouter()


@router.api_route("/probar", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/probar/", methods=["GET", "HEAD"], include_in_schema=False)
def page() -> FileResponse:
    return FileResponse(PACKAGE / "static" / "probar.html", headers={"Cache-Control": "no-cache"})


@router.api_route("/hoard-theme.css", methods=["GET", "HEAD"], include_in_schema=False)
def theme() -> FileResponse:
    return FileResponse(
        PACKAGE / "hoard_link" / "ui" / "hoard-theme.css",
        media_type="text/css", headers={"Cache-Control": "no-cache"},
    )


@router.get("/api/probar/cases")
def phrase_bank() -> dict:
    try:
        from .rules.phrases import CASES
    except ModuleNotFoundError as exc:
        if exc.name not in {f"{__package__}.rules", f"{__package__}.rules.phrases"}:
            raise
        raise AppError("phrase_bank_unavailable", "The local phrase bank is unavailable.", status=503) from exc
    return {"cases": CASES}


PHRASE_BANK_TOOL = Tool(
    "dictation_phrase_bank", "Read test phrases and expected results / Leer frases de prueba y resultados esperados.",
    None, ann(read_only=True), lambda *_: phrase_bank(), capped=False,
)

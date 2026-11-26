"""HTTP service for local dictation."""

from importlib import import_module
from time import perf_counter

from fastapi import FastAPI, HTTPException

from . import SERVICE, VERSION, __version__, display_name
from .contract import DictationRequest, DictationResult, RulesResult, Timings, checked_fields
from .hoard_link.service import health_router


def understand(request: DictationRequest) -> DictationResult:
    start = perf_counter()
    if request.text is None:
        raise HTTPException(503, detail={
            "code": "transcription_unavailable", "message": "Transcription is unavailable. Type your dictation.",
        })
    try:
        rules = import_module(".rules", __package__)
    except ModuleNotFoundError as exc:
        if exc.name != f"{__package__}.rules":
            raise
        output = RulesResult(text=request.text.strip(), warnings=["rules_unavailable"])
    else:
        output = RulesResult.model_validate(rules.understand(
            request.text, language=request.language, vocabulary=request.vocabulary,
            schema=request.field_schema, context=request.context,
        ))
    fields = checked_fields(output.fields, request.field_schema)
    if fields.keys() != output.fields.keys():
        output.warnings.append("invalid_extracted_fields")
    elapsed = (perf_counter() - start) * 1000
    return DictationResult(
        text=output.text, operations=output.operations, fields=fields,
        missing=[name for name in request.field_schema.get("required", []) if name not in fields],
        confidence=output.confidence, warnings=output.warnings,
        timings_ms=Timings(transcription=None, rules=elapsed, total=elapsed),
    )


def create_app() -> FastAPI:
    app = FastAPI(title=display_name(), version=__version__)
    app.include_router(health_router(SERVICE, __version__, extra={"dictation_version": VERSION}))
    app.post("/api/dictation/understand", response_model=DictationResult)(understand)
    return app

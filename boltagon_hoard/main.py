"""HTTP and agent entry points for local voice services."""

from __future__ import annotations

import logging
from asyncio import wait_for, wrap_future
from contextlib import asynccontextmanager
from functools import partial
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from . import APP_ID, DEFAULT_PORT, SERVICE, VERSION, __version__, display_name, manifest_path
from . import probar
from .audio_compat import CAPABILITIES_PATH, audio_capabilities, audio_routes
from .compose import ComposeRequest, ComposeResult, NoteComposer
from .config import setting
from .contract import (
    Ambiguity, AudioArguments, DictationOptions, DictationRequest, DictationResult, FieldValue,
    RulesResult, SessionAgentFix, SessionAgentTurn, SessionAgentUndo, SessionFix, SessionOpen,
    SessionRef, SessionTurn, SessionUndo, SessionView, SpeechOptions, SpeechRequest, SpeechResult, TextArguments,
    TimedSpeechResult, Timings, UploadTurn, WireModel,
    checked_fields, checked_operations,
)
from .hoard_link import fam_offline, skills, where
from .hoard_link.agentkit import AppError, Tool, ann, call_tool, make_agent_router, tool_catalog
from .hoard_link.copilot import install_copilot
from .hoard_link.fam_proposals import install_fastapi as install_proposals
from .hoard_link.guard import FaustusOrigins, install_guard
from .hoard_link.service import health_router, install_spa
from .hoard_link.tokens import check_bearer, read_or_create_token
from . import family_materials
from .hub_audit import HubAudit, env_enabled
from .hub_client import NO_HUB, HubClient
from .character_voices import CharacterVoices
from .character_voices_api import character_voice_entry_points
from .listening import ListeningLibrary
from .destinations import Destinations, destination_entry_points
from .listening_api import listening_entry_points
from .listening_list import ListeningList
from .live_turns import LiveTurns, live_turn_routes
from .longform import FileJobs, LongTranscriber, pcm_blocks, wav_bytes
from .processor_stt import ProcessorSpeech
from .pronunciations import PronunciationDictionaries
from .resident_stt import ResidentSpeech, ResidentUnavailable
from .rewrite import HubRewriteModel, RewriteModel, rewrite_turn
from .rules.end_turn import EndTurnRequest, EndTurnResult, end_turn
from .sessions import SessionStore
from .speech_api import SpeechNormalizeArguments, speech_normalize
from .speakers import Speakers, speaker_entry_points
from .speech_files import speech_file_routes
from .speech_models import SpeechModels, SpeechModelsArgs
from .speech_stream import speech_stream_routes
from .transcription import SpeechTranscription, Transcriber, require_text
from .transcript_proposals import rehearse, transcript_proposals
from .transcripts import TranscriptLibrary
from .transcript_voices import TranscriptVoices, transcript_voice_entry_points
from .transcripts_api import PreferenceStore, transcript_entry_points
from .voice import VERSION as VOICE_VERSION, ResidentVoice
from .reading import ReadingStudio
from .reading_api import reading_entry_points
from .voice_api import PROFILE_TOOLS, voice_entry_points
from .voice_gateway import FILE_PROVIDER, TTS_PROVIDER, VoiceGateway
from .voice_profiles import PROFILE_VERSION, ProfileError, VoiceProfiles
from .voice_quality import transcribe_take

PACKAGE = Path(__file__).resolve().parent
STATIC = PACKAGE / "static"
# Keep startup responsive even if the host cannot finish loading a native model.
STT_STARTUP_WAIT_S = 20
log = logging.getLogger(__name__)


class _DockOrigins:
    def __init__(self, hub_address: str | None, folder: Path):
        self._hub_address = hub_address
        self._cache = folder / "dock-origins.json"
        self._lock = Lock()
        self._resolver: FaustusOrigins | None = None

    def current(self, parent: str = "") -> frozenset[str]:
        if self._hub_address is None:
            return frozenset()
        with self._lock:
            if self._resolver is None:
                self._resolver = FaustusOrigins(hub_url=self._hub_address, cache_path=self._cache)
        return self._resolver.current(parent)


def _rules(text: str, options: DictationOptions) -> RulesResult:
    try:
        rules = import_module(".rules", __package__)
    except ModuleNotFoundError as exc:
        if exc.name != f"{__package__}.rules":
            raise
        return RulesResult(text=text.strip())
    return RulesResult.model_validate(rules.understand(
        text, language=options.language, vocabulary=options.vocabulary,
        schema=options.field_schema if "field_schema" in options.model_fields_set else None,
        context=options.context,
    ))


def _understand(
    text: str, options: DictationOptions, start: float, transcription: SpeechResult | None, is_final: bool,
    *, rewrite_model: RewriteModel | None,
) -> DictationResult:
    rules_start = perf_counter()
    output = _rules(text, options)
    rules_end = perf_counter()
    rewrite_ms = 0.0
    # A schema selects deterministic extraction, except for an explicit command from the caller.
    rewrite_requested = "field_schema" not in options.model_fields_set or options.context.get("edit_mode") == "command"
    if rewrite_model is not None and is_final and rewrite_requested and not output.operations:
        rewritten = rewrite_turn(output.text, options, rewrite_model)
        if rewritten is not None:
            output = rewritten
        rewrite_ms = (perf_counter() - rules_end) * 1000
    validation_start = perf_counter()
    schema = options.field_schema
    fields = {}
    for name, value in checked_fields(output.fields, schema).items():
        quote = output.evidence.get(name, text)
        if quote and quote in text:
            fields[name] = FieldValue(
                value=value, quote=quote, confidence=output.field_confidence.get(name, output.confidence),
            )
    ambiguous = []
    for name, choices in output.ambiguities.items():
        if name in fields or name not in schema.get("properties", {}):
            continue
        candidates: list[Any] = []
        for candidate in choices:
            if candidate not in candidates and checked_fields({name: candidate}, schema):
                candidates.append(candidate)
        ambiguous.append(Ambiguity(field=name, candidates=candidates))
    edits = checked_operations(output.operations, options.context.get("draft"))
    end = perf_counter()
    result = DictationResult(
        raw_transcript=text, text_clean=output.text, edits=edits, fields=fields,
        missing=[name for name in schema.get("required", []) if name not in fields],
        ambiguous=ambiguous, is_final=is_final, warnings=output.warnings,
        changed=[*fields, *(item.field for item in ambiguous if item.field in output.retracted_fields)],
        timings_ms=Timings(
            transcription=transcription.ms if transcription is not None else None,
            rules=(rules_end - rules_start) * 1000, rewrite=rewrite_ms,
            validation=(end - validation_start) * 1000, total=(end - start) * 1000,
        ),
        transcription_trace=transcription.trace if transcription is not None else None,
    )
    result._retracted_fields = set(output.retracted_fields)
    return result


def _warm_dictation() -> None:
    """Exercise local free dictation and schema validation before accepting requests."""
    schema = {"type": "object", "properties": {
        "amount_cents": {"type": "integer"},
        "concept": {"type": "string"},
        "destination_contact_id": {"type": "string"},
        "source_account_id": {"type": "string"},
    }, "required": ["amount_cents", "concept", "destination_contact_id", "source_account_id"]}
    context = {
        "contacts": [{"id": "ana", "name": "Ana Prueba"}],
        "accounts": [{"id": "diaria", "name": "Cuenta diaria"}],
    }
    for text, options in (
        ("Nota de prueba", DictationOptions()),
        ("Transfiere veinte euros a Ana Prueba con el concepto prueba desde Cuenta diaria",
         DictationOptions(schema=schema, context=context)),
    ):
        _understand(text, options, perf_counter(), None, True, rewrite_model=None)


def create_app(
    port: int = DEFAULT_PORT, *, data_dir: Path | None = None, transcriber: Transcriber | None = None,
    sessions: SessionStore | None = None, resident_stt: ResidentSpeech | None = None,
    rewrite_model: RewriteModel | None = None,
    resident_voice: ResidentVoice | None = None, hub_client: HubClient = NO_HUB,
    processor_stt: ProcessorSpeech | None = None,
) -> FastAPI:
    folder = (data_dir or Path(setting("DATA_DIR") or PACKAGE.parent / "data")).expanduser().resolve()
    token_path = Path(setting("TOKEN_FILE") or folder / "mcp-token").expanduser().resolve()
    token = read_or_create_token(token_path)
    audit = HubAudit(APP_ID, hub_client, token)
    hub_address = hub_client.url if hub_client.available else None
    resident = resident_stt
    if resident is None and transcriber is None:
        resident = ResidentSpeech.from_env(folder, hub_client=hub_client)
    processor = processor_stt
    if processor is None and transcriber is None and resident_stt is None:
        processor = ProcessorSpeech.from_env(folder)
    cancel_common = None
    if transcriber is None and hub_client.available:
        transcriber = partial(hub_client.transcribe, token=token)
        cancel_common = partial(hub_client.cancel_transcription, token=token)
    profiles = VoiceProfiles(folder / "voice-profiles", APP_ID)
    dictionaries = PronunciationDictionaries(folder / "pronunciations")
    speech = SpeechTranscription(resident, transcriber, cancel_common=cancel_common,
                                 private_audio_root=profiles.folder, pronunciations=dictionaries.words,
                                 processor=processor)
    long_speech = LongTranscriber(speech)
    files = FileJobs(long_speech)

    def timed_words(samples, language: str, vocabulary: list[str]) -> list[dict]:
        result = speech.audio_bytes(wav_bytes((samples * 32767).astype("<i2")), ".wav",
                                    SpeechOptions(language=language or "auto", vocabulary=vocabulary),
                                    fallback=False, word_timestamps=True, batch=True)
        return [{"word": item.word.strip(), "start_s": item.start, "end_s": item.end} for item in getattr(result, "words", ())]

    speakers = Speakers(folder, recognise=timed_words, decode=pcm_blocks)
    library = TranscriptLibrary(
        folder / "transcripts", long_speech,
        call=(lambda app, tool, arguments, timeout_s: hub_client.call_app(
            app, tool, arguments, token=token, timeout_s=timeout_s)) if hub_client.available else None,
        start_app=partial(hub_client.start_app, token=token), app_url=lambda app: where.app_url(app, "", hub=hub_address),
        open_uri=partial(hub_client.open_uri, token=token),
    )
    store = sessions if sessions is not None else SessionStore()
    model = rewrite_model if rewrite_model is not None else HubRewriteModel(token, hub_address)
    understand_turn = partial(_understand, rewrite_model=model)
    name = display_name()
    voice = resident_voice if resident_voice is not None else ResidentVoice.from_env(
        folder, hub_client=hub_client, cache_transcriber=partial(transcribe_take, speech),
    )
    voice.load_conversations(folder / "voice-conversations.json")
    reading = ReadingStudio(folder, voice)
    listening = ListeningLibrary(folder / "listening", reading)
    upcoming = ListeningList(listening, hub_client, token)
    characters = CharacterVoices(folder / "listening", reading)
    drain_voice = setting("TTS_DRAIN_ON_CLOSE") == "1"

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            warmup = None
            if resident is not None and setting("STT_PREWARM", "1") != "0":
                warmup = resident.warm()
            await run_in_threadpool(_warm_dictation)
            if warmup is not None:
                try:
                    await wait_for(wrap_future(warmup), timeout=STT_STARTUP_WAIT_S)
                except TimeoutError:
                    log.warning("Resident speech is still warming; requests can use common transcription")
                except ResidentUnavailable:
                    # When the resident cannot start, text and common speech stay available.
                    pass
            voice.start()
            await run_in_threadpool(library.start)
            await run_in_threadpool(listening.start)
            upcoming.start()
            await run_in_threadpool(characters.start)
            yield
        finally:
            try:
                proposals.close()
                await run_in_threadpool(library.close)
                await run_in_threadpool(files.close)
                await run_in_threadpool(speakers.shutdown)
            except Exception:
                log.warning("The transcript work did not stop cleanly", exc_info=True)
            await run_in_threadpool(upcoming.close)
            await run_in_threadpool(listening.close)
            await run_in_threadpool(reading.close)
            try:
                await run_in_threadpool(voice.close, drain=drain_voice)
            finally:
                if resident is not None:
                    await run_in_threadpool(resident.close)
                if processor is not None:
                    await run_in_threadpool(processor.close)

    app = FastAPI(title=name, version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.data_folder = folder
    app.state.upcoming = upcoming
    app.state.request_voice_close = lambda force=False: voice.request_close(drain=drain_voice and not force)

    origins = [origin.strip() for origin in setting("WEB_ORIGINS").split(",") if origin.strip()]
    if "*" in origins or "null" in origins:
        raise ValueError("BOLTAGON_WEB_ORIGINS requires explicit browser origins")
    install_guard(app, port_getter=lambda: port, dev_origins=origins, strict_ports=True,
                  faustus_origins=_DockOrigins(hub_address, folder))
    if origins:
        app.add_middleware(
            CORSMiddleware, allow_origins=origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-Voice-App", "X-Voice-Key"],
            expose_headers=["Server-Timing"],
        )

    @app.middleware("http")
    async def dictation_request_timing(request: Request, call_next):
        if request.method != "POST" or not request.url.path.startswith(
            ("/api/dictation/", "/api/speech/", "/api/agent/call"),
        ):
            return await call_next(request)
        start = perf_counter()
        response = await call_next(request)
        response.headers.append("Server-Timing", f"boltagon;dur={(perf_counter() - start) * 1000:.2f}")
        return response

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            {"detail": {**exc.details, "code": exc.code, "message": exc.message}},
            status_code=exc.status,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        issues = [{"location": issue["loc"], "message": issue["msg"]} for issue in exc.errors()]
        if request.url.path.startswith("/api/voice/profiles"):
            return JSONResponse({"detail": {
                "code": "invalid_arguments", "message": "Invalid voice profile request.", "issues": issues,
                "details": {"message_es": "Solicitud de perfil de voz no válida.", "version": PROFILE_VERSION},
            }}, status_code=422)
        if request.url.path.startswith("/api/voice/"):
            return JSONResponse({"detail": {
                "code": "invalid_arguments", "message": "Invalid voice request.", "issues": issues,
                "details": {"message_es": "Solicitud de voz no válida.", "version": VOICE_VERSION},
            }}, status_code=422)
        return JSONResponse(
            {"detail": {"code": "invalid_arguments", "message": "Invalid dictation request.", "issues": issues}},
            status_code=422,
        )

    def from_upload(turn: UploadTurn, options: DictationOptions) -> DictationResult:
        start = perf_counter()
        if turn.audio is None:
            assert turn.text is not None
            return understand_turn(turn.text, options, start, None, turn.is_final)
        transcription = speech.upload(turn.audio, options)
        return understand_turn(require_text(transcription), options, start, transcription, turn.is_final)

    def from_file(path: str, options: DictationOptions, is_final: bool) -> DictationResult:
        start = perf_counter()
        transcription = speech.file(path, options)
        return understand_turn(require_text(transcription), options, start, transcription, is_final)

    def raw_speech(args: SpeechRequest) -> SpeechResult:
        settings = dict(initial_prompt=args.initial_prompt, vad=args.vad, fallback=args.fallback,
                        timeout_s=args.timeout_s, word_timestamps=args.word_timestamps)
        if args.path is not None:
            return speech.file(args.path, args, **settings)
        assert args.audio is not None
        return speech.upload(args.audio, args, **settings)

    @app.post("/api/speech/transcribe", response_model=TimedSpeechResult | SpeechResult)
    def speech_endpoint(args: SpeechRequest, request: Request) -> SpeechResult:
        if args.path is not None and not check_bearer(request.headers.get("authorization"), token):
            raise AppError("unauthorized", "A family token is required to read a local audio file.", status=401)
        return raw_speech(args)

    @app.post("/api/dictation/end-turn", response_model=EndTurnResult)
    def assess_end_turn(args: EndTurnRequest) -> EndTurnResult:
        interpretation = _understand(args.text, args, perf_counter(), None, False, rewrite_model=None)
        return end_turn(args, interpretation)

    @app.post("/api/dictation/understand", response_model=DictationResult)
    def understand(request: DictationRequest) -> DictationResult:
        return from_upload(request, request)

    @app.post("/api/dictation/sessions", status_code=201, response_model=SessionView)
    def open_session(args: SessionOpen) -> SessionView:
        return store.open(args)

    @app.get("/api/dictation/sessions/{session_id}", response_model=SessionView)
    def read_session(session_id: str) -> SessionView:
        return store.read(session_id)

    @app.post("/api/dictation/sessions/{session_id}/turn", response_model=SessionView)
    def session_turn(session_id: str, args: SessionTurn) -> SessionView:
        options, revision = store.begin_turn(session_id, args.revision, args.context)
        return store.turn(session_id, revision, from_upload(args, options))

    @app.patch("/api/dictation/sessions/{session_id}/fields", response_model=SessionView)
    def session_fix(session_id: str, args: SessionFix) -> SessionView:
        return store.fix(session_id, args)

    @app.delete("/api/dictation/sessions/{session_id}", response_model=SessionView)
    def cancel_session(session_id: str) -> SessionView:
        return store.cancel(session_id)

    @app.post("/api/dictation/sessions/{session_id}/undo", response_model=SessionView)
    def undo_session(session_id: str, args: SessionUndo) -> SessionView:
        return store.undo(session_id, args.undo_token)

    composer = NoteComposer(token, hub_address)

    @app.post("/api/dictation/compose", response_model=ComposeResult)
    def compose(args: ComposeRequest) -> ComposeResult:
        return composer.compose(args)

    def tool_turn(_: object, args: SessionAgentTurn) -> SessionView:
        options, revision = store.begin_turn(args.session_id, args.revision, args.context)
        if args.path is not None:
            result = from_file(args.path, options, args.is_final)
        else:
            assert args.text is not None
            result = understand_turn(args.text, options, perf_counter(), None, args.is_final)
        return store.turn(args.session_id, revision, result)

    pronunciation_router, pronunciation_tools = dictionaries.entry_points()
    voice_router, voice_tools = voice_entry_points(voice, profiles, speech, dictionaries)
    voice_speak = next(tool for tool in voice_tools if tool.name == "voice_speak")
    gateway = VoiceGateway(hub_client, token, resident=voice, voice_speak=voice_speak,
                           private_audio_root=profiles.folder, pronunciations=dictionaries.words, files=files)
    transcript_router, transcript_tools = transcript_entry_points(library, PreferenceStore(folder / "dictation.json"))
    app.include_router(transcript_router)
    app.include_router(pronunciation_router)
    app.include_router(speech_stream_routes(speech))
    app.include_router(live_turn_routes(LiveTurns(speech)))
    app.include_router(speech_file_routes(files, folder / "speech-files"))
    speaker_router, speaker_tools = speaker_entry_points(speakers, folder / "speech-files", token)
    app.include_router(speaker_router)
    transcript_voice_router, transcript_voice_tools = transcript_voice_entry_points(TranscriptVoices(folder / "transcripts" / "voices", library, speakers))
    app.include_router(transcript_voice_router)
    models = SpeechModels(folder)

    @app.get("/api/speech/models")
    def speech_models() -> dict:
        return models.view()

    @app.post("/api/speech/models/{model_id}/install")
    def install_model(model_id: str) -> dict:
        try:
            return models.install(model_id)
        except KeyError as exc:
            raise AppError("not_found", "Unknown speech model.", status=404) from exc

    model_tools = (
        Tool("speech_models", "What recognises speech, speaks and tells voices apart without a graphics card, and fetching one of them "
             "(install: recognise, speak or speakers) in the background; ask again for its progress / "
             "Modelos de voz para el procesador: ver los que hay y descargar uno.",
             SpeechModelsArgs, ann(), lambda _, args: install_model(args.install) if args.install else models.view()),
    )

    app.include_router(voice_router)
    reading_router, reading_tools = reading_entry_points(reading, dictionaries)
    app.include_router(reading_router)
    listening_router, listening_tools = listening_entry_points(listening, upcoming)
    app.include_router(listening_router)
    character_router, character_tools = character_voice_entry_points(characters)
    app.include_router(character_router)
    destination_router, destination_tools = destination_entry_points(Destinations(hub_client, token, library, folder))
    app.include_router(destination_router)
    app.include_router(gateway.routes())
    capabilities = partial(audio_capabilities, name, speech, voice)
    app.include_router(audio_routes(speech, voice, capabilities))
    tools = (
        Tool("audio_capabilities", "Discover audio endpoints and limits / Consultar las rutas y límites de audio.",
             WireModel, ann(read_only=True), lambda _, args: capabilities(), capped=False),
        probar.PHRASE_BANK_TOOL,
        Tool("speech_normalize", "Prepare text for speech / Preparar texto para voz.",
             SpeechNormalizeArguments, ann(read_only=True),
             lambda _, args: speech_normalize(args, dictionaries.words(args.person_id)), capped=False),
        Tool("speech_transcribe", "Transcribe with optional word timings / Transcribir con tiempos por palabra opcionales.",
             SpeechRequest, ann(read_only=True), lambda _, args: raw_speech(args), timeout_s=65, capped=False),
        Tool("dictation_end_turn",
             "Propose an end-of-turn pause from provisional text / Proponer el corte con texto provisional.",
             EndTurnRequest, ann(read_only=True), lambda _, args: assess_end_turn(args), capped=False),
        Tool("dictation_understand",
             "Clean dictation, extract fields or suggest tone edits on context.draft / "
             "Limpiar dictado, extraer campos o proponer cambios de tono sobre context.draft.",
             TextArguments, ann(read_only=True),
             lambda _, args: understand_turn(args.text, args, perf_counter(), None, args.is_final), capped=False),
        Tool("dictation_compose", "Turn a note into polished text, a message, an email, a task list or a summary / "
             "Convertir una nota en texto pulido, mensaje, correo, lista o resumen.",
             ComposeRequest, ann(read_only=True), lambda _, args: composer.compose(args), timeout_s=85, capped=False),
        Tool("dictation_audio", "Transcribe local audio and extract fields / Transcribir audio y extraer campos.",
             AudioArguments, ann(read_only=True),
             lambda _, args: from_file(args.path, args, args.is_final), timeout_s=65, capped=False),
        Tool("dictation_session_open", "Open an incremental dictation session / Abrir una sesión de dictado.",
             SessionOpen, ann(), lambda _, args: store.open(args)),
        Tool("dictation_session_get", "Read a dictation session and missing fields / Consultar una sesión de dictado.",
             SessionRef, ann(read_only=True), lambda _, args: store.read(args.session_id), capped=False),
        Tool("dictation_session_turn", "Add an utterance to a dictation session / Añadir una intervención al dictado.",
             SessionAgentTurn, ann(), tool_turn, timeout_s=65, capped=False),
        Tool("dictation_session_fix", "Set or clear typed fields in a dictation session / Fijar campos de dictado.",
             SessionAgentFix, ann(), lambda _, args: store.fix(args.session_id, args), capped=False),
        Tool("dictation_session_cancel", "Cancel a dictation session / Cancelar una sesión de dictado.",
             SessionRef, ann(), lambda _, args: store.cancel(args.session_id)),
        Tool("dictation_session_undo", "Undo the last dictation session change / Deshacer el último cambio de dictado.",
             SessionAgentUndo, ann(), lambda _, args: store.undo(args.session_id, args.undo_token), capped=False),
    ) + transcript_tools + destination_tools + pronunciation_tools + voice_tools + reading_tools + listening_tools + speaker_tools + transcript_voice_tools + character_tools + model_tools + gateway.tools()
    rules_ready = find_spec(".rules", __package__) is not None
    app.include_router(health_router(SERVICE, __version__, extra=lambda: {
        "id": APP_ID, "name": name, "audio_capabilities_url": CAPABILITIES_PATH,
        "dictation_version": VERSION, "transcription": "resident-then-family" if resident else "family",
        "rules_ready": rules_ready, "busy": library.busy() or listening.busy(),
        "tts": voice.health(),
        "voice_gateway": {"state": "configured" if hub_client.available else "no_hub",
                          "transcribe_provider": FILE_PROVIDER, "tts_provider": APP_ID,
                          "tts_compatibility_provider": TTS_PROVIDER},
        "stt": resident.health() if resident else {
            "engine": "family", "model": None, "gpu": None, "warm": False, "state": "disabled",
        },
        **({"stt_processor": processor.health()} if processor is not None else {}),
        "speakers": speakers.health(),
    }, family_health=audit.health))
    def agent_call(tool: str, args: dict) -> dict:
        try:
            return call_tool(tools, None, tool, args)
        except ValidationError as exc:
            if tool not in PROFILE_TOOLS:
                raise
            issues = [{"location": issue["loc"], "message": issue["msg"]} for issue in exc.errors()]
            raise ProfileError("invalid_arguments", "Invalid voice profile request.",
                               "Solicitud de perfil de voz no válida.", issues=issues) from exc

    proposals = transcript_proposals(folder, library)
    rehearse(proposals, tools)
    install_proposals(app, proposals)
    app.include_router(make_agent_router(
        proposals=proposals,
        tools_fn=lambda: tool_catalog(tools), token_fn=lambda: token, app_name=name,
        call_fn=agent_call,
        audit_call=audit.record_call, skills=skills.auto(name, folder) or False,
        instructions=(
            "Use the versioned dictation result. In free mode, use context.draft and context.edit_mode to propose edits. "
            "Session changes return undo_token. The caller owns dialogue and actions. "
            "Use transcript_create for a recording that has to be kept, corrected, exported as subtitles or sent to minutes. "
            "Use voice_status to follow voice jobs and voice_cancel to cancel queued or active speech. "
            "Voice profiles require synthetic or self-recorded references, recorded consent and a per-app grant. "
            "To read a chapter with a cast, take ids from reading_voices or reading_cast_suggest, send the phrases to "
            "reading_prepare in order and join them with reading_export."
        ),
    ))

    @app.get("/app-icon.png", include_in_schema=False)
    def icon() -> FileResponse:
        return FileResponse(manifest_path().with_name("app-icon.png"), media_type="image/png")

    @app.get("/cyrano-client.js", include_in_schema=False)
    def legacy_client() -> FileResponse:
        log.warning("/cyrano-client.js is deprecated; use /boltagon-client.js")
        return FileResponse(STATIC / "boltagon-client.js", media_type="text/javascript")

    @app.get("/cyrano-voice.js", include_in_schema=False)
    def legacy_voice_client() -> FileResponse:
        log.warning("/cyrano-voice.js is deprecated; use /boltagon-voice.js")
        return FileResponse(STATIC / "boltagon-voice.js", media_type="text/javascript")

    app.include_router(probar.router)
    if hub_client.available and env_enabled("HOARD_COPILOT"):
        try:
            install_copilot(app, APP_ID, folder, app_name=name)
        except Exception:
            logging.getLogger(__name__).warning("Copilot could not be mounted", exc_info=True)
    family_materials.install(app, library, listening, characters)
    install_spa(app, STATIC, copilot=False)
    # A phone keeps the list with its sound, and sends where it is and what was marked when the connection is back.
    fam_offline.install_fastapi(app, name=name, short_name="Boltagon", static_dir=STATIC, start_url="/#/escuchar", data_dir=folder,
                                reads=[r"/api/listening(/(queue|[0-9a-f-]+))?", r"/api/reading/voices", r"/api/health"],
                                sends=[r"/api/listening/[^/]+/(place|marks)", r"/api/listening/queue(/arrange)?"])
    return app

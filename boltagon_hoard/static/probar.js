import { mountPronunciations } from "./pronunciations.js";
import { mountReadingVoices } from "./reading-voices.js";
import { mountVoiceProfiles } from "./voice-profiles.js";
import { DictationClient } from "/boltagon-client.js";

const copy = {
  es: {
    try: "Probar", intro: "Procesa texto o audio y revisa el contrato de dictado.",
    engineStatus: "Estado de los motores", speech: "Transcripción", voice: "Voz", contract: "Contrato",
    models: "Sin tarjeta gráfica", modelReady: "Instalado", modelGet: megabytes => `Descargar, ${megabytes} MB`, modelComing: percent => `Descargando, ${percent} %`,
    refresh: "Actualizar estado", checking: "Consultando…", ready: "Disponible", unavailable: "No disponible",
    degraded: "Rendimiento reducido", no_hub: "Sin conexión con el Hub", unknownEngineState: "Estado desconocido",
    unknownEngineReason: "El motor no ha indicado la causa.",
    speechStatusError: "No se pudo consultar el estado de la transcripción.",
    voiceStatusError: "No se pudo consultar el estado de la voz.",
    voiceSlow: "La síntesis tarda más que el audio.",
    speechReasons: {
      resident_timeout: "La transcripción superó el tiempo de espera.",
      resident_queue_timeout: "La transcripción agotó el tiempo de espera en la cola.",
      resident_gpu_unavailable: "La GPU de transcripción no está disponible.",
      resident_model_load_failed: "No se ha podido cargar el modelo de transcripción.",
      resident_inference_failed: "El motor no ha podido transcribir el audio.",
      resident_lease_timeout: "Se agotó el tiempo de espera para reservar la GPU de transcripción.",
      resident_lease_rejected: "Se rechazó la reserva de la GPU de transcripción.",
      resident_lease_error: "No se pudo reservar la GPU de transcripción.",
      resident_lease_not_granted: "No se concedió la reserva de la GPU de transcripción.",
    },
    family: "Servicio común", cold: "Por cargar", loading: "Cargando", warming: "Calentando",
    busy: "En uso", disabled: "Desactivado", error: "Error del motor", closed: "Cerrado", stopping: "Cerrando",
    paused: "En pausa", releaseVoice: "Liberar VRAM de voz", resumeVoice: "Reanudar voz",
    voicePowerError: "No se pudo cambiar el estado de la voz.",
    voiceAbsent: "Sin servicio de voz local", rulesReady: "Reglas disponibles", rulesAbsent: "Reglas sin cargar",
    input: "Entrada", mode: "Modo", free: "Libre", structured: "Estructurado", dictationLanguage: "Idioma del dictado",
    es: "Castellano (España)", en: "Inglés", schema: "Esquema de campos (JSON)", context: "Contexto del turno (JSON)",
    contextHelp: "Puedes pasar un borrador o un campo activo, por ejemplo { \"field\": \"concept\" }.",
    source: "Origen", text: "Texto", audio: "Audio", utterance: "Texto dictado", audioFile: "Archivo de audio",
    chooseFile: "Elegir archivo", chooseFiles: "Elegir archivos", noFile: "Ningún archivo",
    vocabulary: "Vocabulario opcional, separado por comas", align: "Ver tiempos por palabra",
    timings: "Palabra, intervalo y confianza", seek: "Pulsa una palabra para escuchar desde ese punto.",
    downloadTimings: "Descargar tiempos para Dorian (JSON)",
    noTiming: "El motor no devolvió tiempos por palabra.", playbackError: "El navegador no puede reproducir este archivo.",
    selectedFiles: count => `${count} ficheros seleccionados`,
    audioHelp: "WAV, WebM, Ogg, MP3, M4A, MP4, AAC o FLAC. Hasta 12 MiB.",
    process: "Procesar", addTurn: "Añadir turno", processing: "Procesando…", processed: "Resultado actualizado.",
    session: "Sesión incremental", start: "Abrir sesión", undo: "Deshacer", cancel: "Cancelar sesión",
    noSession: "Abre una sesión para acumular campos entre turnos.",
    activeSession: (rev, time) => `Revisión ${rev}, Caduca a las ${time}`,
    cancelled: "Sesión cancelada.", expired: "La sesión ha caducado. Puedes abrir otra.",
    emptyText: "Escribe una frase.", emptyAudio: "Elige un archivo de audio.",
    badAudio: "Elige un archivo de audio compatible de hasta 12 MiB.", noSpeech: "No se ha detectado voz.",
    transcriptionUnavailable: "La transcripción no está disponible. Puedes escribir el dictado.",
    audioTooLong: "La transcripción rápida admite hasta 30 segundos. Para grabaciones largas, usa transcribe_file y consulta transcribe_status mediante tu agente.",
    invalidRequest: "El servicio ha rechazado la entrada. Revisa el esquema y el contexto.",
    badJson: title => `${title} debe ser un objeto JSON válido.`, example: "Eh, quiero revisar los movimientos",
    result: "Resultado", noResult: "Aquí aparecerá el contrato al procesar una entrada.",
    clean: "Texto limpio", raw: "Transcripción original", fullJson: "Contrato completo (JSON)",
    final: "Final", partial: "Provisional", empty: "(vacío)",
    bank: "Banco de frases", runText: "Ejecutar con texto", runAudio: "Ejecutar con audio",
    bankAudio: "Grabaciones del banco",
    bankAudioHelp: "Da a cada grabación el nombre del identificador de su frase, por ejemplo initial_fillers.wav.",
    audioMatches: (found, ignored) => `Grabaciones asociadas: ${found}. Sin asociar o repetidas: ${ignored}.`,
    filter: "Filtrar por frase o identificador", bankLoading: "Cargando frases…", bankFailed: "No se pudo cargar el banco de frases.",
    bankCount: count => `Frases disponibles: ${count}`,
    bankProgress: (done, total) => `Ejecutadas: ${done}/${total}`,
    bankSummary: (matched, total, failed) => `Coinciden ${matched}/${total}, Diferencias ${total - matched - failed}, Errores ${failed}`,
    match: "Coincide", different: "Difiere", failed: "Error", pending: "Sin ejecutar",
    expected: "Resultado esperado", observed: "Contrato recibido", differences: "Diferencias",
    attached: "Grabación asociada", noCases: "Ninguna frase coincide con el filtro.", switch: "English",
  },
  en: {
    try: "Try it", intro: "Process text or audio and inspect the dictation contract.",
    engineStatus: "Engine status", speech: "Transcription", voice: "Voice", contract: "Contract",
    models: "Without a graphics card", modelReady: "Installed", modelGet: megabytes => `Download, ${megabytes} MB`, modelComing: percent => `Downloading, ${percent} %`,
    refresh: "Refresh status", checking: "Checking…", ready: "Available", unavailable: "Unavailable",
    degraded: "Reduced performance", no_hub: "No Hub connection", unknownEngineState: "Unknown status",
    unknownEngineReason: "The engine did not report a reason.",
    speechStatusError: "Could not check transcription status.",
    voiceStatusError: "Could not check voice status.",
    voiceSlow: "Synthesis is slower than real time.",
    speechReasons: {
      resident_timeout: "Transcription timed out.",
      resident_queue_timeout: "Transcription timed out while waiting in the queue.",
      resident_gpu_unavailable: "The speech recognition GPU is unavailable.",
      resident_model_load_failed: "The transcription model could not load.",
      resident_inference_failed: "The engine could not transcribe the audio.",
      resident_lease_timeout: "The request to reserve the speech recognition GPU timed out.",
      resident_lease_rejected: "The reservation for the speech recognition GPU was rejected.",
      resident_lease_error: "The speech recognition GPU could not be reserved.",
      resident_lease_not_granted: "The reservation for the speech recognition GPU was not granted.",
    },
    family: "Shared service", cold: "Not yet loaded", loading: "Loading", warming: "Warming up",
    busy: "In use", disabled: "Disabled", error: "Engine error", closed: "Closed", stopping: "Closing",
    paused: "Paused", releaseVoice: "Release voice VRAM", resumeVoice: "Resume voice",
    voicePowerError: "Could not change the voice state.",
    voiceAbsent: "Local voice service unavailable", rulesReady: "Rules available", rulesAbsent: "Rules unavailable",
    input: "Input", mode: "Mode", free: "Free", structured: "Structured", dictationLanguage: "Dictation language",
    es: "Spanish (Spain)", en: "English", schema: "Field schema (JSON)", context: "Turn context (JSON)",
    contextHelp: "You can pass a draft or an active field, for example { \"field\": \"concept\" }.",
    source: "Source", text: "Text", audio: "Audio", utterance: "Dictated text", audioFile: "Audio file",
    vocabulary: "Optional vocabulary, separated by commas", align: "Show word timings",
    timings: "Word, interval and confidence", seek: "Select a word to play from that point.",
    downloadTimings: "Download timings for Dorian (JSON)",
    noTiming: "The recogniser returned no word timings.", playbackError: "The browser cannot play this file.",
    chooseFile: "Choose file", chooseFiles: "Choose files", noFile: "No file selected",
    selectedFiles: count => `${count} files selected`,
    audioHelp: "WAV, WebM, Ogg, MP3, M4A, MP4, AAC or FLAC. Up to 12 MiB.",
    process: "Process", addTurn: "Add turn", processing: "Processing…", processed: "Result updated.",
    session: "Incremental session", start: "Open session", undo: "Undo", cancel: "Cancel session",
    noSession: "Open a session to accumulate fields across turns.",
    activeSession: (rev, time) => `Revision ${rev}, Expires at ${time}`,
    cancelled: "Session cancelled.", expired: "The session expired. You can open a new one.",
    emptyText: "Enter a phrase.", emptyAudio: "Choose an audio file.",
    badAudio: "Choose a supported audio file up to 12 MiB.", noSpeech: "No speech detected.",
    transcriptionUnavailable: serverMessage => serverMessage,
    audioTooLong: "Quick transcription accepts up to 30 seconds. For long recordings, use transcribe_file and check transcribe_status through your agent.",
    invalidRequest: "The service rejected the input. Check the schema and context.",
    badJson: title => `${title} must be a valid JSON object.`, example: "Um, I'd like to review the transactions",
    result: "Result", noResult: "The contract will appear here after you process an input.",
    clean: "Clean text", raw: "Original transcript", fullJson: "Full contract (JSON)",
    final: "Final", partial: "Provisional", empty: "(empty)",
    bank: "Phrase bank", runText: "Run with text", runAudio: "Run with audio",
    bankAudio: "Phrase bank recordings",
    bankAudioHelp: "Name each recording after its phrase ID, for example initial_fillers.wav.",
    audioMatches: (found, ignored) => `Matched recordings: ${found}. Unmatched or duplicate: ${ignored}.`,
    filter: "Filter by phrase or ID", bankLoading: "Loading phrases…", bankFailed: "Could not load the phrase bank.",
    bankCount: count => `Available phrases: ${count}`,
    bankProgress: (done, total) => `Completed: ${done}/${total}`,
    bankSummary: (matched, total, failed) => `Matches ${matched}/${total}, Differences ${total - matched - failed}, Errors ${failed}`,
    match: "Match", different: "Different", failed: "Error", pending: "Pending",
    expected: "Expected result", observed: "Returned contract", differences: "Differences",
    attached: "Recording matched", noCases: "No phrases match the filter.", switch: "Castellano",
  },
};

const client = new DictationClient();
const el = id => document.getElementById(id);
const json = value => JSON.stringify(value, null, 2);
const preferred = new URLSearchParams(location.search).get("lang");
let locale = ["es", "en"].includes(preferred) ? preferred : navigator.language.startsWith("es") ? "es" : "en";
const t = () => copy[locale];
const setProfileLocale = mountVoiceProfiles(locale);
const pronunciations = mountPronunciations(client, () => el("dictation-language").value);
const readingVoices = mountReadingVoices(client, () => (locale === "es" ? "es-ES" : "en-GB"));
const audioTypes = new Map(Object.entries({
  wav: "audio/wav", webm: "audio/webm", ogg: "audio/ogg", mp3: "audio/mpeg",
  m4a: "audio/m4a", mp4: "audio/mp4", aac: "audio/aac", flac: "audio/flac",
}));
const resultKeys = ["edits", "fields", "missing", "ambiguous", "changed", "is_final", "timings_ms", "warnings"];
const state = {
  health: undefined, voice: undefined, healthLoading: false, result: null, models: null, modelsTimer: 0,
  voicePowerBusy: false, voicePowerError: false,
  session: null, inputBusy: false, inputMessage: [], inputError: false,
  cases: [], rows: new Map(), files: new Map(), ignored: 0, bankBusy: false,
  bankMessage: ["bankLoading"], bankResults: new Map(),
};

function messageText([key, ...args]) {
  const message = Object.hasOwn(t(), key) ? t()[key] : key;
  return typeof message === "function" ? message(...args) : message ?? "";
}

function renderMessage(id, message, error = false) {
  el(id).textContent = messageText(message);
  el(id).dataset.error = String(error);
}

const engineStates = new Set([
  "checking", "family", "cold", "loading", "warming", "ready", "busy", "paused",
  "closed", "stopping", "disabled", "no_hub", "degraded", "unavailable", "error", "voiceAbsent",
]);
const diagnosticStates = new Set(["degraded", "unavailable", "error"]);

function localizedDiagnostic(detail) {
  const message = locale === "es" ? detail?.message_es : detail?.message;
  return typeof message === "string" ? message.trim() : "";
}

function renderEngine(id, stateKey, diagnostic = "") {
  const key = engineStates.has(stateKey) ? stateKey : "unknownEngineState";
  const warning = el(id + "-warning");
  warning.textContent = diagnostic || (diagnosticStates.has(key) ? t().unknownEngineReason : "");
  warning.hidden = !warning.textContent;
  renderMessage(id + "-state", [key]);
  el(id + "-state").dataset.tone = warning.hidden ? tone(key) : "problem";
}

function renderHealth() {
  const { health, voice } = state;
  const stt = health?.stt;
  const voiceKey = voice === undefined ? "checking" : voice?.missing ? "voiceAbsent" : voice?.state ?? "unavailable";
  const speechKey = health === undefined ? "checking"
    : health?.transcription === "family" ? "family" : stt?.state ?? "unavailable";
  let speechDiagnostic = "";
  if (health === null) {
    speechDiagnostic = t().speechStatusError;
  } else if (diagnosticStates.has(speechKey)) {
    const reasons = t().speechReasons;
    speechDiagnostic = localizedDiagnostic(stt) || (Object.hasOwn(reasons, stt?.reason) ? reasons[stt.reason] : "");
  }

  let voiceDiagnostic = "";
  if (voice === null) {
    voiceDiagnostic = t().voiceStatusError;
  } else if (diagnosticStates.has(voiceKey)) {
    voiceDiagnostic = localizedDiagnostic(voice?.error) || localizedDiagnostic(voice);
  } else if (voice?.degraded && (voiceKey === "ready" || voiceKey === "busy")) {
    const warning = voice.warnings?.find(detail => detail.code === "voice_slower_than_realtime");
    voiceDiagnostic = localizedDiagnostic(warning) || t().voiceSlow;
  }

  renderEngine("speech", speechKey, speechDiagnostic);
  renderEngine("voice", voiceKey, voiceDiagnostic);
  el("speech-engine").textContent = stt?.engine === "family" ? "" :
    [stt?.engine, stt?.model, stt?.gpu == null ? "" : `GPU ${stt.gpu}`].filter(Boolean).join(", ");
  el("voice-engine").textContent = voice?.engine_id ?? "";
  el("voice-power").hidden = !voice?.power_available;
  el("voice-power").disabled = state.voicePowerBusy || state.healthLoading;
  el("voice-power").textContent = voice?.paused ? t().resumeVoice : t().releaseVoice;
  renderMessage("voice-power-status", [state.voicePowerError ? "voicePowerError" : ""], state.voicePowerError);
  renderMessage("service-version", [health === undefined ? "checking" : health?.dictation_version ?? "unavailable"]);
  renderMessage("rules-state", [health ? health.rules_ready ? "rulesReady" : "rulesAbsent" : ""]);
  const name = health?.name || "Boltagon's Hoard";
  document.title = `${t().try}, ${name}`;
  el("refresh").disabled = state.healthLoading || state.voicePowerBusy;
}

function tone(key) {
  if (["ready", "busy"].includes(key)) return "ready";
  if (["no_hub", "voiceAbsent", "disabled"].includes(key)) return "problem";
  return "";
}

/** What recognises, speaks and tells voices apart on the processor: what there is, and fetching what is missing. */
function renderModels() {
  const box = el("speech-models");
  box.hidden = !state.models?.length;
  box.querySelectorAll("dd").forEach(row => row.remove());
  for (const model of state.models ?? []) {
    const row = document.createElement("dd");
    row.className = "speech-model";
    const name = document.createElement("span");
    name.textContent = model.name[locale] ?? model.name.en;
    row.append(name);
    if (["installed", "fetching"].includes(model.state)) {
      const said = document.createElement("span");
      said.className = "meta";
      said.textContent = model.state === "installed" ? t().modelReady : t().modelComing(Math.round(model.progress * 100));
      row.append(said);
    } else {
      const get = document.createElement("button");
      get.type = "button";
      get.className = "h-btn h-btn-s";
      get.textContent = t().modelGet(Math.round(model.bytes / 1e6));
      get.title = model.error ?? "";
      get.addEventListener("click", () => readModels(`/${model.id}/install`));
      row.append(get);
    }
    box.append(row);
  }
}

async function readModels(action = "") {
  clearTimeout(state.modelsTimer);
  const found = await client.request("/api/speech/models" + action, action ? "POST" : "GET", action ? {} : undefined, AbortSignal.timeout(8000)).catch(() => null);
  const coming = state.models?.some(model => model.state === "fetching");
  if (found) state.models = found.models;
  renderModels();
  if (state.models?.some(model => model.state === "fetching")) state.modelsTimer = setTimeout(readModels, 1500);
  else if (coming) refreshHealth();
}

async function refreshHealth() {
  state.healthLoading = true;
  renderHealth();
  await Promise.all([
    client.health({ signal: AbortSignal.timeout(4000) })
      .then(health => { state.health = health; }, () => { state.health = null; }),
    client.request("/api/voice/status", "GET", undefined, AbortSignal.timeout(4000))
      .then(voice => { state.voice = voice; }, error => { state.voice = error.status === 404 ? { missing: true } : null; }),
  ]);
  state.healthLoading = false;
  renderHealth();
}

async function changeVoicePower() {
  if (!state.voice?.power_available || state.voicePowerBusy) return;
  state.voicePowerBusy = true;
  state.voicePowerError = false;
  renderHealth();
  try {
    state.voice = await client.request("/api/voice/power", "POST", { paused: !state.voice.paused },
      AbortSignal.timeout(20000));
  } catch {
    state.voicePowerError = true;
    await refreshHealth();
  } finally {
    state.voicePowerBusy = false;
    renderHealth();
  }
}

function renderInput() {
  const active = state.session?.state === "active";
  const audio = el("input-form").elements.source.value === "audio";
  el("schema-panel").hidden = el("mode").value !== "structured";
  for (const id of ["mode", "dictation-language", "schema"]) el(id).disabled = active || state.inputBusy;
  el("text-panel").hidden = audio;
  el("audio-panel").hidden = !audio;
  el("align").hidden = !audio || active;
  el("align").disabled = state.inputBusy;
  el("vocabulary").disabled = active || state.inputBusy;
  el("audio-selection").textContent = el("audio").files[0]?.name ?? t().noFile;
  el("process").textContent = active ? t().addTurn : t().process;
  el("start-session").hidden = active;
  el("cancel-session").hidden = !active;
  el("undo-session").hidden = !state.session?.undo_token;
  for (const id of ["process", "start-session", "cancel-session", "undo-session"]) el(id).disabled = state.inputBusy;
  const { revision, expires, state: sessionState } = state.session ?? {};
  const time = expires?.toLocaleTimeString(document.documentElement.lang, { hour: "2-digit", minute: "2-digit" });
  renderMessage("session-info", [active ? "activeSession" : sessionState === "cancelled" ? "cancelled" : "noSession", revision, time]);
  renderMessage("input-status", state.inputMessage, state.inputError);
}

function renderAlignment(result) {
  const player = el("timing-player");
  if (state.playingFile !== state.alignedFile) {
    player.pause();
    if (player.src) URL.revokeObjectURL(player.src);
    player.removeAttribute("src");
    if (state.alignedFile) player.src = URL.createObjectURL(state.alignedFile);
    state.playingFile = state.alignedFile;
  }
  const aligned = Boolean(state.alignedFile);
  el("alignment").hidden = !aligned;
  el("dictation-text").hidden = aligned;
  el("word-list").replaceChildren();
  el("download-timings").hidden = !aligned || !result?.words?.length;
  if (!aligned) return;
  renderMessage("timing-help", [result.words?.length ? "seek" : result.text ? "noTiming" : "noSpeech"]);
  const seconds = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  for (const { word, start, end, probability } of result.words ?? []) {
    const button = document.createElement("button");
  button.className = "h-btn";
    const caption = document.createElement("small");
    const confidence = probability == null ? "" : `, ${Math.round(probability * 100)} %`;
    caption.textContent = `${seconds.format(start)}–${seconds.format(end)} s${confidence}`;
    button.append(word, caption);
    button.onclick = () => {
      player.currentTime = start;
      player.play().catch(() => renderMessage("timing-help", ["playbackError"], true));
    };
    el("word-list").append(button);
  }
}

function renderResult() {
  const { result } = state;
  renderAlignment(result);
  el("no-result").hidden = Boolean(result);
  el("result").hidden = !result;
  renderMessage("result-status", [result ? state.alignedFile || result.is_final ? "final" : "partial" : ""]);
  if (!result) return;
  el("clean-result").textContent = result.text_clean || t().empty;
  el("raw-result").textContent = result.raw_transcript || t().empty;
  el("result-fields").replaceChildren(...resultKeys.filter(key => Object.hasOwn(result, key)).map(key => {
    const row = document.createElement("div");
    const label = document.createElement("dt");
    const value = document.createElement("dd");
    const code = document.createElement("code");
    const pre = document.createElement("pre");
    code.textContent = key;
    pre.textContent = json(result[key]);
    label.append(code);
    value.append(pre);
    row.append(label, value);
    return row;
  }));
  el("result-json").textContent = json(result);
}

function jsonObject(id, label) {
  try {
    const value = JSON.parse(el(id).value);
    if (value && typeof value === "object" && !Array.isArray(value)) return value;
  } catch {
    // The same message covers invalid JSON syntax and non-object values.
  }
  throw new Error(t().badJson(t()[label]));
}

function speechOptions() {
  const language = el("dictation-language").value;
  const vocabulary = el("input-form").elements.source.value === "audio"
    ? el("vocabulary").value.split(",").map(term => term.trim()).filter(Boolean) : [];
  return { language, person_id: pronunciations.personId(), vocabulary };
}

function options() {
  const schema = el("mode").value === "structured" ? jsonObject("schema", "schema") : undefined;
  return { ...speechOptions(), schema };
}

function showSession(view, settings = state.session?.settings) {
  const restoring = state.session?.state === "cancelled" && view.state === "active";
  state.session = view.state === "removed" ? null :
    { ...view, settings, expires: new Date(Date.now() + view.expires_in_s * 1000) };
  if (restoring) {
    el("mode").value = settings.schema ? "structured" : "free";
    el("dictation-language").value = settings.language;
    if (settings.schema) el("schema").value = json(settings.schema);
  }
  state.result = view.result;
  state.alignedFile = null;
}

function errorNotice(error) {
  const translated = {
    invalid_audio: "badAudio", no_speech: "noSpeech", invalid_arguments: "invalidRequest",
    service_unavailable: "unavailable", transcription_unavailable: "transcriptionUnavailable",
    audio_too_long: "audioTooLong",
  }[error.code];
  return [translated ?? error.message, error.message];
}

async function withInput(operation) {
  if (state.inputBusy) return;
  state.inputBusy = true;
  state.inputMessage = ["processing"];
  state.inputError = false;
  renderInput();
  try {
    await operation();
    state.inputMessage = ["processed"];
  } catch (error) {
    if (error.code === "session_missing") {
      state.session = null;
      state.inputMessage = ["expired"];
    } else {
      state.inputMessage = errorNotice(error);
    }
    state.inputError = true;
  } finally {
    state.inputBusy = false;
    renderInput();
    renderResult();
  }
}

function suffix(file) {
  return file.name.split(".").at(-1).toLowerCase();
}

function audioOptions(file) {
  if (!file) throw new Error(t().emptyAudio);
  return { mimeType: audioTypes.get(suffix(file)) ?? file.type };
}

async function alignAudio() {
  const file = el("audio").files[0];
  state.result = await client.transcribeAudio(file, {
    ...audioOptions(file), ...speechOptions(), context: jsonObject("context", "context"), word_timestamps: true,
  });
  state.alignedFile = file;
}

async function processInput() {
  const session = state.session?.state === "active" ? state.session : null;
  const text = el("text").value;
  const file = el("audio").files[0];
  const useAudio = el("input-form").elements.source.value === "audio";
  if (!useAudio && !text.trim()) throw new Error(t().emptyText);
  const context = jsonObject("context", "context");
  const args = {
    ...(session ? { revision: session.revision } : options()),
    ...(useAudio ? audioOptions(file) : {}),
    context,
  };
  if (session) {
    showSession(await (useAudio
      ? client.sessionAudio(session.session_id, file, args)
      : client.sessionText(session.session_id, text, args)));
  } else {
    state.result = await (useAudio ? client.understandAudio(file, args) : client.understandText(text, args));
    state.alignedFile = null;
  }
}

function same(left, right) {
  if (left === right) return true;
  if (!left || !right || typeof left !== "object" || typeof right !== "object" ||
      Array.isArray(left) !== Array.isArray(right)) return false;
  const keys = Object.keys(left);
  return keys.length === Object.keys(right).length &&
    keys.every(key => Object.hasOwn(right, key) && same(left[key], right[key]));
}

function differences(phrase, result, source) {
  const { expected, request } = phrase;
  const actualFields = Object.fromEntries(Object.entries(result.fields).map(([key, entry]) => [key, entry.value]));
  const unexpected = ["text_clean", "edits", "missing", "ambiguous"].filter(key => !same(expected[key], result[key]));
  if (!same(expected.fields, actualFields)) unexpected.push("fields");
  if (!same([...(expected.changed ?? Object.keys(expected.fields))].sort(), [...result.changed].sort())) {
    unexpected.push("changed");
  }
  if (!result.is_final) unexpected.push("is_final");
  if (source === "text" && request.text !== result.raw_transcript) unexpected.push("raw_transcript");
  if ((expected.warning && !result.warnings?.includes(expected.warning)) ||
      (expected.confirmation_required !== undefined &&
       expected.confirmation_required !== Boolean(result.warnings?.includes("confirmation_required")))) {
    unexpected.push("warnings");
  }
  if (Object.entries(expected.evidence ?? {}).some(([key, quote]) => result.fields[key]?.quote !== quote) ||
      Object.values(result.fields).some(({ quote }) => !quote || !result.raw_transcript.includes(quote))) {
    unexpected.push("fields.quote");
  }
  return unexpected;
}

function create(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function caseBox(label, value) {
  const box = create("div");
  const pre = create("pre", "", json(value));
  pre.tabIndex = 0;
  box.append(create("h3", "", label), pre);
  return box;
}

function renderCase(phrase) {
  const entry = state.rows.get(phrase.case);
  const observed = state.bankResults.get(phrase.case);
  const verdict = observed?.error ? "failed" : !observed ? "pending" :
    observed.differences.length ? "different" : "match";
  entry.badge.dataset.tone = observed?.error ? "error" : verdict;
  entry.badge.textContent = observed ? `${t()[observed.source]}, ${t()[verdict]}` : t().pending;
  const file = state.files.get(phrase.case);
  entry.attached.textContent = file ? `${t().attached}, ${file.name}` : "";
  entry.differences.textContent = observed?.differences?.length
    ? `${t().differences}, ${observed.differences.join(", ")}` : "";
  entry.data.replaceChildren(caseBox(t().expected, phrase.expected));
  if (observed?.result) entry.data.append(caseBox(t().observed, observed.result));
  if (observed?.error) entry.data.append(create("p", "meta", messageText(errorNotice(observed.error))));
}

function filterCases() {
  const query = el("case-filter").value.trim().toLowerCase();
  let count = 0;
  for (const { row, key } of state.rows.values()) {
    row.hidden = !key.includes(query);
    if (!row.hidden) count++;
  }
  const message = el("no-cases");
  message.hidden = count > 0 || !state.cases.length;
  message.textContent = t().noCases;
}

function renderBank() {
  el("run-text").disabled = state.bankBusy || !state.cases.length;
  el("run-audio").disabled = state.bankBusy || !state.files.size;
  el("bank-audio").disabled = state.bankBusy || !state.cases.length;
  const selected = el("bank-audio").files;
  el("bank-selection").textContent = selected.length > 1 ? t().selectedFiles(selected.length) :
    selected[0]?.name ?? t().noFile;
  renderMessage("bank-status", state.bankMessage, state.bankMessage[0] === "bankFailed");
  renderMessage("audio-matches", state.files.size || state.ignored ? ["audioMatches", state.files.size, state.ignored] : []);
}

function renderLocale() {
  document.documentElement.lang = locale === "es" ? "es-ES" : "en";
  for (const node of document.querySelectorAll("[data-copy]")) node.textContent = t()[node.dataset.copy];
  for (const node of document.querySelectorAll("[data-aria]")) node.setAttribute("aria-label", t()[node.dataset.aria]);
  el("ui-language").textContent = t().switch;
  el("ui-language").lang = locale === "es" ? "en" : "es-ES";
  el("home").href = "/?lang=" + locale;
  el("text").placeholder = t().example;
  el("case-filter").placeholder = t().filter;
  setProfileLocale(locale);
  pronunciations.setLocale();
  readingVoices.setLocale();
  renderModels();
  renderHealth();
  renderInput();
  renderResult();
  renderBank();
  for (const phrase of state.cases) renderCase(phrase);
  filterCases();
}

async function loadBank() {
  try {
    const { cases } = await client.request("/api/probar/cases", "GET", undefined, AbortSignal.timeout(4000));
    state.cases = cases;
    for (const phrase of cases) {
      const row = create("details", "case");
      const summary = create("summary");
      const badge = create("span", "badge");
      const label = create("span", "case-label", phrase.request.text);
      label.lang = phrase.request.language;
      summary.append(badge, label, create("code", "case-id", phrase.case));
      const body = create("div", "case-body");
      const attached = create("p", "meta");
      const differences = create("p", "meta");
      const data = create("div", "case-data");
      body.append(attached, differences, data);
      row.append(summary, body);
      const key = `${phrase.case} ${phrase.request.text}`.toLowerCase();
      state.rows.set(phrase.case, { row, badge, attached, differences, data, key });
      el("cases").append(row);
      renderCase(phrase);
    }
    state.bankMessage = ["bankCount", cases.length];
  } catch {
    state.bankMessage = ["bankFailed"];
  }
  renderBank();
  filterCases();
}

function attachFiles() {
  state.files.clear();
  state.ignored = 0;
  for (const file of el("bank-audio").files) {
    const id = file.name.slice(0, file.name.lastIndexOf(".")).toLowerCase();
    if (!audioTypes.has(suffix(file)) || !state.rows.has(id) || state.files.has(id)) state.ignored++;
    else state.files.set(id, file);
  }
  for (const phrase of state.cases) renderCase(phrase);
  renderBank();
}

async function runBank(source) {
  if (state.bankBusy) return;
  const cases = source === "audio" ? state.cases.filter(phrase => state.files.has(phrase.case)) : state.cases;
  if (!cases.length) return;
  state.bankBusy = true;
  state.bankResults.clear();
  for (const phrase of state.cases) renderCase(phrase);
  let done = 0, matched = 0, failed = 0;
  state.bankMessage = ["bankProgress", done, cases.length];
  renderBank();
  for (const phrase of cases) {
    const { text, ...args } = phrase.request;
    const file = state.files.get(phrase.case);
    const signal = AbortSignal.timeout(65000);
    try {
      const result = await (source === "audio"
        ? client.understandAudio(file, { ...args, ...audioOptions(file), signal })
        : client.understandText(text, { ...args, signal }));
      const mismatches = differences(phrase, result, source);
      if (!mismatches.length) matched++;
      state.bankResults.set(phrase.case, { source, result, differences: mismatches });
    } catch (error) {
      failed++;
      state.bankResults.set(phrase.case, { source, error });
    }
    renderCase(phrase);
    state.bankMessage = ["bankProgress", ++done, cases.length];
    renderBank();
  }
  state.bankBusy = false;
  state.bankMessage = ["bankSummary", matched, cases.length, failed];
  renderBank();
}

el("schema").value = json({
  type: "object",
  properties: {
    amount_cents: { type: "integer", format: "amount_cents", minimum: 1 },
    concept: { type: "string" },
  },
  required: ["amount_cents", "concept"],
});
el("context").value = "{}";
el("dictation-language").value = locale === "es" ? "es-ES" : "en";
el("ui-language").addEventListener("click", () => {
  locale = locale === "es" ? "en" : "es";
  const url = new URL(location.href);
  url.searchParams.set("lang", locale);
  history.replaceState(null, "", url);
  renderLocale();
});
el("refresh").addEventListener("click", () => { refreshHealth(); readModels(); });
el("voice-power").addEventListener("click", changeVoicePower);
el("input-form").addEventListener("change", renderInput);
el("align").addEventListener("click", () => withInput(alignAudio));
el("download-timings").addEventListener("click", () => {
  const { language, words } = state.result ?? {};
  if (!state.alignedFile || !words?.length) return;
  const transcript = { language, words: words.map(({ word, start, end, probability }) =>
    ({ word, start, end, probability })) };
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(transcript)], { type: "application/json" }));
  link.download = "speech-timings.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
});
el("input-form").addEventListener("submit", event => {
  event.preventDefault();
  withInput(processInput);
});
el("start-session").addEventListener("click", () => withInput(async () => {
  const settings = options();
  showSession(await client.openSession(settings), settings);
}));
el("cancel-session").addEventListener("click", () => withInput(async () => {
  showSession(await client.cancelSession(state.session.session_id));
}));
el("undo-session").addEventListener("click", () => withInput(async () => {
  const { session_id: id, undo_token: token } = state.session;
  showSession(await client.undoSession(id, token));
}));
el("bank-audio").addEventListener("change", attachFiles);
el("run-text").addEventListener("click", () => runBank("text"));
el("run-audio").addEventListener("click", () => runBank("audio"));
el("case-filter").addEventListener("input", filterCases);
renderLocale();
refreshHealth();
readModels();
loadBank();

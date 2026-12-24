import { DictationClient } from "/boltagon-client.js";
import { LiveDictation, wavBlob } from "/live-dictation.js";
import { draft } from "/kit.js";
import { fillPlaces, offerOrder } from "/deliver.js";
import { showSpeakers } from "/speakers.js";
import { showChanges } from "/changes.js";
import { Wave } from "/wave.js";
import { leaveListen, mountListen, renderListen, showListen } from "/listen.js";

const copy = {
  es: {
    sections: "Secciones", dictate: "Dictar", transcripts: "Transcripciones", listen: "Escuchar", takeTo: "Llevar a", tryLabel: "Probar", switchLabel: "English", language: "Idioma",
    spanish: "Castellano", english: "Inglés", detect: "Detectar", noteText: "Texto de la nota", placeholder: "Pulsa el micrófono y habla. También puedes escribir.",
    idle: "Pulsa para dictar", listening: "Escuchando", finishing: "Terminando la última frase…", opening: "Abriendo el micrófono…",
    help: "Ctrl + espacio empieza y para.", helpOn: "Haz pausas con naturalidad. Ctrl + espacio para terminar.", micStart: "Empezar a dictar", micStop: "Terminar el dictado",
    copy: "Copiar", copied: "Texto copiado.", copyFailed: "El navegador no ha dejado copiar. Usa el botón Copiar.", undo: "Deshacer", turnInto: "Convertir en…",
    styleClean: "Texto pulido", styleMessage: "Mensaje", styleEmail: "Correo", styleList: "Lista de tareas", styleBrief: "Resumen",
    converting: "Escribiendo la propuesta…", converted: "Texto convertido. Deshacer recupera el anterior.", newNote: "Nota nueva", openPhrases: "Ver frases y audio",
    preferences: "Ajustes del dictado", vocabulary: "Nombres y términos que debe reconocer, separados por comas", pause: "Pausa que cierra una frase",
    autoCopy: "Copiar el texto al terminar", commands: "Entender órdenes: «cambia A por B», «borra eso», «pon A en mayúsculas»", keep: "Guardar cada dictado con su audio",
    recent: "Recientes", noRecent: "Aquí verás lo que vayas dictando.", saved: "Dictado guardado.", micDenied: "El navegador no tiene permiso para usar el micrófono.",
    micMissing: "No se encuentra ningún micrófono.", micLost: "El micrófono se ha desconectado.", missed: "Una frase no se ha podido transcribir. Está en el audio guardado.",
    edit_target_missing: "Ese texto no está en la nota.", edit_target_ambiguous: "Ese texto aparece más de una vez. Cámbialo a mano.", edit_history_missing: "No hay nada que deshacer.",
    edit_sentence_delete_disabled: "El borrado de frases está desactivado.", edited: "Cambio aplicado.",
    search: "Buscar en lo dicho", dropTitle: "Suelta aquí una grabación", dropHelp: "Audio o vídeo, también de varias horas. Se transcribe en este equipo.", chooseFiles: "Elegir ficheros",
    uploading: (name, share) => `Subiendo ${name} · ${share} %`, uploaded: count => count === 1 ? "Grabación en cola." : `${count} grabaciones en cola.`,
    noTranscripts: "Todavía no hay transcripciones.", noMatches: "Ninguna transcripción contiene eso.", back: "Volver a las transcripciones", titleLabel: "Título", cancel: "Cancelar",
    retry: "Volver a transcribir", finalText: "Texto final", copyText: "Copiar texto", download: "Descargar…", srt: "Subtítulos SRT", vtt: "Subtítulos WebVTT", txt: "Texto",
    json: "Frases con tiempos (JSON)", remove: "Borrar", removed: "Transcripción borrada.", restore: "Recuperar", replaceFind: "Cambiar", replaceBy: "por",
    replaceAll: "En toda la transcripción", replaced: count => count === 1 ? "1 cambio." : `${count} cambios.`, sendTo: "Enviar a", sendMinutes: "Acta de reunión (Talos)",
    sendAtlas: "Archivos del proyecto (Atlas)", project: "Proyecto", noProject: "Sin proyecto", send: "Enviar", sending: "Enviando…", sent: "Enviado.",
    sentTo: { talos: "Acta en Talos", atlas: "Archivo en Atlas" }, open: "Abrir", openFailed: "No se ha podido abrir desde el Hub.", noPhrases: "No se ha reconocido ninguna frase.",
    queued: "En cola", running: "Transcribiendo", done: "Lista", error: "No se ha podido transcribir", cancelled: "Cancelada", speaker: "Hablante",
    phraseText: "Texto de la frase", play: time => `Escuchar desde ${time}`, more: "Acciones de la frase", merge: "Unir con la siguiente", split: "Separar en el cursor",
    drop: "Quitar esta frase", again: "Reconocer otra vez", againEs: "Reconocer en castellano", againEn: "Reconocer en inglés", recognising: "Escuchando otra vez…",
    proposal: text => `Propuesta: ${text || "sin voz"}`, use: "Usar", dismiss: "Descartar", previousPhrase: "Frase anterior", nextPhrase: "Frase siguiente", speed: "Velocidad", position: "Posición en la grabación", originalSound: "Audio original",
    orders: "Órdenes que entiende", ordersList: [["«Cambia martes por jueves»", "Corrige lo ya dictado"], ["«Borra eso»", "Quita la última frase"], ["«Pon Rivas en mayúsculas»", "Cambia solo esa palabra"], ["«Nueva línea», «punto y aparte»", "Coloca el texto"], ["«Apúntalo como tarea»", "Termina la nota y la lleva a esa aplicación"]],
    splitHelp: "Coloca el cursor dentro de la frase, entre dos palabras.",
    serviceDown: "El servicio no responde. Ábrelo desde Hoard Hub.", speechDown: "La transcripción no está disponible ahora.", fragments: count => count === 1 ? "1 frase" : `${count} frases`,
    source: { dictation: "Dictado", upload: "Grabación", family: "De otra aplicación", agent: "De tu agente" }, failed: "No se ha podido completar.",
  },
  en: {
    sections: "Sections", dictate: "Dictate", transcripts: "Transcripts", listen: "Listen", takeTo: "Take to", tryLabel: "Try it", switchLabel: "Castellano", language: "Language",
    spanish: "Spanish", english: "English", detect: "Detect", noteText: "Note text", placeholder: "Press the microphone and speak. You can also type.",
    idle: "Press to dictate", listening: "Listening", finishing: "Finishing the last phrase…", opening: "Opening the microphone…",
    help: "Ctrl + space starts and stops.", helpOn: "Pause naturally. Ctrl + space to finish.", micStart: "Start dictating", micStop: "Finish dictating",
    copy: "Copy", copied: "Text copied.", copyFailed: "The browser did not allow copying. Use the Copy button.", undo: "Undo", turnInto: "Turn into…",
    styleClean: "Polished text", styleMessage: "Message", styleEmail: "Email", styleList: "Task list", styleBrief: "Summary",
    converting: "Writing the proposal…", converted: "Text converted. Undo brings back the previous one.", newNote: "New note", openPhrases: "See phrases and audio",
    preferences: "Dictation settings", vocabulary: "Names and terms to recognise, separated by commas", pause: "Pause that ends a phrase",
    autoCopy: "Copy the text when finished", commands: "Follow orders: “scratch that”, “undo that”", keep: "Keep every dictation with its audio",
    recent: "Recent", noRecent: "What you dictate will appear here.", saved: "Dictation saved.", micDenied: "The browser is not allowed to use the microphone.",
    micMissing: "No microphone was found.", micLost: "The microphone was disconnected.", missed: "One phrase could not be transcribed. It is in the saved audio.",
    edit_target_missing: "That text is not in the note.", edit_target_ambiguous: "That text appears more than once. Change it by hand.", edit_history_missing: "There is nothing to undo.",
    edit_sentence_delete_disabled: "Deleting sentences is turned off.", edited: "Change applied.",
    search: "Search what was said", dropTitle: "Drop a recording here", dropHelp: "Audio or video, even several hours long. It is transcribed on this computer.", chooseFiles: "Choose files",
    uploading: (name, share) => `Uploading ${name} · ${share}%`, uploaded: count => count === 1 ? "Recording queued." : `${count} recordings queued.`,
    noTranscripts: "There are no transcripts yet.", noMatches: "No transcript contains that.", back: "Back to transcripts", titleLabel: "Title", cancel: "Cancel",
    retry: "Transcribe again", finalText: "Final text", copyText: "Copy text", download: "Download…", srt: "SRT subtitles", vtt: "WebVTT subtitles", txt: "Text",
    json: "Timed phrases (JSON)", remove: "Delete", removed: "Transcript deleted.", restore: "Restore", replaceFind: "Change", replaceBy: "to",
    replaceAll: "In the whole transcript", replaced: count => count === 1 ? "1 change." : `${count} changes.`, sendTo: "Send to", sendMinutes: "Meeting minutes (Talos)",
    sendAtlas: "Project files (Atlas)", project: "Project", noProject: "No project", send: "Send", sending: "Sending…", sent: "Sent.",
    sentTo: { talos: "Minutes in Talos", atlas: "File in Atlas" }, open: "Open", openFailed: "It could not be opened from the Hub.", noPhrases: "No phrases were recognised.",
    queued: "Queued", running: "Transcribing", done: "Ready", error: "Could not be transcribed", cancelled: "Cancelled", speaker: "Speaker",
    phraseText: "Phrase text", play: time => `Listen from ${time}`, more: "Phrase actions", merge: "Join with the next one", split: "Split at the cursor",
    drop: "Remove this phrase", again: "Recognise again", againEs: "Recognise in Spanish", againEn: "Recognise in English", recognising: "Listening again…",
    proposal: text => `Proposal: ${text || "no speech"}`, use: "Use it", dismiss: "Dismiss", previousPhrase: "Previous phrase", nextPhrase: "Next phrase", speed: "Speed", position: "Place in the recording", originalSound: "Original audio",
    orders: "Orders it follows", ordersList: [["“Scratch that”", "Removes the last phrase"], ["“Undo that”", "Brings back what was there"], ["“New line”, “new paragraph”", "Places the text"], ["“Save it as a task”", "Finishes the note and takes it to that app"]],
    splitHelp: "Place the cursor inside the phrase, between two words.",
    serviceDown: "The service is not responding. Open it from Hoard Hub.", speechDown: "Transcription is unavailable right now.", fragments: count => count === 1 ? "1 phrase" : `${count} phrases`,
    source: { dictation: "Dictation", upload: "Recording", family: "From another app", agent: "From your agent" }, failed: "It could not be completed.",
  },
};

const el = id => document.getElementById(id);
const client = new DictationClient();
const preferred = new URLSearchParams(location.search).get("lang") || localStorage.getItem("boltagon.locale");
let locale = Object.hasOwn(copy, preferred) ? preferred : navigator.language.startsWith("es") ? "es" : "en";
const t = key => copy[locale][key] ?? key;
const api = (path, method = "GET", body, signal) => client.request(path, method, body, signal);

async function call(path, method, body) {
  // The service explains its own failures in both languages.
  const response = await fetch(path, {
    method, headers: body === undefined ? {} : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
  }).catch(() => { throw new Error(t("serviceDown")); });
  const result = await response.json().catch(() => ({}));
  if (response.ok) return result;
  const detail = result.detail ?? result;
  const error = new Error((locale === "es" && detail.details?.message_es) || detail.message || detail.error || t("failed"));
  error.code = detail.code;
  throw error;
}

function clock(ms) {
  const total = Math.floor(ms / 1000);
  const [h, m, s] = [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60];
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(s).padStart(2, "0")}`;
}

function node(tag, props = {}, ...children) {
  const item = Object.assign(document.createElement(tag), props);
  item.append(...children.filter(child => child !== null && child !== undefined));
  return item;
}

function say(id, text, error = false) {
  el(id).textContent = text;
  el(id).dataset.error = String(error);
}

async function copyText(text, status) {
  try {
    await navigator.clipboard.writeText(text);
    say(status, t("copied"));
  } catch {
    say(status, t("copyFailed"), true);
  }
}

/* ------------------------------------------------------------ dictation -- */

const fresh = () => ({ id: null, phrases: [], blocks: [], history: [], started: null });
const note = { ...fresh(), live: null, busy: false, work: Promise.resolve() };
let settings = { language: "es-ES", vocabulary: [], auto_copy: true, commands: true, keep: true, pause_ms: 900 };

function setNote(text, remember = true) {
  const area = el("note-text");
  if (remember && area.value !== text) note.history.push(area.value);
  area.value = text;
  area.scrollTop = area.scrollHeight;
  renderNote();
}

function renderNote() {
  const text = el("note-text").value;
  el("note-copy").disabled = !text.trim();
  el("note-undo").disabled = !note.history.length;
  el("note-style").disabled = !text.trim() || note.busy || Boolean(note.live);
  el("note-new").disabled = Boolean(note.live) || (!text && !note.id);
  el("note-open").hidden = !note.id;
  if (note.id) el("note-open").href = `#/t/${note.id}`;
  el("mic").setAttribute("aria-pressed", String(Boolean(note.live)));
  el("mic-label").textContent = t(note.live ? "micStop" : "micStart");
  el("capture-state").textContent = t(note.phase ?? "idle");
  el("capture-help").textContent = t(note.live ? "helpOn" : "help");
  draft.keep("note", el("note-text").value);
  offerNotePlaces();
}

/** «Llevar a…» for the note: of the kept dictation, or of the loose words. */
let placesFor = null;
function offerNotePlaces() {
  const filled = Boolean(el("note-text").value.trim()) && !note.live;
  const key = filled ? `${note.id ?? "text"}:${locale}` : "";
  if (key === placesFor) return;
  placesFor = key;
  if (!filled) { el("note-take").closest("label").hidden = true; el("note-order").hidden = true; return; }
  fillPlaces("note-take", { uri: note.id ? `hoard://boltagon/transcript/${note.id}` : null, status: "note-status",
    thing: async () => {
      if (note.id) await saveNote();
      return note.id ? { uri: `hoard://boltagon/transcript/${note.id}` } : { text: el("note-text").value.trim() };
    } });
}

/** Join a phrase to the note at the cursor, with the space and the capital letter it needs. */
function insertPhrase(text) {
  const area = el("note-text");
  const at = document.activeElement === area ? area.selectionEnd : area.value.length;
  const before = area.value.slice(0, at);
  const after = area.value.slice(at);
  const open = /(^|[\s(«“¿¡])$/.test(before);
  const starts = !before.trim() || /[.!?…]\s*$/.test(before) || /\n(- )?$/.test(before);
  const joined = (starts ? text.charAt(0).toUpperCase() + text.slice(1) : text);
  const left = before + (open || /^[\n,.;:!?)»”]/.test(joined) ? "" : " ") + joined;
  const right = after && !/^\s|^[,.;:!?)]/.test(after) ? " " + after : after;
  setNote(left + right);
  area.setSelectionRange(left.length, left.length);
}

async function addPhrase(phrase) {
  const said = phrase.text.trim();
  if (!said) return;
  note.phrases.push({ start_ms: phrase.start_ms, end_ms: Math.max(phrase.start_ms + 1, phrase.end_ms), text: said, language: phrase.language });
  const draft = el("note-text").value;
  const last = note.history.at(-1);
  const context = { cleanup: "full", edit_mode: settings.commands ? "auto" : "dictation" };
  if (draft && draft.length <= 20000) {
    context.draft = draft;
    if (last !== undefined && last !== draft) context.edit_history = { before: last, after: draft };
  }
  let result;
  try {
    result = await client.understandText(said, { language: settings.language, context });
  } catch {
    // The words are never lost when the cleanup fails.
    return insertPhrase(said);
  }
  if (result.edits.length) {
    let text = draft;
    for (const edit of [...result.edits].sort((a, b) => b.start - a.start)) text = text.slice(0, edit.start) + edit.text + text.slice(edit.end);
    if (text === last) {
      note.history.pop();
      setNote(text, false);
    } else setNote(text);
    return say("note-status", t("edited"));
  }
  if (result.text_clean) return insertPhrase(result.text_clean);
  const warning = result.warnings.find(item => item.startsWith("edit_"));
  if (warning) say("note-status", t(warning), true);
}

async function toggleMic() {
  if (note.phase === "opening" || note.phase === "finishing") return;
  if (note.live) return finishNote();
  document.dispatchEvent(new Event("boltagon-dictating"));
  const live = new LiveDictation({ language: settings.language, vocabulary: settings.vocabulary, pauseMs: settings.pause_ms });
  const offset = note.blocks.length * 50;
  live.addEventListener("level", ({ detail }) => el("mic").style.setProperty("--level", Math.min(1, detail.level * 9).toFixed(2)));
  live.addEventListener("partial", ({ detail }) => { el("note-partial").textContent = detail.text; });
  live.addEventListener("phrase", ({ detail }) => {
    const phrase = { ...detail, start_ms: detail.start_ms + offset, end_ms: detail.end_ms + offset };
    note.work = note.work.then(() => addPhrase(phrase));
  });
  live.addEventListener("missed", () => say("note-status", t("missed"), true));
  live.addEventListener("lost", () => { say("note-status", t("micLost"), true); finishNote(); });
  note.phase = "opening";
  say("note-status", "");
  renderNote();
  try {
    await live.start();
  } catch (error) {
    note.phase = null;
    renderNote();
    return say("note-status", t(error.name === "NotFoundError" ? "micMissing" : error.name === "NotAllowedError" ? "micDenied" : "failed"), true);
  }
  note.live = live;
  note.phase = "listening";
  renderNote();
}

async function finishNote() {
  const live = note.live;
  if (!live || note.phase === "finishing") return;
  note.phase = "finishing";
  renderNote();
  await live.stop();
  await note.work;
  note.blocks = note.blocks.concat(live.blocks);
  note.live = null;
  note.phase = null;
  el("mic").style.setProperty("--level", 0);
  renderNote();
  const text = el("note-text").value.trim();
  if (text && settings.auto_copy) await copyText(text, "note-status");
  await saveNote();
  await offerOrder(text, { strip: "note-order", status: "note-status", keep: rest => { setNote(rest); saveNote(); } });
}

async function saveNote() {
  const text = el("note-text").value.trim();
  if (!settings.keep || (!text && !note.phrases.length)) return;
  try {
    if (!note.id) {
      const made = await call("/api/transcripts", "POST", {
        source: "dictation", language: settings.language, document: text, segments: note.phrases, vocabulary: settings.vocabulary,
      });
      note.id = made.id;
    } else {
      await call(`/api/transcripts/${note.id}/segments`, "PUT", { segments: note.phrases });
      await call(`/api/transcripts/${note.id}`, "PATCH", { document: text });
    }
    if (note.blocks.length) {
      const response = await fetch(`/api/transcripts/${note.id}/recording?name=dictado.wav`, { method: "POST", body: wavBlob(note.blocks) });
      if (!response.ok) throw new Error(t("failed"));
    }
    renderNote();
    loadRecent();
  } catch (error) {
    say("note-status", error.message, true);
  }
}

function newNote() {
  Object.assign(note, fresh());
  el("note-text").value = "";
  el("note-partial").textContent = "";
  say("note-status", "");
  renderNote();
  el("note-text").focus();
}

async function convertNote() {
  const style = el("note-style").value;
  el("note-style").value = "";
  const text = el("note-text").value.trim();
  if (!style || !text) return;
  note.busy = true;
  renderNote();
  say("note-status", t("converting"));
  try {
    const result = await call("/api/dictation/compose", "POST", { text, style, language: settings.language });
    setNote(result.text);
    say("note-status", t("converted"));
    await saveNote();
  } catch (error) {
    say("note-status", error.message, true);
  } finally {
    note.busy = false;
    renderNote();
  }
}

function renderSettings() {
  el("note-language").value = settings.language.startsWith("en") ? "en" : "es-ES";
  el("vocabulary").value = settings.vocabulary.join(", ");
  el("pause").value = settings.pause_ms;
  el("pause-value").textContent = `${(settings.pause_ms / 1000).toLocaleString(locale)} s`;
  el("auto-copy").checked = settings.auto_copy;
  el("commands").checked = settings.commands;
  el("keep").checked = settings.keep;
}

async function saveSettings() {
  settings = {
    language: el("note-language").value, pause_ms: Number(el("pause").value), auto_copy: el("auto-copy").checked,
    commands: el("commands").checked, keep: el("keep").checked,
    vocabulary: [...new Set(el("vocabulary").value.split(",").map(term => term.trim().slice(0, 128)).filter(Boolean))].slice(0, 128),
  };
  el("pause-value").textContent = `${(settings.pause_ms / 1000).toLocaleString(locale)} s`;
  await call("/api/dictation/preferences", "PUT", settings).catch(error => say("note-status", error.message, true));
}

/* -------------------------------------------------------------- library -- */

function itemRow(item) {
  const when = new Date(item.created_at).toLocaleString(locale === "es" ? "es-ES" : "en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const state = item.status === "done" ? null : item.status === "running" ? `${t("running")} ${Math.round(item.progress * 100)} %` : t(item.status);
  const facts = [t("source")[item.source], when, item.duration_ms ? clock(item.duration_ms) : null, state].filter(Boolean).join(" · ");
  const copyButton = node("button", { type: "button", textContent: t("copy"), disabled: !item.excerpt });
  copyButton.onclick = async () => {
    const view = await call(`/api/transcripts/${item.id}`, "GET");
    await navigator.clipboard.writeText(view.document || view.text).catch(() => {});
    copyButton.textContent = t("copied");
    setTimeout(() => { copyButton.textContent = t("copy"); }, 1500);
  };
  const row = node("li", {},
    node("a", { href: `#/t/${item.id}`, textContent: item.title }), copyButton,
    item.excerpt && item.excerpt !== item.title ? node("p", { className: "excerpt", textContent: item.excerpt }) : null,
    node("p", { className: "meta", textContent: facts }));
  Object.assign(row.dataset, { hoardThing: `hoard://boltagon/transcript/${item.id}`, hoardType: "text", hoardTitle: item.title });
  return row;
}

async function loadRecent() {
  const { items } = await api("/api/transcripts?limit=8").catch(() => ({ items: [] }));
  el("recent-list").replaceChildren(...(items.length ? items.map(itemRow) : [node("li", {}, node("p", { className: "meta", textContent: t("noRecent") }))]));
}

let libraryTimer;
async function loadLibrary() {
  clearTimeout(libraryTimer);
  const query = el("library-search").value.trim();
  try {
    const { items } = await api(`/api/transcripts?query=${encodeURIComponent(query)}`);
    el("library-list").replaceChildren(...items.map(itemRow));
    el("library-empty").hidden = items.length > 0;
    el("library-empty").textContent = t(query ? "noMatches" : "noTranscripts");
    if (view === "transcripciones" && items.some(item => ["queued", "running"].includes(item.status))) libraryTimer = setTimeout(loadLibrary, 1500);
  } catch {
    showService(null);
  }
}

function upload(file, language) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", `/api/transcripts/upload?${new URLSearchParams({ name: file.name, language })}`);
    request.upload.onprogress = ({ loaded, total }) => say("upload-status", t("uploading")(file.name, Math.round(loaded / total * 100)));
    request.onload = () => {
      const body = JSON.parse(request.responseText || "{}");
      if (request.status < 300) return resolve(body);
      const detail = body.detail ?? body;
      reject(new Error((locale === "es" && detail.details?.message_es) || detail.message || t("failed")));
    };
    request.onerror = () => reject(new Error(t("serviceDown")));
    request.send(file);
  });
}

async function uploadAll(files) {
  const made = [];
  try {
    for (const file of files) made.push(await upload(file, el("upload-language").value));
    say("upload-status", made.length ? t("uploaded")(made.length) : "");
  } catch (error) {
    say("upload-status", error.message, true);
  }
  el("upload").value = "";
  await loadLibrary();
  if (files.length === 1 && made.length === 1) location.hash = `#/t/${made[0].id}`;
}

/* --------------------------------------------------------------- review -- */

const review = { data: null, player: null, timer: null, until: null, sound: null };
const wave = new Wave(el("wave"), seconds => { if (!review.player) return; review.until = null; review.player.currentTime = seconds; });
const base = () => `/api/transcripts/${review.data.id}`;

/** ``mine`` is the phrase somebody was writing: when the transcript changed meanwhile it goes in anyway if that phrase is still the one it was. */
async function act(path, method, body, message, mine = null) {
  try {
    const result = await call(base() + path, method, body);
    if (result.segments) showReview(result);
    say("review-status", typeof message === "function" ? message(result) : message ?? "");
    return result;
  } catch (error) {
    if (error.code === "revision_conflict" && mine) {
      const now = await call(base(), "GET").catch(() => null);
      const theirs = now?.segments.find(item => item.key === mine.key);
      if (theirs) {
        const again = () => act(path, method, { ...body, revision: review.data.revision }, message, { key: mine.key, was: review.data.segments.find(item => item.key === mine.key)?.text });
        showReview(now);
        if (theirs.text === mine.was) return again();
        const use = node("button", { type: "button", textContent: t("use"), onclick: again });
        el("review-status").replaceChildren(`${error.message} «${body.text}» `, use);
        return null;
      }
    }
    say("review-status", error.message, true);
    if (error.code === "revision_conflict") openReview(review.data.id);
    return null;
  }
}

async function openReview(id, target) {
  clearTimeout(review.timer);
  try {
    const data = await call(`/api/transcripts/${id}`, "GET");
    if (view !== "t") return;
    if (review.data?.id !== id) {
      review.player = review.sound = null;
      el("player").replaceChildren();
      say("review-status", "");
    }
    showReview(data);
    if (target) {
      const phrase = data.segments.find(item => item.key === target.phrase)
        ?? data.segments.findLast(item => target.at !== null && item.start_ms <= target.at);
      const row = phrase && el("phrases").querySelector(`[data-key="${CSS.escape(phrase.key)}"]`);
      row?.scrollIntoView({ block: "center" });
      row?.classList.add("current");
      if (phrase && review.player) review.player.currentTime = phrase.start_ms / 1000;
    }
    if (["queued", "running"].includes(data.status)) review.timer = setTimeout(() => openReview(id), 1500);
  } catch (error) {
    el("review-tools").hidden = true;
    el("phrases").replaceChildren();
    el("review-error").hidden = false;
    el("review-error").querySelector("p").textContent = error.message;
    el("review-retry").hidden = true;
  }
}

function playPhrase(item) {
  if (!review.player) return;
  review.until = item.end_ms / 1000;
  review.player.currentTime = item.start_ms / 1000;
  review.player.play().catch(() => {});
}

function mountPlayer(data) {
  if (!data.media || review.player) return;
  const kind = data.media.mime.startsWith("video/") ? "video" : "audio";
  const player = review.player = node(kind, { controls: true, preload: "metadata", src: base() + "/media" });
  player.ontimeupdate = () => {
    const ms = player.currentTime * 1000;
    if (review.until !== null && player.currentTime >= review.until + 0.1) {
      review.until = null;
      player.pause();
    }
    let current = null;
    for (const item of review.data.segments) if (item.start_ms <= ms + 20) current = item.key;
    for (const row of el("phrases").children) row.classList.toggle("current", row.dataset.key === current);
    wave.move(player.currentTime);
  };
  player.onseeking = () => { if (Math.abs(player.currentTime - (review.until ?? -1)) > 30) review.until = null; };
  player.defaultPlaybackRate = player.playbackRate = Number(el("review-rate").value) || 1;
  el("player").replaceChildren(player);
}

/** The sound of the recording with a track for each voice: pressing it goes there. */
async function drawWave(data) {
  el("wave-part").hidden = !data.media || !data.duration_ms;
  if (el("wave-part").hidden) return;
  wave.show(review.sound, data.segments, data.duration_ms / 1000);
  if (review.sound) return;
  const sound = await call(`${base()}/shape`, "GET").catch(() => null);
  if (!sound || review.data?.id !== data.id) return;
  review.sound = sound;
  wave.show(sound, review.data.segments, review.data.duration_ms / 1000);
}

function stepPhrase(by) {
  if (!review.player) return;
  const items = review.data.segments, ms = review.player.currentTime * 1000;
  const item = items[Math.min(items.length - 1, Math.max(0, items.findLastIndex(item => item.start_ms <= ms + 20) + by))];
  if (item) { review.until = null; review.player.currentTime = item.start_ms / 1000; }
}

function caretWord(box) {
  const selection = getSelection();
  if (!selection.rangeCount || !box.contains(selection.anchorNode)) return review.caret?.key === box.dataset.key ? review.caret.word : 0;
  const range = selection.getRangeAt(0).cloneRange();
  range.selectNodeContents(box);
  range.setEnd(selection.anchorNode, selection.anchorOffset);
  return range.toString().trim().split(/\s+/).filter(Boolean).length;
}

function phraseRow(item) {
  const revision = () => review.data.revision;
  const path = `/segments/${encodeURIComponent(item.key)}`;
  const time = node("button", { type: "button", className: "time", textContent: clock(item.start_ms), title: t("play")(clock(item.start_ms)), disabled: !review.data.media });
  time.setAttribute("aria-label", t("play")(clock(item.start_ms)));
  time.onclick = () => playPhrase(item);
  const speaker = node("input", { className: "speaker", value: item.speaker ?? "", placeholder: t("speaker"), maxLength: 80 });
  speaker.setAttribute("aria-label", t("speaker"));
  speaker.setAttribute("list", "speakers");
  speaker.onchange = () => act(path, "PATCH", { speaker: speaker.value, revision: revision() });
  const text = node("div", { className: "text", textContent: item.text, contentEditable: "plaintext-only", spellcheck: true, lang: item.language || "" });
  text.dataset.key = item.key;
  text.setAttribute("role", "textbox");
  text.setAttribute("aria-label", t("phraseText"));
  const save = () => {
    const value = text.textContent.replace(/\s+/g, " ").trim();
    if (value !== item.text) act(path, "PATCH", { text: value, revision: revision() }, undefined, { key: item.key, was: item.text });
  };
  text.onkeydown = event => {
    if (event.key === "Enter") { event.preventDefault(); text.blur(); }
    if (event.key === "Escape") { text.textContent = item.text; text.blur(); }
  };
  text.onkeyup = text.onmouseup = () => { review.caret = { key: item.key, word: caretWord(text) }; };
  text.onblur = save;
  const said = node("div", { className: "said" }, speaker, text);
  const recognise = async language => {
    const line = node("p", { className: "proposal", textContent: t("recognising") });
    said.querySelector(".proposal")?.remove();
    said.append(line);
    try {
      const answer = await call(base() + path + "/recognise", "POST", language ? { language } : {});
      const use = node("button", { type: "button", textContent: t("use"), disabled: !answer.text });
      use.onclick = () => act(path, "PATCH", { text: answer.text, language: answer.language, revision: revision() });
      const dismiss = node("button", { type: "button", textContent: t("dismiss") });
      dismiss.onclick = () => line.remove();
      line.replaceChildren(node("span", { textContent: t("proposal")(answer.text) }), use, dismiss);
    } catch (error) {
      line.textContent = error.message;
    }
  };
  const more = node("details", { className: "more" });
  const entry = (label, run, disabled = false) => {
    const button = node("button", { type: "button", textContent: label, disabled });
    button.onclick = () => { more.open = false; run(); };
    return button;
  };
  const summary = node("summary", { textContent: "⋯" });
  summary.setAttribute("aria-label", t("more"));
  const last = review.data.segments.at(-1)?.key === item.key;
  more.append(summary, node("div", { className: "menu" },
    entry(t("again"), () => recognise(), !review.data.media),
    entry(t(locale === "es" ? "againEn" : "againEs"), () => recognise(locale === "es" ? "en" : "es"), !review.data.media),
    entry(t("merge"), () => act(path + "/merge", "POST", { revision: revision() }), last),
    entry(t("split"), () => {
      const word = review.caret?.key === item.key ? review.caret.word : 0;
      if (!word || word >= item.text.split(" ").length) return say("review-status", t("splitHelp"), true);
      act(path + "/split", "POST", { word, revision: revision() });
    }),
    entry(t("drop"), () => act(`${path}?revision=${revision()}`, "DELETE"))));
  const row = node("li", { className: "phrase" }, time, said, more);
  row.dataset.key = item.key;
  return row;
}

function showReview(data) {
  const typing = document.activeElement?.closest?.("#phrases, #review-title");
  const active = ["queued", "running"].includes(data.status);
  review.data = data;
  el("review-title").value = document.activeElement === el("review-title") ? el("review-title").value : data.title;
  el("review-meta").textContent = [
    t("source")[data.source], data.duration_ms ? clock(data.duration_ms) : null, data.language, t("fragments")(data.segments_count), active ? null : data.media?.name,
  ].filter(Boolean).join(" · ");
  el("review-progress").hidden = !active;
  el("review-progress").querySelector("progress").value = data.progress;
  el("review-progress").querySelector("span").textContent = `${t(data.status)} · ${Math.round(data.progress * 100)} %`;
  el("review-error").hidden = !["error", "cancelled"].includes(data.status);
  el("review-error").querySelector("p").textContent = [t(data.status), (locale === "es" && data.error?.message_es) || data.error?.message].filter(Boolean).join(". ");
  el("review-retry").hidden = !data.media;
  el("review-document").hidden = !data.document;
  el("review-document-text").textContent = data.document;
  el("review-tools").hidden = active && !data.segments.length;
  el("review-undo").disabled = !data.can_undo || active;
  for (const id of ["replace-form", "send-form"]) el(id).hidden = active || !data.segments.length;
  mountPlayer(data);
  if (!active) drawWave(data); else el("wave-part").hidden = true;
  el("review-export").querySelector("[value=media]").hidden = !data.media;
  el("sends").replaceChildren(...data.sends.map(sent => {
    const uri = sent.receipt.result?.uri;
    const when = new Date(sent.created_at).toLocaleString(locale === "es" ? "es-ES" : "en-GB", { dateStyle: "short", timeStyle: "short" });
    const link = node("button", { type: "button", textContent: t("open") });
    link.onclick = () => openUri(uri);
    return node("li", {}, `${t("sentTo")[sent.app] ?? sent.app} · ${when} `, uri ? link : null);
  }));
  el("phrases-empty").hidden = active || data.segments.length > 0 || Boolean(data.document);
  if (typing && active) return;
  const names = node("datalist", { id: "speakers" }, ...[...new Set(data.segments.map(item => item.speaker).filter(Boolean))].map(value => node("option", { value })));
  el("speakers")?.remove();
  el("review-tools").append(names);
  el("phrases").replaceChildren(...data.segments.map(phraseRow));
  showExtras(data, active);
}

/** Who speaks, what an agent proposes and where this transcript can be taken. */
function showExtras(data, active) {
  const again = () => openReview(data.id);
  if (active) { el("speakers-box").hidden = el("changes").hidden = true; el("review-take").closest("label").hidden = true; return; }
  if (data.uri) Object.assign(document.querySelector("#review-title").dataset, { hoardThing: data.uri, hoardType: "text", hoardTitle: data.title, hoardDrag: "off" });
  showSpeakers(data, again);
  showChanges(data, again);
  fillPlaces("review-take", { uri: data.uri, thing: async () => ({ uri: data.uri, title: data.title }), status: "review-status", made: "review-made" });
}

async function openUri(uri) {
  const answer = await call("/api/transcripts/open", "POST", { uri }).catch(() => null);
  if (!answer?.ok) say("review-status", t("openFailed"), true);
}

async function loadProjects() {
  const { items } = await api("/api/transcripts/projects").catch(() => ({ items: [] }));
  const chosen = el("send-project").value;
  el("send-project").replaceChildren(node("option", { value: "", textContent: t("noProject") }), ...items.map(item => node("option", { value: item.id, textContent: item.name })));
  el("send-project").value = items.some(item => item.id === chosen) ? chosen : "";
}

/* ----------------------------------------------------------- navigation -- */

let view = null;
function route() {
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  const [name, id] = path.split("/");
  view = name === "t" && id ? "t" : name === "transcripciones" || name === "escuchar" ? name : "dictar";
  clearTimeout(review.timer);
  for (const section of ["dictar", "transcripciones", "t", "escuchar"]) el("view-" + section).hidden = section !== view;
  for (const link of document.querySelectorAll("[data-view]")) {
    const current = link.dataset.view === (view === "t" ? "transcripciones" : view);
    current ? link.setAttribute("aria-current", "page") : link.removeAttribute("aria-current");
  }
  if (view !== "t") review.player?.pause();
  if (view === "dictar") loadRecent();
  if (view !== "escuchar") leaveListen();
  if (view === "escuchar") {
    const target = new URLSearchParams(query);
    showListen(id ?? null, target.has("at") ? Number(target.get("at")) : null, target.get("personaje"));
  }
  if (view === "transcripciones") loadLibrary();
  if (view === "t") {
    const target = new URLSearchParams(query);
    openReview(id, target.size ? { phrase: target.get("phrase"), at: target.has("at") ? Number(target.get("at")) : null } : null);
    loadProjects();
  }
}

function showService(health) {
  const states = new Set(["unavailable", "error", "disabled", "no_hub"]);
  const speech = health?.stt;
  const message = health === null ? t("serviceDown")
    : health && health.transcription !== "family" && states.has(speech?.state) ? [t("speechDown"), locale === "es" ? speech.message_es : speech.message].filter(Boolean).join(" ") : "";
  el("service").hidden = !message;
  el("service").textContent = message;
}

function renderLocale() {
  document.documentElement.lang = locale === "es" ? "es-ES" : "en";
  for (const item of document.querySelectorAll("[data-copy]")) item.textContent = t(item.dataset.copy);
  for (const item of document.querySelectorAll("[data-aria]")) item.setAttribute("aria-label", t(item.dataset.aria));
  el("orders").replaceChildren(...t("ordersList").flatMap(([order, result]) => [node("dt", { textContent: order }), node("dd", { textContent: result })]));
  el("language").textContent = t("switchLabel");
  el("language").lang = locale === "es" ? "en" : "es-ES";
  el("try").href = "/probar?lang=" + locale;
  el("note-text").placeholder = t("placeholder");
  el("library-search").placeholder = t("search");
  renderListen();
  renderSettings();
  renderNote();
}

el("language").onclick = () => {
  locale = locale === "es" ? "en" : "es";
  localStorage.setItem("boltagon.locale", locale);
  renderLocale();
  route();
};
el("mic").onclick = toggleMic;
el("note-copy").onclick = () => copyText(el("note-text").value.trim(), "note-status");
el("note-undo").onclick = () => { if (note.history.length) setNote(note.history.pop(), false); };
el("note-new").onclick = newNote;
el("note-style").onchange = convertNote;
let typed;
el("note-text").onbeforeinput = () => {
  // One undo step per burst of typing.
  if (!typed) note.history.push(el("note-text").value);
  clearTimeout(typed);
  typed = setTimeout(() => { typed = null; if (note.id) saveNote(); }, 1500);
};
el("note-text").oninput = renderNote;
for (const id of ["note-language", "vocabulary", "auto-copy", "commands", "keep", "pause"]) el(id).addEventListener("change", saveSettings);
el("pause").addEventListener("input", () => { el("pause-value").textContent = `${(Number(el("pause").value) / 1000).toLocaleString(locale)} s`; });
document.addEventListener("keydown", event => {
  if (event.code !== "Space" || !event.ctrlKey || event.repeat || view !== "dictar") return;
  event.preventDefault();
  toggleMic();
});
// R plays or stops the recording of the transcript on show.
document.addEventListener("keydown", event => {
  if (event.key.toLowerCase() !== "r" || view !== "t" || !review.player || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.target.closest("input, textarea, select, audio, video, [contenteditable]")) return;
  event.preventDefault();
  if (review.player.paused) review.player.play().catch(() => {}); else review.player.pause();
});
addEventListener("beforeunload", event => { if (note.live) event.preventDefault(); });

let searchTimer;
el("library-search").oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadLibrary, 250); };
el("upload").onchange = () => uploadAll([...el("upload").files]);
for (const type of ["dragenter", "dragover"]) el("drop").addEventListener(type, event => { event.preventDefault(); el("drop").classList.add("over"); });
for (const type of ["dragleave", "drop"]) el("drop").addEventListener(type, () => el("drop").classList.remove("over"));
el("drop").addEventListener("drop", event => { event.preventDefault(); uploadAll([...event.dataTransfer.files]); });
// A recording let go anywhere on the transcripts, or on one of them, is added too.
for (const zone of [el("view-transcripciones"), el("view-t")]) {
  const files = event => event.dataTransfer.types.includes("Files");
  zone.addEventListener("dragover", event => { if (files(event)) { event.preventDefault(); zone.classList.add("drop-files"); } });
  zone.addEventListener("dragleave", event => { if (!zone.contains(event.relatedTarget)) zone.classList.remove("drop-files"); });
  zone.addEventListener("drop", event => {
    zone.classList.remove("drop-files");
    if (event.defaultPrevented || !files(event)) return;          // the box above has already taken them
    event.preventDefault();
    if (zone.id === "view-t") location.hash = "#/transcripciones";
    uploadAll([...event.dataTransfer.files]);
  });
}

el("wave-back").onclick = () => stepPhrase(-1);
el("wave-next").onclick = () => stepPhrase(1);
el("review-rate").value = localStorage.getItem("boltagon.reviewRate") ?? "1";
el("review-rate").onchange = () => {
  localStorage.setItem("boltagon.reviewRate", el("review-rate").value);
  if (review.player) review.player.defaultPlaybackRate = review.player.playbackRate = Number(el("review-rate").value);
};
el("review-title").onchange = () => act("", "PATCH", { title: el("review-title").value });
el("review-copy").onclick = () => copyText(review.data.document || review.data.text, "review-status");
el("review-undo").onclick = () => act("/undo", "POST", {});
el("review-cancel").onclick = () => act("/cancel", "POST", {});
el("review-retry").onclick = async () => { const id = review.data.id; await act("/retry", "POST", {}); openReview(id); };
el("review-export").onchange = () => {
  const format = el("review-export").value;
  el("review-export").value = "";
  if (format === "media") node("a", { href: base() + "/media", download: review.data.media.name ?? "" }).click();
  else if (format) node("a", { href: `${base()}/export?format=${format}`, download: "" }).click();
};
el("review-delete").onclick = async () => {
  const { id } = review.data;
  if (!await act("", "DELETE")) return;
  location.hash = "#/transcripciones";
  const restore = node("button", { type: "button", textContent: t("restore") });
  restore.onclick = async () => { await call(`/api/transcripts/${id}/restore`, "POST", {}); location.hash = `#/t/${id}`; };
  el("upload-status").replaceChildren(t("removed") + " ", restore);
};
el("replace-form").onsubmit = event => {
  event.preventDefault();
  act("/replace", "POST", { find: el("replace-find").value.trim(), replacement: el("replace-by").value.trim(), revision: review.data.revision },
    result => t("replaced")(result.replaced));
};
el("send-form").onsubmit = async event => {
  event.preventDefault();
  el("send").disabled = true;
  say("review-status", t("sending"));
  await act("/send", "POST", { target: el("send-target").value, project_id: el("send-project").value || null }, t("sent"));
  el("send").disabled = false;
};
document.addEventListener("click", event => {
  for (const menu of document.querySelectorAll(".phrase .more[open]")) if (!menu.contains(event.target)) menu.open = false;
});
addEventListener("hashchange", route);

mountListen();
el("note-text").value = draft.read("note");
renderLocale();
route();
api("/api/dictation/preferences").then(value => { settings = value; renderSettings(); }, () => {});
client.health({ signal: AbortSignal.timeout(6000) }).then(health => {
  el("app-name").textContent = document.title = health.name;
  showService(health);
}, () => showService(null));

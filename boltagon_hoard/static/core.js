import { DictationClient } from "/boltagon-client.js";

export const copy = {
  es: {
    keepChange: "Conservar", discardChange: "Descartar", keepAll: "Conservar todo", discardAll: "Descartar todo", previousChange: "Cambio anterior", nextChange: "Cambio siguiente",
    proposedBy: who => `Propuesta de ${who}.`, anAgent: "un agente", changesLeft: (left, total) => left === 1 ? `Queda 1 cambio de ${total}` : `Quedan ${left} cambios de ${total}`,
    changesDone: total => total === 1 ? "El cambio está decidido" : `Los ${total} cambios están decididos`,
    listen: "Escuchar", pause: "Pausa", pasteText: "Pega un texto para escucharlo", searchReadings: "Buscar en las lecturas", noReadings: "Todavía no hay lecturas.",
    noReadingMatches: "Ninguna lectura contiene eso.", readIt: "Leer", chooseDocument: "Elegir documento", documentHelp: "O suelta un PDF, DOCX, EPUB, HTML o Markdown.",
    voice: "Voz", femaleVoice: "De mujer", maleVoice: "De hombre", neutralVoice: "Neutras", speed: "Velocidad", chapters: "Capítulos", editText: "Editar texto",
    saveText: "Guardar", openSource: "Abrir el original", previousPhrase: "Frase anterior", nextPhrase: "Frase siguiente", position: "Posición", newReading: "Nueva",
    preparing: (done, total) => total ? `Preparando ${done} de ${total}` : "Preparando", heard: "Escuchada", left: time => `Quedan ${time}`,
    readingError: "No se ha podido leer", readingCancelled: "La lectura se ha cancelado.", readingRemoved: "Lectura borrada.", again: "Reintentar",
    sections: "Secciones", dictate: "Dictar", transcripts: "Transcripciones", tryLabel: "Probar", switchLabel: "English", language: "Idioma",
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
    proposal: text => `Propuesta: ${text || "sin voz"}`, use: "Usar", dismiss: "Descartar", splitHelp: "Coloca el cursor dentro de la frase, entre dos palabras.",
    serviceDown: "El servicio no responde. Ábrelo desde Hoard Hub.", speechDown: "La transcripción no está disponible ahora.", fragments: count => count === 1 ? "1 frase" : `${count} frases`,
    source: { dictation: "Dictado", upload: "Grabación", family: "De otra aplicación", agent: "De tu agente" }, failed: "No se ha podido completar.",
  },
  en: {
    keepChange: "Keep", discardChange: "Discard", keepAll: "Keep all", discardAll: "Discard all", previousChange: "Previous change", nextChange: "Next change",
    proposedBy: who => `Proposed by ${who}.`, anAgent: "an agent", changesLeft: (left, total) => `${left} of ${total} changes left`,
    changesDone: total => total === 1 ? "The change is decided" : `All ${total} changes are decided`,
    listen: "Listen", pause: "Pause", pasteText: "Paste a text to listen to it", searchReadings: "Search the readings", noReadings: "There are no readings yet.",
    noReadingMatches: "No reading contains that.", readIt: "Read", chooseDocument: "Choose a document", documentHelp: "Or drop a PDF, DOCX, EPUB, HTML or Markdown file.",
    voice: "Voice", femaleVoice: "Female", maleVoice: "Male", neutralVoice: "Neutral", speed: "Speed", chapters: "Chapters", editText: "Edit text",
    saveText: "Save", openSource: "Open the original", previousPhrase: "Previous phrase", nextPhrase: "Next phrase", position: "Position", newReading: "New",
    preparing: (done, total) => total ? `Preparing ${done} of ${total}` : "Preparing", heard: "Heard", left: time => `${time} left`,
    readingError: "It could not be read", readingCancelled: "The reading was cancelled.", readingRemoved: "Reading deleted.", again: "Try again",
    sections: "Sections", dictate: "Dictate", transcripts: "Transcripts", tryLabel: "Try it", switchLabel: "Castellano", language: "Language",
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
    proposal: text => `Proposal: ${text || "no speech"}`, use: "Use it", dismiss: "Dismiss", splitHelp: "Place the cursor inside the phrase, between two words.",
    serviceDown: "The service is not responding. Open it from Hoard Hub.", speechDown: "Transcription is unavailable right now.", fragments: count => count === 1 ? "1 phrase" : `${count} phrases`,
    source: { dictation: "Dictation", upload: "Recording", family: "From another app", agent: "From your agent" }, failed: "It could not be completed.",
  },
};

export const el = id => document.getElementById(id);
export const client = new DictationClient();
const preferred = new URLSearchParams(location.search).get("lang") || localStorage.getItem("boltagon.locale");
export let locale = Object.hasOwn(copy, preferred) ? preferred : navigator.language.startsWith("es") ? "es" : "en";
export const t = key => copy[locale][key] ?? key;
export const api = (path, method = "GET", body, signal) => client.request(path, method, body, signal);

export async function call(path, method, body) {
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

export function clock(ms) {
  const total = Math.floor(ms / 1000);
  const [h, m, s] = [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60];
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(s).padStart(2, "0")}`;
}

export function node(tag, props = {}, ...children) {
  const item = Object.assign(document.createElement(tag), props);
  item.append(...children.filter(child => child !== null && child !== undefined));
  return item;
}

export function say(id, text, error = false) {
  el(id).textContent = text;
  el(id).dataset.error = String(error);
}

export async function copyText(text, status) {
  try {
    await navigator.clipboard.writeText(text);
    say(status, t("copied"));
  } catch {
    say(status, t("copyFailed"), true);
  }
}

/** Which page is open: "dictar", "transcripciones", "t" or "escuchar". */
export const state = { view: null };

export function setLocale(value) {
  locale = value;
  localStorage.setItem("boltagon.locale", value);
}

/** Send a file as the body of the request, telling how much is left. */
export function sendFile(url, file, onProgress) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", url);
    request.upload.onprogress = ({ loaded, total }) => onProgress?.(loaded / total);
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

export function showService(health) {
  const states = new Set(["unavailable", "error", "disabled", "no_hub"]);
  const speech = health?.stt;
  const message = health === null ? t("serviceDown")
    : health && health.transcription !== "family" && states.has(speech?.state) ? [t("speechDown"), locale === "es" ? speech.message_es : speech.message].filter(Boolean).join(" ") : "";
  el("service").hidden = !message;
  el("service").textContent = message;
}

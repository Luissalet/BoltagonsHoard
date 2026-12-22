import { DictationClient } from "/boltagon-client.js";

export const copy = {
  es: {
    keepChange: "Conservar", discardChange: "Descartar", keepAll: "Conservar todo", discardAll: "Descartar todo", previousChange: "Cambio anterior", nextChange: "Cambio siguiente",
    proposedBy: who => `Propuesta de ${who}.`, anAgent: "un agente", changesLeft: (left, total) => left === 1 ? `Queda 1 cambio de ${total}` : `Quedan ${left} cambios de ${total}`,
    changesDone: total => total === 1 ? "El cambio está decidido" : `Los ${total} cambios están decididos`,
    voiceSample: "No me mires así. La carta la trajo el cartero esta mañana, y yo no la he abierto.", listen: "Escuchar", pause: "Pausa", pasteText: "Pega aquí un texto o la dirección de una página, o suelta un PDF, DOCX, EPUB, HTML o Markdown", searchReadings: "Buscar en las lecturas", noReadings: "Todavía no hay lecturas",
    noReadingMatches: "Ninguna lectura contiene eso", readIt: "Leer", chooseDocument: "Elegir documento", documentHelp: "O suelta un PDF, DOCX, EPUB, HTML o Markdown.",
    characters: "Personajes", pickCharacter: "Elegir", catalogue: "Catálogo", yearsOld: age => `${age} años`, voiceRemoved: name => `Voz de ${name} eliminada`,
    voice: "Voz", femaleVoice: "De mujer", maleVoice: "De hombre", neutralVoice: "Neutras", speed: "Velocidad", chapters: "Capítulos", editText: "Editar texto",
    saveText: "Guardar", openSource: "Abrir el original", previousPhrase: "Frase anterior", nextPhrase: "Frase siguiente", position: "Posición", newReading: "Lectura nueva",
    preparing: (done, total) => total ? `Preparando ${done} de ${total}` : "Preparando", heard: "Escuchada", left: time => `Quedan ${time}`,
    readingError: "No se ha podido leer", readingCancelled: "Lectura cancelada", readingRemoved: "Lectura eliminada", tryAgain: "Reintentar",
    sections: "Secciones", dictate: "Dictar", transcripts: "Transcripciones", tryLabel: "Probar", switchLabel: "English", language: "Idioma",
    spanish: "Castellano", english: "Inglés", detect: "Detectar", noteText: "Texto de la nota", placeholder: "Dicta o escribe",
    idle: "Listo", listening: "Escuchando", finishing: "Terminando la última frase", opening: "Abriendo el micrófono",
    help: "Ctrl espacio empieza y termina", helpOn: "Ctrl espacio para terminar", micStart: "Dictar", micStop: "Terminar",
    copy: "Copiar", copied: "Copiado", copyFailed: "El navegador no ha dejado copiar. Usa el botón Copiar.", undo: "Deshacer", turnInto: "Convertir en…",
    styleClean: "Texto pulido", styleMessage: "Mensaje", styleEmail: "Correo", styleList: "Lista de tareas", styleBrief: "Resumen",
    converting: "Escribiendo", converted: "Convertido", newNote: "Nota nueva", openPhrases: "Ver frases y audio",
    preferences: "Ajustes del dictado", vocabulary: "Nombres y términos", phrasePause: "Pausa entre frases",
    autoCopy: "Copiar al terminar", commands: "Entender órdenes", keep: "Guardar con su audio",
    recent: "Recientes", noRecent: "Todavía no hay dictados", saved: "Guardado", micDenied: "El navegador no tiene permiso para usar el micrófono.",
    micMissing: "No se encuentra ningún micrófono.", micLost: "El micrófono se ha desconectado.", missed: "Una frase no se ha podido transcribir. Está en el audio guardado.",
    edit_target_missing: "Ese texto no está en la nota.", edit_target_ambiguous: "Ese texto aparece más de una vez. Cámbialo a mano.", edit_history_missing: "No hay nada que deshacer.",
    edit_sentence_delete_disabled: "El borrado de frases está desactivado.", edited: "Cambiado",
    search: "Buscar en lo dicho", dropTitle: "Suelta aquí una grabación", dropHelp: "Audio o vídeo, también de varias horas. Se transcribe en este equipo.", chooseFiles: "Elegir archivos",
    uploading: (name, share) => `Subiendo ${name}, ${share} %`, uploaded: count => count === 1 ? "1 grabación en cola" : `${count} grabaciones en cola`,
    noTranscripts: "Todavía no hay transcripciones", noMatches: "Nadie ha dicho eso", back: "Volver", titleLabel: "Título", cancel: "Cancelar",
    retry: "Volver a transcribir", finalText: "Texto final", copyText: "Copiar texto", download: "Descargar", srt: "Subtítulos SRT", vtt: "Subtítulos WebVTT", txt: "Texto",
    json: "Frases con tiempos (JSON)", remove: "Eliminar", removed: "Transcripción eliminada", restore: "Recuperar", replaceFind: "Donde pone", replaceBy: "Poner",
    replaceAll: "Cambiar en toda la transcripción", replaced: count => count === 1 ? "1 cambio" : `${count} cambios`, sendTo: "Enviar", sendMinutes: "Acta de reunión, Talos",
    sendAtlas: "Archivos del proyecto, Atlas", project: "Proyecto", noProject: "Sin proyecto", send: "Enviar", sending: "Enviando", sent: "Enviado",
    sentTo: { talos: "Acta en Talos", atlas: "Archivo en Atlas" }, open: "Abrir", openFailed: "No se ha podido abrir desde el Hub.", noPhrases: "No se ha reconocido ninguna frase",
    queued: "En cola", running: "Transcribiendo", done: "Lista", error: "No se ha podido transcribir", cancelled: "Cancelada", speaker: "Hablante",
    phraseText: "Texto de la frase", play: time => `Escuchar desde ${time}`, more: "Acciones de la frase", merge: "Unir con la siguiente", split: "Separar en el cursor",
    drop: "Quitar esta frase", again: "Reconocer otra vez", againEs: "Reconocer en castellano", againEn: "Reconocer en inglés", recognising: "Escuchando otra vez",
    proposal: text => `Propuesta: ${text || "sin voz"}`, use: "Usar", dismiss: "Descartar", yours: text => `La tuya: «${text}».`, splitHelp: "Coloca el cursor dentro de la frase, entre dos palabras.",
    serviceDown: "El servicio no responde. Ábrelo desde Hoard Hub.", speechDown: "La transcripción no está disponible ahora.", fragments: count => count === 1 ? "1 frase" : `${count} frases`,
    source: { dictation: "Dictado", upload: "Grabación", family: "De otra aplicación", agent: "De tu agente" }, failed: "No se ha podido completar.", dropped: "Frase quitada", sound: "Audio",
    addRecording: "Añadir grabación",
    details: "Datos y ajustes",
    theme: "Tema claro u oscuro",
    takeTo: "Llevar a", takingTo: (what, app) => `Llevando a ${app}: ${what}`, takenTo: (what, app) => `Ya está en ${app}: ${what}`, takeWhere: "¿Adónde va esta nota?", leaveIt: "Dejarla aquí",
    nothingToTake: "Todavía no hay nada que llevar.", noHub: "Abre el Hub para llevarlo a otras aplicaciones.", convertTo: "Convertir en", madeFrom: "Ha salido de aquí", outOfDate: "Desactualizado", moreWays: count => `Ver ${count} más`,
    orders: "Órdenes que entiende",
    ordersList: [["«Cambia martes por jueves»", "Corrige lo ya dictado"], ["«Borra eso»", "Quita la última frase"], ["«Pon Rivas en mayúsculas»", "Cambia solo esa palabra"], ["«Nueva línea», «punto y aparte»", "Coloca el texto"], ["«Apúntalo como tarea», «mándalo a Kafka»", "Termina la nota y la lleva a esa aplicación"]],
    replaceDo: "Cambiar",
    destination: "A",
    whoSpeaks: "Quién habla",
    volume: "Volumen",
    kind: "Qué es",
    length: "Duración",
    when: "Fecha",
    file: "Archivo",
    phrases: "Frases",
    unnamed: "Sin nombre",
    nameVoice: "Poner nombre",
    voicesApart: "Separar voces", voicesWorking: share => `Separando voces, ${share} %`, voicesDone: "Voces separadas", voiceIs: voice => `¿${voice} es `, yes: "Sí", no: "No", voiceLabel: "Voz",
    voicesFetch: "Bajar el modelo que separa voces, 96 MB", voicesFetching: share => `Bajando el modelo, ${share} %`, knownVoices: "Voces conocidas", forgetVoice: "Olvidar", forgetVoiceNow: "Olvidar para siempre", voiceForgotten: name => `Ya no reconoce a ${name}`,
    from_: "Viene de",
    toHear: "Para escuchar", otherReadings: "Otras lecturas", howLong: "Cuánto tiempo tienes", wholeList: "Toda la lista", whatFits: time => `Lo que quepa en ${time}`,
    fitsIn: (n, time, all) => `${n === 1 ? "1 cosa" : `${n} cosas`}, ${time} de ${all}.`, nothingFits: "Nada de la lista cabe en ese tiempo.",
    readyAt: (n, when) => n === 1 ? `Falta 1 por preparar, lista a las ${when}.` : `Faltan ${n} por preparar, listas a las ${when}.`, whenQuiet: n => n === 1 ? "Falta 1 por preparar. Espera a que la máquina esté libre." : `Faltan ${n} por preparar. Esperan a que la máquina esté libre.`,
    lateFor: n => n === 1 ? "1 no estará lista a tiempo." : `${n} no estarán listas a tiempo.`, noVoices: "Faltan las voces de lectura en esta máquina.",
    fromApps: "De tus apps", searchApps: "Un artículo, un capítulo, un documento…", nothingFound: "Nada con ese nombre", hubSilent: "El Hub no responde", goesIn: title => `Añadir a la lista: ${title}`, comesOut: title => `Quitar de la lista: ${title}`,
    keepList: "Tenerla sin conexión", keepingNow: (name, share) => `Guardando ${name}, ${share} %`, keptCount: (n, all, size) => n ? `Guardadas ${n} de ${all}, ${size}` : "Todavía no hay nada guardado", keptHere: "Guardada en este dispositivo", noSpace: "No queda sitio en este dispositivo.",
    preparation: "Cuándo se prepara", neededBy: "La necesito para", prepare: "Preparar", whenFree: "Con la máquina libre", atOnce: "En cuanto llegue", prepareNow: "Preparar ya", waitsForQuiet: "Se preparará cuando la máquina esté libre",
    rowActions: "Cambiar de sitio", moveFirst: "Poner la primera", moveUp: "Subir", moveDown: "Bajar", takeOut: "Quitar de la lista", putIn: "Añadir a la lista", takenOut: "Fuera de la lista", inTheList: n => n === 1 ? "En la lista para escuchar" : `${n} en la lista para escuchar`,
    seeSkipped: n => `Lo que no se lee, ${n}`, marks: "Marcado", marked: "Marcado", removeMark: "Quitar la marca", failedShort: "Ha fallado", lastPlace: "Por dónde vas", placeBy: (time, where) => `${time}, ${where === "phone" ? "en el móvil" : "en el PC"}`, savingPage: "Guardando la página",
    today: "Hoy",
    yesterday: "Ayer",
    countTranscripts: (n, time) => `${n === 1 ? "1 transcripción" : `${n} transcripciones`}, ${time}`,
    countReadings: (n, time) => `${n === 1 ? "1 lectura" : `${n} lecturas`}, ${time}`,
    words: n => n === 1 ? "1 palabra" : `${n} palabras`,
    speechReady: "Reconocimiento listo",
    speechWarming: "Reconocimiento cargando",
    speechOff: "Reconocimiento apagado",
    voicesReady: "Voces de lectura listas",
    voicesOff: "Voces de lectura sin instalar",
    of: (at, total) => `${at} de ${total}`,
    actListen: "Escuchar en voz alta",
    actDictate: "Empezar a dictar",
    actPlay: "Reproducir o parar",
    actUndo: "Deshacer el último cambio",
    actVoice: "Cambiar la voz",
  },
  en: {
    keepChange: "Keep", discardChange: "Discard", keepAll: "Keep all", discardAll: "Discard all", previousChange: "Previous change", nextChange: "Next change",
    proposedBy: who => `Proposed by ${who}.`, anAgent: "an agent", changesLeft: (left, total) => `${left} of ${total} changes left`,
    changesDone: total => total === 1 ? "The change is decided" : `All ${total} changes are decided`,
    voiceSample: "Do not look at me like that. The postman brought the letter this morning, and I have not opened it.", listen: "Listen", pause: "Pause", pasteText: "Paste a text or the address of a page here, or drop a PDF, DOCX, EPUB, HTML or Markdown file", searchReadings: "Search the readings", noReadings: "No readings yet",
    noReadingMatches: "No reading contains that", readIt: "Read", chooseDocument: "Choose a document", documentHelp: "Or drop a PDF, DOCX, EPUB, HTML or Markdown file.",
    characters: "Characters", pickCharacter: "Choose", catalogue: "Catalogue", yearsOld: age => `${age} years old`, voiceRemoved: name => `Voice of ${name} deleted`,
    voice: "Voice", femaleVoice: "Female", maleVoice: "Male", neutralVoice: "Neutral", speed: "Speed", chapters: "Chapters", editText: "Edit text",
    saveText: "Save", openSource: "Open the original", previousPhrase: "Previous phrase", nextPhrase: "Next phrase", position: "Position", newReading: "New reading",
    preparing: (done, total) => total ? `Preparing ${done} of ${total}` : "Preparing", heard: "Heard", left: time => `${time} left`,
    readingError: "It could not be read", readingCancelled: "Reading cancelled", readingRemoved: "Reading deleted", tryAgain: "Retry",
    sections: "Sections", dictate: "Dictate", transcripts: "Transcripts", tryLabel: "Try it", switchLabel: "Castellano", language: "Language",
    spanish: "Spanish", english: "English", detect: "Detect", noteText: "Note text", placeholder: "Dictate or type",
    idle: "Ready", listening: "Listening", finishing: "Finishing the last phrase", opening: "Opening the microphone",
    help: "Ctrl space starts and finishes", helpOn: "Ctrl space to finish", micStart: "Dictate", micStop: "Finish",
    copy: "Copy", copied: "Copied", copyFailed: "The browser did not allow copying. Use the Copy button.", undo: "Undo", turnInto: "Turn into…",
    styleClean: "Polished text", styleMessage: "Message", styleEmail: "Email", styleList: "Task list", styleBrief: "Summary",
    converting: "Writing", converted: "Converted", newNote: "New note", openPhrases: "See phrases and audio",
    preferences: "Dictation settings", vocabulary: "Names and terms", phrasePause: "Pause between phrases",
    autoCopy: "Copy when finished", commands: "Follow orders", keep: "Keep with its audio",
    recent: "Recent", noRecent: "No dictations yet", saved: "Saved", micDenied: "The browser is not allowed to use the microphone.",
    micMissing: "No microphone was found.", micLost: "The microphone was disconnected.", missed: "One phrase could not be transcribed. It is in the saved audio.",
    edit_target_missing: "That text is not in the note.", edit_target_ambiguous: "That text appears more than once. Change it by hand.", edit_history_missing: "There is nothing to undo.",
    edit_sentence_delete_disabled: "Deleting sentences is turned off.", edited: "Changed",
    search: "Search what was said", dropTitle: "Drop a recording here", dropHelp: "Audio or video, even several hours long. It is transcribed on this computer.", chooseFiles: "Choose files",
    uploading: (name, share) => `Uploading ${name}, ${share}%`, uploaded: count => count === 1 ? "1 recording queued" : `${count} recordings queued`,
    noTranscripts: "No transcripts yet", noMatches: "Nobody said that", back: "Back", titleLabel: "Title", cancel: "Cancel",
    retry: "Transcribe again", finalText: "Final text", copyText: "Copy text", download: "Download", srt: "SRT subtitles", vtt: "WebVTT subtitles", txt: "Text",
    json: "Timed phrases (JSON)", remove: "Delete", removed: "Transcript deleted", restore: "Restore", replaceFind: "Where it says", replaceBy: "Put",
    replaceAll: "Change in the whole transcript", replaced: count => count === 1 ? "1 change" : `${count} changes`, sendTo: "Send", sendMinutes: "Meeting minutes, Talos",
    sendAtlas: "Project files, Atlas", project: "Project", noProject: "No project", send: "Send", sending: "Sending", sent: "Sent",
    sentTo: { talos: "Minutes in Talos", atlas: "File in Atlas" }, open: "Open", openFailed: "It could not be opened from the Hub.", noPhrases: "No phrases were recognised",
    queued: "Queued", running: "Transcribing", done: "Ready", error: "Could not be transcribed", cancelled: "Cancelled", speaker: "Speaker",
    phraseText: "Phrase text", play: time => `Listen from ${time}`, more: "Phrase actions", merge: "Join with the next one", split: "Split at the cursor",
    drop: "Remove this phrase", again: "Recognise again", againEs: "Recognise in Spanish", againEn: "Recognise in English", recognising: "Listening again",
    proposal: text => `Proposal: ${text || "no speech"}`, use: "Use it", dismiss: "Dismiss", yours: text => `Yours: “${text}”.`, splitHelp: "Place the cursor inside the phrase, between two words.",
    serviceDown: "The service is not responding. Open it from Hoard Hub.", speechDown: "Transcription is unavailable right now.", fragments: count => count === 1 ? "1 phrase" : `${count} phrases`,
    source: { dictation: "Dictation", upload: "Recording", family: "From another app", agent: "From your agent" }, failed: "It could not be completed.", dropped: "Phrase removed", sound: "Audio",
    addRecording: "Add recording",
    details: "Details and settings",
    theme: "Light or dark theme",
    takeTo: "Take to", takingTo: (what, app) => `Taking it to ${app}: ${what}`, takenTo: (what, app) => `Now in ${app}: ${what}`, takeWhere: "Where does this note go?", leaveIt: "Leave it here",
    nothingToTake: "There is nothing to take yet.", noHub: "Open the Hub to take it to other apps.", convertTo: "Turn into", madeFrom: "Made from this", outOfDate: "Out of date", moreWays: count => `Show ${count} more`,
    orders: "Orders it follows",
    ordersList: [["“Scratch that”", "Removes the last phrase"], ["“Undo that”", "Brings back what was there"], ["“New line”, “new paragraph”", "Places the text"], ["“Save it as a task”, “send it to Kafka”", "Finishes the note and takes it to that app"]],
    replaceDo: "Change",
    destination: "To",
    whoSpeaks: "Who speaks",
    volume: "Volume",
    kind: "What it is",
    length: "Length",
    when: "Date",
    file: "File",
    phrases: "Phrases",
    unnamed: "No name",
    nameVoice: "Add a name",
    voicesApart: "Tell voices apart", voicesWorking: share => `Telling voices apart, ${share} %`, voicesDone: "Voices told apart", voiceIs: voice => `Is ${voice} `, yes: "Yes", no: "No", voiceLabel: "Voice",
    voicesFetch: "Get the model that tells voices apart, 96 MB", voicesFetching: share => `Getting the model, ${share} %`, knownVoices: "Known voices", forgetVoice: "Forget", forgetVoiceNow: "Forget for good", voiceForgotten: name => `${name} is no longer recognised`,
    from_: "Comes from",
    toHear: "To listen to", otherReadings: "Other readings", howLong: "How long you have", wholeList: "The whole list", whatFits: time => `What fits in ${time}`,
    fitsIn: (n, time, all) => `${n === 1 ? "1 thing" : `${n} things`}, ${time} of ${all}.`, nothingFits: "Nothing on the list fits in that time.",
    readyAt: (n, when) => n === 1 ? `1 left to prepare, ready at ${when}.` : `${n} left to prepare, ready at ${when}.`, whenQuiet: n => n === 1 ? "1 left to prepare. It waits until the machine is free." : `${n} left to prepare. They wait until the machine is free.`,
    lateFor: n => n === 1 ? "1 will not be ready in time." : `${n} will not be ready in time.`, noVoices: "The reading voices are not installed on this machine.",
    fromApps: "From your apps", searchApps: "An article, a chapter, a document…", nothingFound: "Nothing by that name", hubSilent: "The Hub does not answer", goesIn: title => `Add to the list: ${title}`, comesOut: title => `Take off the list: ${title}`,
    keepList: "Have it offline", keepingNow: (name, share) => `Saving ${name}, ${share}%`, keptCount: (n, all, size) => n ? `${n} of ${all} saved, ${size}` : "Nothing saved yet", keptHere: "Saved on this device", noSpace: "There is no room left on this device.",
    preparation: "When it is prepared", neededBy: "I need it by", prepare: "Prepare", whenFree: "While the machine is free", atOnce: "As soon as it arrives", prepareNow: "Prepare now", waitsForQuiet: "It will be prepared when the machine is free",
    rowActions: "Move", moveFirst: "Put first", moveUp: "Move up", moveDown: "Move down", takeOut: "Take off the list", putIn: "Add to the list", takenOut: "Off the list", inTheList: n => n === 1 ? "On the list to listen to" : `${n} on the list to listen to`,
    seeSkipped: n => `What is not read, ${n}`, marks: "Marked", marked: "Marked", removeMark: "Remove the mark", failedShort: "Failed", lastPlace: "Where you are", placeBy: (time, where) => `${time}, on the ${where === "phone" ? "phone" : "PC"}`, savingPage: "Saving the page",
    today: "Today",
    yesterday: "Yesterday",
    countTranscripts: (n, time) => `${n === 1 ? "1 transcript" : `${n} transcripts`}, ${time}`,
    countReadings: (n, time) => `${n === 1 ? "1 reading" : `${n} readings`}, ${time}`,
    words: n => n === 1 ? "1 word" : `${n} words`,
    speechReady: "Recognition ready",
    speechWarming: "Recognition loading",
    speechOff: "Recognition off",
    voicesReady: "Reading voices ready",
    voicesOff: "Reading voices not installed",
    of: (at, total) => `${at} of ${total}`,
    actListen: "Listen to it read aloud",
    actDictate: "Start dictating",
    actPlay: "Play or pause",
    actUndo: "Undo the last change",
    actVoice: "Change the voice",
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

/** What is being written stays in this tab until it is used, also through a reload or a page the phone let go. */
export const draft = {
  read: name => { try { return JSON.parse(sessionStorage.getItem(`boltagon.draft.${name}`)); } catch { return null; } },
  keep(name, value) {
    try { value ? sessionStorage.setItem(`boltagon.draft.${name}`, JSON.stringify(value)) : sessionStorage.removeItem(`boltagon.draft.${name}`); } catch { /* a private window */ }
  },
};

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

/** Somebody can transcribe: another app of the family or the recogniser that runs on the processor. */
export const hears = health => health?.transcription === "family" || ["ready", "cold"].includes(health?.stt_processor?.state);

export function showService(health) {
  const states = new Set(["unavailable", "error", "disabled", "no_hub"]);
  const speech = health?.stt;
  const message = health === null ? t("serviceDown")
    : health && !hears(health) && states.has(speech?.state) ? [t("speechDown"), locale === "es" ? speech.message_es : speech.message].filter(Boolean).join(" ") : "";
  el("service").hidden = !message;
  el("service").textContent = message;
  el("service").dataset.about = health ? "speech" : "";       // nothing to say to somebody who has come to listen
}

/* ---- the family look ---- */

const ICONS = {
  micro: "M8 1.8a2 2 0 0 1 2 2v4a2 2 0 0 1-4 0v-4a2 2 0 0 1 2-2zM3.8 7.8a4.200 4.200 0 0 0 8.400 0M8 12v2.200", parar: "M4.500 4.500h7v7h-7z", play: "M5 3v10l8-5z", pausa: "M5.500 3v10M10.500 3v10",
  atras: "M12 3.500 6.500 8l5.500 4.500zM4 3.500v9", adelante: "M4 3.500 9.500 8 4 12.500zM12 3.500v9", mas: "M8 3v10M3 8h10", volver: "M10 3.500 5.500 8l4.500 4.500", deshacer: "M5.500 3 2.500 6l3 3M2.800 6H9a4 4 0 0 1 0 8H6",
  tema: "M8 2.500a5.500 5.500 0 1 0 0 11zM8 2.500a5.500 5.500 0 0 1 0 11", puntos: "M3.500 8h.1M8 8h.1M12.500 8h.1", audio: "M2 8h1.500M5 5v6M7.500 3v10M10 5.500v5M12.500 7v2M14 8h.1", copiar: "M5.500 5.500h8v8h-8zM10.500 5.500v-3h-8v8h3",
  transcripcion: "M2.500 4h3M7.500 4h6M2.500 8h3M7.500 8h6M2.500 12h3M7.500 12h4", mezclador: "M4 2.500v11M8 2.500v11M12 2.500v11M2.500 9.500h3M6.500 5.500h3M10.500 10.500h3", volumen: "M2.500 6v4h2.500l3.500 3V3L5 6zM11 6a3 3 0 0 1 0 4M12.800 4a6 6 0 0 1 0 8",
  bajar: "M8 2.500v7.500M4.800 7 8 10.200 11.200 7M3 13.200h10", quitar: "M4 4l8 8M12 4l-8 8",
  ajustes: "M2.500 4.500h11M2.500 11.500h11M6 2.800v3.400M10.500 9.800v3.400",
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "ic");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("aria-hidden", "true");
  svg.append(document.createElementNS("http://www.w3.org/2000/svg", "path"));
  svg.firstChild.setAttribute("d", ICONS[name]);
  return svg;
}

/** Put the icons and the texts of the page in the open language. */
export function dress(root = document) {
  for (const item of root.querySelectorAll("[data-ic]")) if (!item.querySelector(".ic")) item.prepend(icon(item.dataset.ic));
  for (const item of root.querySelectorAll("[data-copy]")) item.textContent = t(item.dataset.copy);
  for (const item of root.querySelectorAll("[data-aria]")) item.setAttribute("aria-label", t(item.dataset.aria));
  for (const item of root.querySelectorAll("[data-title]")) { item.title = t(item.dataset.title); item.setAttribute("aria-label", item.title); }
}

export const iconButton = (name, label, run, className = "h-btn h-btn-0 h-btn-i") => {
  const button = node("button", { type: "button", className, title: label, onclick: run }, icon(name));
  button.setAttribute("aria-label", label);
  return button;
};

/** What just happened, for a few seconds, with a way back. */
export function toast(text, label, run) {
  const line = node("div", { className: "h-toast h-suelto" }, node("span", { textContent: text }),
    label ? node("button", { type: "button", className: "h-btn h-btn-0 h-btn-s", textContent: label, onclick: () => { line.remove(); run(); } }) : null);
  line.setAttribute("role", "status");
  el("toasts").replaceChildren(line);
  setTimeout(() => line.remove(), 6000);
}

/** A menu beside a button: `[[text, run, disabled]]`. Arrows move, Escape closes. */
export function menu(anchor, entries) {
  document.querySelector(".h-menu")?.remove();
  const box = node("div", { className: "h-menu h-suelto" }, ...entries.map(([text, run, disabled]) => {
    const item = node("button", { type: "button", className: "h-fila", disabled: Boolean(disabled), onclick: () => { close(); run(); } }, node("span", { className: "h-crece", textContent: text }));
    item.setAttribute("role", "menuitem");
    return item;
  }));
  box.setAttribute("role", "menu");
  const items = () => [...box.querySelectorAll("button:not(:disabled)")];
  const outside = event => { if (!box.contains(event.target)) close(false); };
  function close(focus = true) {
    box.remove();
    anchor.setAttribute("aria-expanded", "false");
    removeEventListener("pointerdown", outside, true);
    if (focus) anchor.focus({ preventScroll: true });
  }
  box.onkeydown = event => {
    const at = items().indexOf(document.activeElement);
    if (event.key === "Escape") close();
    else if (event.key === "ArrowDown") items()[(at + 1) % items().length].focus();
    else if (event.key === "ArrowUp") items().at(at - 1).focus();
    else return;
    event.preventDefault();
    event.stopPropagation();
  };
  document.body.append(box);
  const place = anchor.getBoundingClientRect(), size = box.getBoundingClientRect();
  box.style.left = `${Math.max(8, Math.min(place.right - size.width, innerWidth - size.width - 8))}px`;
  box.style.top = `${place.bottom + size.height + 8 > innerHeight ? Math.max(8, place.top - size.height - 4) : place.bottom + 4}px`;
  anchor.setAttribute("aria-expanded", "true");
  addEventListener("pointerdown", outside, true);
  items()[0]?.focus({ preventScroll: true });
}

/** `[[label, value]]` as the two columns of a panel. */
export const facts = rows => rows.filter(([, value]) => value).flatMap(([label, value]) => [node("dt", { textContent: label }), node("dd", { textContent: value, title: value })]);

const day = value => new Date(value).toDateString();
/** Rows under the day they belong to. */
export function byDay(items, row, key = "created_at") {
  const now = new Date(), before = new Date(now - 864e5);
  let last = null;
  return items.flatMap(item => {
    const own = day(item[key]);
    const rows = [row(item)];
    if (own !== last) {
      const name = own === day(now) ? t("today") : own === day(before) ? t("yesterday")
        : new Date(item[key]).toLocaleDateString(locale === "es" ? "es-ES" : "en-GB", { weekday: "short", day: "numeric", month: "short" }).replace(/[.,]/g, "");
      rows.unshift(node("li", { className: "day", textContent: name.charAt(0).toUpperCase() + name.slice(1) }));
    }
    last = own;
    return rows;
  });
}

/** The mark that lets Space, Ctrl K and the tray work on a row. */
export const asThing = (item, uri, title, type) => Object.assign(item.dataset, { hoardThing: uri, hoardTitle: title, hoardType: type });

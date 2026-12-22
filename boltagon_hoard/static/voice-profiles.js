const api = "/api/voice/profiles";
const version = "cyrano.voice-profile/v1";
const storageKey = "boltagon.voice-profiles.v1";
const maxBytes = 25 * 48_000 * 2 * 2 + 65_536;
const copy = {
  es: {
    heading: "Grabación guiada",
    intro: "Graba una toma por lectura o carga un WAV. Las tomas y el consentimiento se guardan en este equipo.",
    file: "Cargar toma (WAV)", pick: "Elegir WAV", noFile: "Ningún archivo", level: "Nivel de voz", noise: "Ruido de fondo",
    source: "Origen de la voz", ownVoice: "Mi propia voz", syntheticVoice: "Voz sintética",
    ownConsent: (purpose) => "Esta es mi propia voz, la grabo yo y autorizo su uso para " + (purpose || "la finalidad indicada") + " en este equipo.",
    record: "Grabar toma", repeat: "Repetir toma", stop: "Parar grabación", requestMic: "Pidiendo acceso al micrófono…",
    recording: "Grabando. Máximo 25 segundos.", micEmpty: "No hay audio. Repite la toma.",
    micFailed: "Comprueba el permiso del micrófono y vuelve a intentarlo, o carga un WAV.",
    check: "Comprobar toma", discard: "Descartar toma", name: "Nombre del perfil",
    who: "Quién da el consentimiento", purpose: "Para qué se puede usar la voz",
    apps: "Otras aplicaciones autorizadas", appsHelp: "Identificadores separados por comas. Déjalo vacío para usar el perfil solo aquí.",
    consent: "Confirmo que las muestras son sintéticas y autorizo el uso indicado.", save: "Guardar perfil",
    saved: "Perfiles guardados", loading: "Cargando el guion…", failed: "No se ha podido completar la operación.",
    reading: "Lee las cifras así", checking: "Comprobando la toma…", accepted: "Toma aceptada.",
    invalid: "Elige un WAV PCM de hasta 25 segundos.", selected: (filename) => "Toma seleccionada: " + filename,
    count: (done, total) => done + " de " + total + " lecturas aceptadas",
    saving: "Guardando perfil…", created: "Perfil guardado.", empty: "No hay perfiles guardados en este navegador.",
    badApps: "Escribe hasta 20 identificadores con letras minúsculas, cifras y guiones.",
    storage: "No se han podido guardar las credenciales en el navegador. Copia los permisos antes de cerrar la página.",
    test: "Probar voz", testing: "Generando muestra…", ready: "Muestra disponible.", erase: "Eliminar",
    cancel: "Cancelar", confirm: "Eliminar perfil y audio", gone: "Perfil, referencias y caché eliminados.",
    warning: "El borrado es definitivo. Las aplicaciones autorizadas perderán el acceso.",
    credentials: "Credenciales del perfil", credentialHint: "Entrega a cada aplicación solo su permiso. Guarda el token de borrado.",
    trial: "Esta es una prueba del perfil de voz. ¿Se entiende bien?",
    heard: "Transcripción",
    cleanupHeading: "Limpiar y separar la voz", channel: "Canal de la voz",
    mono: "Toma mono", left: "Izquierdo", right: "Derecho", intervals: "Tramos exclusivos de la voz",
    speakerHelp: "Si hay varias voces, elige un canal aislado o escribe los tramos donde solo habla la persona. Un tramo por línea, en segundos.",
    denoise: "Reducir el ruido constante", prepared: "Escuchar la toma preparada",
    badIntervals: "Escribe el inicio y el fin de cada tramo en segundos, por ejemplo 0,20–1,75.",
    noiseChange: (before, after) => "Ruido antes y después: " + before + " → " + after + " dBFS",
    noNoisePause: "No se aplicó la reducción. Hace falta una pausa que permita medir el ruido.",
  },
  en: {
    heading: "Guided recording",
    intro: "Record one take per reading or upload a WAV. Takes and consent are saved on this device.",
    file: "Upload take (WAV)", pick: "Choose WAV", noFile: "No file chosen", level: "Voice level", noise: "Background noise",
    source: "Voice source", ownVoice: "My own voice", syntheticVoice: "Synthetic voice",
    ownConsent: (purpose) => "This is my own voice, I recorded it myself, and I authorise its use for " + (purpose || "the stated purpose") + " on this device.",
    record: "Record take", repeat: "Record again", stop: "Stop recording", requestMic: "Requesting microphone access…",
    recording: "Recording. Maximum 25 seconds.", micEmpty: "No audio. Record the take again.",
    micFailed: "Check microphone permission and try again, or upload a WAV.",
    check: "Check take", discard: "Discard take", name: "Profile name",
    who: "Who grants consent", purpose: "How this voice may be used",
    apps: "Other authorised apps", appsHelp: "Enter comma-separated app IDs. Leave empty to use this profile here only.",
    consent: "I confirm these samples are synthetic and authorise the stated use.", save: "Save profile",
    saved: "Saved profiles", loading: "Loading reading script…", failed: "The operation could not be completed.",
    reading: "Read the numbers as follows", checking: "Checking take…", accepted: "Take accepted.",
    invalid: "Choose a PCM WAV up to 25 seconds long.", selected: (filename) => "Selected take · " + filename,
    count: (done, total) => done + " of " + total + " readings accepted",
    saving: "Saving profile…", created: "Profile saved.", empty: "There are no profiles saved in this browser.",
    badApps: "Enter up to 20 IDs using lowercase letters, digits and hyphens.",
    storage: "The browser could not save the credentials. Copy them before closing the page.",
    test: "Test voice", testing: "Generating a sample…", ready: "Sample ready.", erase: "Delete",
    cancel: "Cancel", confirm: "Delete profile and audio", gone: "Profile, references and cache deleted.",
    warning: "Deletion is permanent. Authorised apps will lose access.",
    credentials: "Profile credentials", credentialHint: "Give each app only its own grant. Keep the deletion token.",
    trial: "This is a voice profile test. Can you understand the words?",
    heard: "Transcript",
    cleanupHeading: "Clean and isolate the voice", channel: "Voice channel",
    mono: "Mono recording", left: "Left", right: "Right", intervals: "Speaker-only intervals",
    speakerHelp: "For multiple voices, choose an isolated channel or enter the intervals where only the intended speaker is heard. Enter one interval per line, in seconds.",
    denoise: "Reduce steady background noise", prepared: "Play the prepared take",
    badIntervals: "Enter each interval’s start and end in seconds, for example 0.20–1.75.",
    noiseChange: (before, after) => "Background before and after: " + before + " → " + after + " dBFS",
    noNoisePause: "Noise reduction was skipped. A quiet pause is needed to measure the background.",
  },
};

function bytesToBase64(bytes) {
  let binary = "";
  for (let index = 0; index < bytes.length; index += 8192) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 8192));
  }
  return btoa(binary);
}

function rmsDb(samples, start, length) {
  let squared = 0;
  const end = Math.min(start + length, samples.length);
  for (let index = start; index < end; index++) squared += samples[index] ** 2;
  return 20 * Math.log10(Math.max(0.00001, Math.sqrt(squared / Math.max(1, end - start))));
}

function captureWav(chunks, rate) {
  const frames = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const buffer = new ArrayBuffer(44 + frames * 2);
  const view = new DataView(buffer);
  for (const [offset, tag] of [[0, "RIFF"], [8, "WAVE"], [12, "fmt "], [36, "data"]]) {
    for (let index = 0; index < tag.length; index++) view.setUint8(offset + index, tag.charCodeAt(index));
  }
  view.setUint32(4, buffer.byteLength - 8, true);
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  view.setUint32(40, frames * 2, true);
  let offset = 44;
  for (const chunk of chunks) {
    for (const value of chunk) {
      const sample = Math.max(-1, Math.min(1, value));
      view.setInt16(offset, Math.round(sample * (sample < 0 ? 32768 : 32767)), true);
      offset += 2;
    }
  }
  return new File([buffer], "toma.wav", { type: "audio/wav" });
}

export function mountVoiceProfiles(initialLocale) {
  const el = (name) => document.getElementById("profile-" + name);
  const fileInput = el("file");
  const referenceAudio = el("reference-audio");
  const takes = new Map();
  const saved = new Map();
  let locale = initialLocale;
  let passes = [];
  let index = 0;
  let candidate = null;
  let busy = false;
  let capture = null;
  let workingProfile = null;
  let confirming = null;
  let takeMessage = ["loading"];
  let saveMessage = null;
  let libraryMessage = null;
  let animation = 0;
  let testId = null;
  let recognized = "";
  let quality = null;
  const t = () => copy[locale];
  const pass = () => passes[index];

  try {
    const entries = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    for (const entry of entries) saved.set(entry.profile.profile_id, { ...entry, visible: false });
  } catch {
    libraryMessage = ["storage", true];
  }

  function store() {
    try {
      const credentials = [...saved.values()].map(({ profile, grants, undo_token, owner, pendingDelete }) => ({
        profile: { profile_id: profile.profile_id }, grants, undo_token, owner, pendingDelete,
      }));
      localStorage.setItem(storageKey, JSON.stringify(credentials));
      return true;
    } catch {
      return false;
    }
  }

  async function payload(response) {
    if (response.ok) return response;
    const data = await response.json().catch(() => ({}));
    throw data.detail ?? data;
  }

  async function post(action, fields) {
    const response = await payload(await fetch(api + action, {
      method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version, ...fields }),
    }));
    return response.json();
  }

  function message(element, value) {
    element.dataset.error = String(Boolean(value?.[1]));
    if (!value) element.textContent = "";
    else if (value[0] === "response") {
      const detail = value[2];
      element.textContent = (locale === "es" ? detail.details?.message_es ?? detail.message_es : detail.message) ?? t().failed;
    } else {
      const text = t()[value[0]];
      element.textContent = typeof text === "function" ? text(value[2]) : text;
    }
  }

  function meters(level, noise) {
    for (const [name, number] of [["level", level], ["noise", noise]]) {
      el(name).value = number ?? -100;
      el(name + "-db").textContent = number == null ? "—" :
        number.toLocaleString(locale, { maximumFractionDigits: 1 }) + " dBFS";
    }
  }

  function clearAudio(audio) {
    if (audio.src.startsWith("blob:")) URL.revokeObjectURL(audio.src);
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    audio.hidden = true;
  }

  function showReference(blob, prepared = false) {
    clearAudio(referenceAudio);
    referenceAudio.removeAttribute("aria-label");
    if (!blob) return;
    referenceAudio.src = URL.createObjectURL(blob);
    referenceAudio.hidden = false;
    if (prepared) referenceAudio.setAttribute("aria-label", t().prepared);
  }

  function cleanupOptions() {
    const denoise = el("denoise").checked;
    const channel = Number(el("channel").value) || null;
    const keep = [];
    const input = el("intervals").value.trim();
    if (input) {
      for (const row of input.split(/\r?\n/)) {
        if (!row.trim()) continue;
        const pair = /^\s*(\d{1,2}(?:[.,]\d{1,3})?)\s*[-–]\s*(\d{1,2}(?:[.,]\d{1,3})?)\s*$/.exec(row);
        if (!pair) throw { message: copy.en.badIntervals, details: { message_es: copy.es.badIntervals } };
        const [start_ms, end_ms] = pair.slice(1).map((value) => Math.round(Number(value.replace(",", ".")) * 1000));
        keep.push({ start_ms, end_ms });
      }
    }
    return denoise || channel || keep.length ? { denoise, channel, keep } : null;
  }

  function resetCleanup() {
    el("denoise").checked = false;
    el("channel").value = "";
    el("intervals").value = "";
  }

  function selectPass(next) {
    if (busy || capture) return;
    index = next;
    candidate = null;
    fileInput.value = "";
    resetCleanup();
    const previous = takes.get(pass().id);
    showReference(previous?.audio ?? previous?.file, Boolean(previous?.audio));
    takeMessage = previous ? ["accepted"] : null;
    recognized = previous?.result.transcript ?? "";
    quality = previous?.result.quality ?? null;
    meters(quality?.level_dbfs, quality?.noise_dbfs);
    renderTake();
    el("passes").children[index]?.focus();
  }

  function renderTake() {
    const steps = el("passes");
    for (const [position, step] of passes.entries()) {
      let button = steps.children[position];
      if (!button) {
        button = document.createElement("button");
        button.className = "h-btn";
        button.type = "button";
        button.addEventListener("click", () => selectPass(position));
        steps.append(button);
      }
      button.textContent = step.label[locale];
      button.disabled = busy || Boolean(capture);
      if (position === index) button.setAttribute("aria-current", "step");
      else button.removeAttribute("aria-current");
    }
    el("script").textContent = pass()?.text ?? "";
    el("spoken").hidden = !pass() || pass().text === pass().spoken;
    if (!el("spoken").hidden) el("spoken").textContent = t().reading + ", " + pass().spoken;
    const locked = busy || Boolean(capture);
    fileInput.disabled = !pass() || locked;
    el("record").disabled = !pass() || busy || Boolean(capture && !capture.active);
    el("record").textContent = t()[capture ? "stop" : candidate || takes.has(pass()?.id) ? "repeat" : "record"];
    el("consent-text").textContent = el("source").value === "own_voice" ? t().ownConsent(el("purpose").value.trim()) : t().consent;
    el("file-name").textContent = candidate?.file.name ?? t().noFile;
    el("check").disabled = !candidate || locked;
    el("discard").disabled = locked || (!candidate && !takes.has(pass()?.id));
    el("save").disabled = locked || !passes.length || takes.size !== passes.length;
    el("count").textContent = passes.length ? t().count(takes.size, passes.length) : "";
    for (const name of ["channel", "intervals", "denoise"]) el(name).disabled = !candidate || locked;
    const prepared = takes.get(pass()?.id);
    if (prepared?.audio) referenceAudio.setAttribute("aria-label", t().prepared);
    const cleanup = prepared?.result.cleanup;
    const noiseSummary = el("cleanup-summary");
    noiseSummary.hidden = !cleanup?.denoise_requested;
    if (cleanup?.denoise_requested) {
      const before = cleanup.before.noise_dbfs.toLocaleString(locale);
      const after = prepared.result.quality.noise_dbfs.toLocaleString(locale);
      noiseSummary.textContent = cleanup.denoise_applied ? t().noiseChange(before, after) : t().noNoisePause;
    }
    el("recognized").hidden = !recognized;
    if (recognized) el("recognized").textContent = t().heard + ", " + recognized;
    message(el("take-status"), takeMessage);
    message(el("save-status"), saveMessage);
  }

  function animate() {
    if (referenceAudio.paused || !candidate?.preview || candidate.prepared) return;
    const { samples, rate, frameLength, noise } = candidate.preview;
    const start = Math.floor(referenceAudio.currentTime * rate);
    meters(rmsDb(samples, start, frameLength), noise);
    animation = requestAnimationFrame(animate);
  }

  referenceAudio.addEventListener("play", () => {
    cancelAnimationFrame(animation);
    animate();
  });

  referenceAudio.addEventListener("pause", () => {
    if (quality) meters(quality.level_dbfs, quality.noise_dbfs);
    else if (candidate?.preview) meters(candidate.preview.level, candidate.preview.noise);
  });

  async function loadTake(file) {
    clearAudio(referenceAudio);
    resetCleanup();
    candidate = null;
    if (file) takes.delete(pass().id);
    recognized = "";
    quality = null;
    meters();
    if (!file || !file.name.toLowerCase().endsWith(".wav") || file.size > maxBytes) {
      takeMessage = file ? ["invalid", true] : null;
      renderTake();
      return;
    }
    const job = { file };
    candidate = job;
    takeMessage = ["selected", false, file.name];
    showReference(file);
    renderTake();
    try {
      const buffer = await new OfflineAudioContext(1, 1, 24_000).decodeAudioData(await file.arrayBuffer());
      if (candidate !== job || quality) return;
      const samples = buffer.getChannelData(0);
      const frameLength = Math.floor(buffer.sampleRate / 50);
      const levels = [];
      for (let frame = 0; frame < samples.length; frame += frameLength) {
        levels.push(rmsDb(samples, frame, frameLength));
      }
      levels.sort((left, right) => left - right);
      if (!levels.length) return;
      const noise = levels[Math.floor(levels.length * 0.1)];
      const level = levels[Math.floor(levels.length * 0.9)];
      job.preview = { samples, rate: buffer.sampleRate, frameLength, noise, level };
      meters(level, noise);
      cancelAnimationFrame(animation);
      animate();
    } catch {
      // The server owns format validation and returns actionable feedback.
    }
  }

  fileInput.addEventListener("change", () => loadTake(fileInput.files[0]));

  function releaseCapture(job) {
    clearTimeout(job.stopTimer);
    clearTimeout(job.limitTimer);
    job.stream?.getTracks().forEach((track) => track.stop());
    if (job.node) job.node.port.onmessage = null;
    job.context?.close().catch(() => {});
    if (capture === job) capture = null;
  }

  function stopRecording(job) {
    if (!job?.node || job.stopTimer) return;
    job.active = false;
    renderTake();
    job.node.port.postMessage("stop");
    job.stopTimer = setTimeout(() => {
      releaseCapture(job);
      takeMessage = ["micFailed", true];
      renderTake();
    }, 800);
  }

  async function recordTake() {
    if (!pass() || busy || capture) return;
    const job = { chunks: [], levels: [] };
    capture = job;
    takeMessage = ["requestMic"];
    clearAudio(referenceAudio);
    renderTake();
    try {
      job.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      });
      if (capture !== job) {
        releaseCapture(job);
        return;
      }
      job.context = new AudioContext({ sampleRate: 24_000 });
      await job.context.audioWorklet.addModule(new URL("./voice-capture.js", import.meta.url));
      if (capture !== job) return;
      job.node = new AudioWorkletNode(job.context, "voice-take", { channelCount: 1 });
      job.node.onprocessorerror = () => {
        if (capture !== job) return;
        releaseCapture(job);
        takeMessage = ["micFailed", true];
        renderTake();
      };
      job.node.port.onmessage = ({ data }) => {
        if (capture !== job) return;
        if (data === null) {
          const rate = job.context.sampleRate;
          releaseCapture(job);
          fileInput.value = "";
          if (job.chunks.length) loadTake(captureWav(job.chunks, rate));
          else {
            takeMessage = ["micEmpty", true];
            renderTake();
          }
          return;
        }
        job.chunks.push(data);
        job.levels.push(rmsDb(data, 0, data.length));
        if (job.levels.length > 50) job.levels.shift();
        const sorted = [...job.levels].sort((a, b) => a - b);
        meters(sorted[Math.floor(sorted.length * 0.9)], sorted[Math.floor(sorted.length * 0.1)]);
      };
      const mute = job.context.createGain();
      mute.gain.value = 0;
      job.context.createMediaStreamSource(job.stream).connect(job.node).connect(mute).connect(job.context.destination);
      await job.context.resume();
      if (capture !== job) return;
      job.stream.getAudioTracks()[0].addEventListener("ended", () => {
        if (capture === job) stopRecording(job);
      }, { once: true });
      job.active = true;
      job.limitTimer = setTimeout(() => stopRecording(job), 25_000);
      takeMessage = ["recording"];
      renderTake();
    } catch {
      if (capture !== job) return;
      releaseCapture(job);
      takeMessage = ["micFailed", true];
      renderTake();
    }
  }

  el("record").addEventListener("click", () => {
    if (capture) stopRecording(capture);
    else recordTake();
  });
  window.addEventListener("pagehide", () => {
    if (capture) releaseCapture(capture);
  });
  for (const name of ["source", "purpose"]) {
    el(name).addEventListener("input", () => {
      el("consent").checked = false;
      renderTake();
    });
  }

  for (const name of ["channel", "intervals", "denoise"]) {
    el(name).addEventListener("input", () => {
      if (!candidate || busy || takeMessage?.[0] === "selected") return;
      takes.delete(pass().id);
      recognized = "";
      quality = null;
      candidate.prepared = false;
      showReference(candidate.file);
      meters(candidate.preview?.level, candidate.preview?.noise);
      takeMessage = ["selected", false, candidate.file.name];
      renderTake();
    });
  }

  el("check").addEventListener("click", async () => {
    if (!candidate || busy) return;
    busy = true;
    takeMessage = ["checking"];
    renderTake();
    try {
      const clip = {
        audio: { mime_type: "audio/wav", data_base64: bytesToBase64(new Uint8Array(await candidate.file.arrayBuffer())) },
        transcript: pass().spoken,
      };
      const cleanup = cleanupOptions();
      if (cleanup) clip.cleanup = cleanup;
      const { preview_audio, ...result } = await post("/takes/check", { clip, language: "es-ES", preview: Boolean(cleanup) });
      const audio = preview_audio ? new Blob(
        [Uint8Array.from(atob(preview_audio.data_base64), (character) => character.charCodeAt(0))],
        { type: preview_audio.mime_type },
      ) : null;
      takes.set(pass().id, { clip, result, audio, file: candidate.file });
      candidate.prepared = Boolean(audio);
      if (audio) showReference(audio, true);
      takeMessage = ["accepted"];
      recognized = result.transcript;
      quality = result.quality;
    } catch (error) {
      takes.delete(pass().id);
      takeMessage = ["response", true, error];
      recognized = error.details?.transcript ?? "";
      quality = error.details?.quality ?? null;
    } finally {
      busy = false;
      if (quality) meters(quality.level_dbfs, quality.noise_dbfs);
      renderTake();
    }
  });

  el("discard").addEventListener("click", () => {
    takes.delete(pass().id);
    selectPass(index);
    fileInput.focus();
  });

  function ownGrant(entry) {
    return entry.grants.find((grant) => grant.app_id === entry.owner);
  }

  async function refreshProfiles() {
    const grants = [...saved.values()].map(ownGrant);
    const result = await post("/list", { grants });
    const visible = new Map(result.profiles.map((profile) => [profile.profile_id, profile]));
    for (const [id, entry] of saved) {
      if (visible.has(id)) entry.profile = visible.get(id);
      else if (!entry.pendingDelete) saved.delete(id);
      entry.visible = visible.has(id) || entry.pendingDelete;
    }
    store();
    renderLibrary();
  }

  el("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || capture || takes.size !== passes.length || !passes.length) return;
    const apps = el("apps").value.split(",").map((value) => value.trim()).filter(Boolean);
    if (apps.length > 20 || apps.some((value) => !/^[a-z][a-z0-9-]{0,63}$/.test(value))) {
      saveMessage = ["badApps", true];
      renderTake();
      el("apps").focus();
      return;
    }
    busy = true;
    saveMessage = ["saving"];
    renderTake();
    try {
      const result = await post("/create", {
        name: el("name").value, language: "es-ES", guided: true, allowed_apps: apps,
        consent: { who: el("who").value, purpose: el("purpose").value, confirmed: el("consent").checked, source: el("source").value },
        clips: passes.map(({ id }) => takes.get(id).clip),
      });
      const profileId = result.profile.profile_id;
      const entry = { profile: result.profile, grants: result.grants, undo_token: result.undo_token,
        owner: result.grants[0].app_id, visible: true };
      saved.set(profileId, entry);
      const durable = store();
      saveMessage = durable ? ["created"] : ["storage", true];
      if (!durable) openedCredentials = profileId;
      takes.clear();
      el("form").reset();
      busy = false;
      selectPass(0);
      renderLibrary();
    } catch (error) {
      saveMessage = ["response", true, error];
    } finally {
      busy = false;
      renderTake();
    }
  });

  function button(key, action, disabled) {
    const element = document.createElement("button");
  element.className = "h-btn";
    element.type = "button";
    element.textContent = t()[key];
    element.disabled = disabled;
    element.addEventListener("click", action);
    return element;
  }

  let openedCredentials = null;
  function renderLibrary() {
    const library = el("library");
    if (openedCredentials === null) openedCredentials = library.querySelector("details[open]")?.dataset.profile ?? null;
    library.replaceChildren();
    const visible = [...saved.values()].filter((entry) => entry.visible);
    message(el("library-status"), libraryMessage ?? (visible.length ? null : ["empty"]));
    for (const entry of visible) {
      const id = entry.profile.profile_id;
      const row = document.createElement("article");
      row.className = "profile-row";
      const label = document.createElement("p");
      label.textContent = entry.profile.name ?? id;
      const actions = document.createElement("div");
      actions.className = "toolbar";
      actions.append(
        button("test", () => testProfile(entry), workingProfile !== null || entry.pendingDelete),
        button("erase", () => {
          confirming = id;
          renderLibrary();
          rowFocus(id, ".profile-delete-confirm button");
        }, workingProfile !== null),
      );
      const details = document.createElement("details");
      details.dataset.profile = id;
      details.open = openedCredentials === id;
      details.addEventListener("toggle", () => {
        if (!details.isConnected) return;
        if (details.open) openedCredentials = id;
        else if (openedCredentials === id) openedCredentials = null;
      });
      const summary = document.createElement("summary");
      summary.textContent = t().credentials;
      const instructions = document.createElement("p");
      instructions.className = "meta";
      instructions.textContent = t().credentialHint;
      const credentials = document.createElement("textarea");
      credentials.readOnly = true;
      credentials.setAttribute("aria-label", t().credentials);
      credentials.value = JSON.stringify({ grants: entry.grants, undo_token: entry.undo_token }, null, 2);
      details.append(summary, instructions, credentials);
      row.dataset.profile = id;
      row.append(label, actions, details);
      if (confirming === id) {
        const warning = document.createElement("p");
        warning.textContent = t().warning;
        warning.className = "meta";
        const dialog = document.createElement("div");
        dialog.className = "profile-delete-confirm toolbar";
        dialog.append(warning, button("cancel", () => {
          confirming = null;
          renderLibrary();
          rowFocus(id, ".toolbar button:last-child");
        }, workingProfile !== null), button("confirm", () => deleteProfile(entry), workingProfile !== null));
        row.append(dialog);
      }
      library.append(row);
    }
  }

  function rowFocus(id, selector) {
    el("library").querySelector("article[data-profile='" + id + "'] " + selector)?.focus();
  }

  async function testProfile(entry) {
    const id = entry.profile.profile_id;
    const grant = ownGrant(entry);
    workingProfile = id;
    libraryMessage = ["testing"];
    const audio = el("test-audio");
    clearAudio(audio);
    renderLibrary();
    try {
      const result = await post("/test", {
        profile: grant, conversation_id: crypto.randomUUID(), text: t().trial,
        lang: locale === "es" ? "es-ES" : "en", wait: true,
      });
      const headers = { "X-Voice-App": grant.app_id, "X-Voice-Key": grant.key };
      let job = result.job;
      const deadline = Date.now() + 60_000;
      while (["queued", "running"].includes(job.state) && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        const status = await payload(await fetch(job.status_url, { headers, cache: "no-store" }));
        job = (await status.json()).job;
      }
      if (job.state !== "succeeded") {
        throw job.error ?? { message: "The sample is still pending.", message_es: "La muestra sigue pendiente." };
      }
      const response = await payload(await fetch(job.audio_url, { headers, cache: "no-store" }));
      audio.src = URL.createObjectURL(await response.blob());
      audio.hidden = false;
      testId = id;
      libraryMessage = ["ready"];
    } catch (error) {
      libraryMessage = ["response", true, error];
    } finally {
      workingProfile = null;
      renderLibrary();
      rowFocus(id, ".toolbar button");
    }
  }

  async function deleteProfile(entry) {
    const id = entry.profile.profile_id;
    workingProfile = id;
    entry.pendingDelete = true;
    store();
    if (testId === id) {
      clearAudio(el("test-audio"));
      testId = null;
    }
    renderLibrary();
    try {
      await post("/delete", { profile_id: id, undo_token: entry.undo_token });
      saved.delete(id);
      confirming = null;
      libraryMessage = store() ? ["gone"] : ["storage", true];
    } catch (error) {
      libraryMessage = ["response", true, error];
    } finally {
      workingProfile = null;
      renderLibrary();
      if (saved.has(id)) rowFocus(id, ".profile-delete-confirm button");
      else el("library-status").focus();
    }
  }

  async function loadGuide() {
    try {
      const response = await payload(await fetch(api + "/guide", { cache: "no-store" }));
      const data = await response.json();
      if (data.version !== version) throw new Error("Unsupported guide");
      passes = data.passes;
      takeMessage = null;
    } catch (error) {
      takeMessage = ["response", true, error];
    }
    renderTake();
  }

  loadGuide();
  if (saved.size) {
    refreshProfiles().catch((error) => {
      libraryMessage = ["response", true, error];
      renderLibrary();
    });
  }

  return (language) => {
    locale = language;
    for (const node of document.querySelectorAll("[data-voice-copy]")) node.textContent = t()[node.dataset.voiceCopy];
    if (quality && referenceAudio.paused) meters(quality.level_dbfs, quality.noise_dbfs);
    renderTake();
    renderLibrary();
  };
}

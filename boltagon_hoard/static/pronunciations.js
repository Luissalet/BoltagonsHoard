const prefix = "/api/speech/pronunciations";
const copy = {
  es: {
    heading: "Pronunciación por persona",
    person: "Identificador de la persona",
    personHelp: "Usa letras minúsculas, números, guiones o guiones bajos.",
    load: "Cargar diccionario",
    clear: "Usar sin diccionario",
    words: "Nombres y siglas",
    wordsHelp: "Una entrada por línea. Escribe la palabra y su pronunciación separadas por =.",
    save: "Guardar diccionario",
    undo: "Deshacer guardado",
    text: "Texto para escuchar",
    textHelp: "Usa [[ONU|o ene u]] para esta aparición y [[pause:350ms]] para una pausa.",
    play: "Generar muestra",
    sync: "Sincronizar los labios",
    marks: "Gestos estimados. Pulsa uno para escuchar desde ese punto.",
    noMarks: "Muestra lista. No se pudo obtener la sincronización labial.",
    none: "El dictado y la muestra usan la pronunciación general.",
    using: id => "Diccionario activo para el dictado y la muestra: " + id,
    saved: "Diccionario guardado.",
    undone: "Diccionario restaurado.",
    unchanged: "El diccionario ya contiene esas entradas.",
    changed: "El diccionario ha cambiado. Vuelve a cargarlo.",
    invalid: "Revisa los nombres, siglas y pronunciaciones.",
    invalidSpeech: "Revisa la pronunciación en línea y la duración de las pausas.",
    failed: "No se pudo completar la operación.",
    audio: "Muestra lista para escuchar.",
    noVoice: "El motor de voz no está disponible.",
  },
  en: {
    heading: "Pronunciation by person",
    person: "Person identifier",
    personHelp: "Use lowercase letters, numbers, hyphens, or underscores.",
    load: "Load dictionary",
    clear: "Use without a dictionary",
    words: "Names and acronyms",
    wordsHelp: "Enter one term per line. Separate the written term and pronunciation with =.",
    save: "Save dictionary",
    undo: "Undo save",
    text: "Text to listen to",
    textHelp: "Use [[UN|you en]] for this occurrence and [[pause:350ms]] to insert a pause.",
    play: "Generate sample",
    sync: "Include lip sync",
    marks: "Estimated mouth shapes. Select one to listen from that point.",
    noMarks: "Sample ready. Lip sync was unavailable.",
    none: "Dictation and the sample use the general pronunciation.",
    using: id => "Dictionary active for dictation and the sample: " + id,
    saved: "Dictionary saved.",
    undone: "Dictionary restored.",
    unchanged: "The dictionary already has those entries.",
    changed: "The dictionary has changed. Load it again.",
    invalid: "Check the names, acronyms, and pronunciations.",
    invalidSpeech: "Check the inline pronunciation and pause duration.",
    failed: "The operation could not be completed.",
    audio: "The sample is ready to listen to.",
    noVoice: "The voice engine is unavailable.",
  },
};

export function mountPronunciations(client, getLanguage) {
  const el = name => document.getElementById("pronunciation-" + name);
  const t = () => copy[document.documentElement.lang === "es-ES" ? "es" : "en"];
  let view = null;
  let undo = null;
  let message = "";
  let busy = false;
  const player = el("audio");
  const strip = el("cues");
  let times = [];
  let current = -1;
  let animation;

  function followAudio() {
    cancelAnimationFrame(animation);
    if (!times.length) return;
    const time = player.currentTime;
    let next = current;
    while (next >= 0 && times[next] > time) next--;
    while (times[next + 1] <= time) next++;
    if (player.ended) next = -1;
    if (current !== next) {
      strip.children[current]?.removeAttribute("aria-current");
      current = next;
      const active = strip.children[current];
      if (active) {
        active.setAttribute("aria-current", "true");
        strip.scrollLeft += active.getBoundingClientRect().left - strip.getBoundingClientRect().left
          - (strip.clientWidth - active.offsetWidth) / 2;
      }
    }
    if (!player.paused && !player.ended) animation = requestAnimationFrame(followAudio);
  }
  for (const event of ["play", "seeked", "pause", "ended"]) player.addEventListener(event, followAudio);

  function showMarks(job) {
    times = job.visemes.map(mark => mark.frame / job.sample_rate);
    strip.replaceChildren(...job.visemes.map(({ shape }, i) => {
      const button = document.createElement("button");
      button.className = "h-btn";
      button.type = "button";
      const time = document.createElement("small");
      time.textContent = times[i].toFixed(2) + " s";
      button.append(shape, time);
      button.onclick = () => {
        player.currentTime = times[i];
        player.play().catch(() => {});
      };
      return button;
    }));
    el("marks").hidden = false;
  }

  function render() {
    el("active").textContent = view ? t().using(view.person_id) : t().none;
    el("status").textContent = message ? t()[message] : "";
    el("load").disabled = busy;
    el("words").disabled = busy || !view;
    el("save").disabled = busy || !view;
    el("clear").disabled = busy || !view;
    el("undo").disabled = busy || !undo;
    el("play").disabled = busy;
    el("sync").disabled = busy;
  }

  function setLocale() {
    for (const node of document.querySelectorAll("[data-pronunciation-copy]")) {
      node.textContent = t()[node.dataset.pronunciationCopy];
    }
    render();
  }

  function resetAudio() {
    cancelAnimationFrame(animation);
    times = [];
    current = -1;
    strip.replaceChildren();
    el("marks").hidden = true;
    el("audio").pause();
    el("audio").removeAttribute("src");
    el("audio").load();
    el("audio").hidden = true;
  }

  function select(next, nextUndo = null) {
    view = next;
    undo = nextUndo;
    el("words").value = next ? next.entries.map(({ written, spoken }) => written + " = " + spoken).join("\n") : "";
    resetAudio();
  }

  const post = (suffix, body) =>
    client.request(prefix + suffix, "POST", body, AbortSignal.timeout(8000));

  async function run(operation) {
    if (busy) return;
    message = "";
    busy = true;
    render();
    try {
      message = await operation();
    } catch (error) {
      message = {
        pronunciation_changed: "changed",
        invalid_arguments: "invalid",
        invalid_speech_markup: "invalidSpeech",
        voice_disabled: "noVoice",
        voice_paused: "noVoice",
      }[error.code] ?? "failed";
    } finally {
      busy = false;
      render();
    }
  }

  el("select").addEventListener("submit", event => {
    event.preventDefault();
    const person = el("person").value.trim();
    void run(async () => {
      select(await post("/read", { person_id: person }));
      return "";
    });
  });

  el("clear").addEventListener("click", () => {
    select(null);
    message = "";
    render();
  });

  el("save").addEventListener("click", () => void run(async () => {
    const entries = [];
    for (const line of el("words").value.split(/\r?\n/)) {
      if (!line.trim()) continue;
      const parts = line.split("=").map(part => part.trim());
      if (parts.length !== 2 || parts.some(part => !part)) return "invalid";
      const [written, spoken] = parts;
      entries.push({ written, spoken });
    }
    const saved = await post("/replace", { person_id: view.person_id, expected_revision: view.revision, entries });
    if (!saved.changed) return "unchanged";
    select(saved, saved.undo.arguments);
    return "saved";
  }));

  el("undo").addEventListener("click", () => void run(async () => {
    select(await post("/undo", undo));
    return "undone";
  }));

  el("sample").addEventListener("submit", event => {
    event.preventDefault();
    void run(async () => {
      resetAudio();
      const job = await client.request("/api/voice/speak", "POST", {
        text: el("text").value,
        lang: getLanguage(),
        person_id: view?.person_id,
        ...(el("sync").checked ? { lip_sync: true } : {}),
        wait: true,
      }, AbortSignal.timeout(60_000));
      if (job.state !== "succeeded") return "failed";
      el("audio").src = job.audio_url;
      el("audio").hidden = false;
      if (el("sync").checked) {
        if (job.lip_sync_error || !job.visemes?.length) return "noMarks";
        showMarks(job);
      }
      return "audio";
    });
  });

  return { personId: () => view?.person_id, setLocale };
}

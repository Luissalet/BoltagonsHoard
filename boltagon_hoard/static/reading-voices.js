export const copy = {
  es: {
    heading: "Voces de lectura", text: "Frase", engine: "Motor", delivery: "Forma de decirlo", play: "Escuchar",
    sample: "No me mires así. La carta la trajo el cartero esta mañana, y yo no la he abierto.",
    cpu: "Local", gpu: "Residente", off: "Las voces de lectura no están instaladas.", failed: "No se ha podido generar la muestra.",
    female: "mujer", male: "hombre", neutral: "neutra",
    ages: { child: "infantil", young: "joven", adult: "adulta", mature: "madura", elder: "anciana" },
    deliveries: { neutral: "Normal", whisper: "Susurro", murmur: "En voz baja", shout: "Grito", exclaim: "Exclamación", hurried: "Deprisa",
      slow: "Despacio", trembling: "Temblorosa", cold: "Fría", thought: "Pensamiento" },
  },
  en: {
    heading: "Reading voices", text: "Phrase", engine: "Engine", delivery: "Delivery", play: "Listen",
    sample: "Do not look at me like that. The postman brought the letter this morning, and I have not opened it.",
    cpu: "Local", gpu: "Resident", off: "The reading voices are not installed.", failed: "The sample could not be generated.",
    female: "female", male: "male", neutral: "neutral",
    ages: { child: "child", young: "young", adult: "adult", mature: "mature", elder: "elder" },
    deliveries: { neutral: "Plain", whisper: "Whisper", murmur: "Murmur", shout: "Shout", exclaim: "Exclaim", hurried: "Hurried",
      slow: "Slow", trembling: "Trembling", cold: "Cold", thought: "Thought" },
  },
};

export function mountReadingVoices(client, getLanguage) {
  const el = name => document.getElementById("reading-" + name);
  const locale = () => (document.documentElement.lang === "es-ES" ? "es" : "en");
  const t = () => copy[locale()];
  const player = new Audio();
  let data = null, busy = "";

  function options(select, entries) {
    const value = select.value;
    select.replaceChildren(...entries.map(([id, label, disabled]) => Object.assign(document.createElement("option"), { value: id, textContent: label, disabled: Boolean(disabled) })));
    if (entries.some(([id, , disabled]) => id === value && !disabled)) select.value = value;
  }

  async function listen(voice) {
    busy = voice;
    el("status").textContent = "";
    render();
    try {
      const answer = await client.request("/api/reading/prepare", "POST", {
        lines: [{ text: el("text").value, voice, lang: getLanguage(), delivery: el("delivery").value }],
        engine: el("engine").value, session: "probar", wait_ms: 60_000,
      }, AbortSignal.timeout(65_000));
      const [line] = answer.lines;
      if (line.state !== "ready") throw new Error(line.error?.[locale() === "es" ? "message_es" : "message"]);
      player.src = line.url;
      await player.play();
    } catch (error) {
      el("status").textContent = error.message || t().failed;
    } finally {
      busy = "";
      render();
    }
  }

  function render() {
    if (!data) return;
    const available = data.engines.filter(engine => engine.available);
    el("list").replaceChildren(...data.voices.map(voice => {
      const row = document.createElement("tr");
      const button = Object.assign(document.createElement("button"), { type: "button", className: "h-btn h-btn-s", textContent: t().play, disabled: !available.length || busy !== "" });
      button.setAttribute("aria-label", `${t().play}: ${voice.name}`);
      button.onclick = () => void listen(voice.id);
      const cells = [voice.name, `${t()[voice.gender]}, ${t().ages[voice.age]}`, (locale() === "es" ? voice.traits_es : voice.traits).join(", ")];
      row.append(...cells.map((text, index) => Object.assign(document.createElement(index ? "td" : "th"), { textContent: text })), document.createElement("td"));
      row.lastChild.append(button);
      return row;
    }));
    if (!available.length) el("status").textContent = t().off;
  }

  function setLocale() {
    for (const node of document.querySelectorAll("[data-reading-copy]")) node.textContent = t()[node.dataset.readingCopy];
    if (!data) return;
    options(el("engine"), data.engines.map(engine => [engine.id, t()[engine.id], !engine.available]));
    options(el("delivery"), data.deliveries.map(id => [id, t().deliveries[id] ?? id]));
    if (!el("text").value || Object.values(copy).some(({ sample }) => sample === el("text").value)) el("text").value = t().sample;
    render();
  }

  void client.request("/api/reading/voices", "GET", undefined, AbortSignal.timeout(8000)).then(answer => {
    data = answer;
    setLocale();
  }).catch(() => { el("status").textContent = t().failed; });

  return { setLocale };
}

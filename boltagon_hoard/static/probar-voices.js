// Try it: the models that work without a graphics card, and every reading voice with its sound.
import { call, el, lang, node, say, words } from "/kit.js";

const t = words({
  es: { models: "Modelos sin tarjeta gráfica", ready: "Instalado", get: megabytes => `Descargar, ${megabytes} MB`, coming: value => `Descargando, ${value} %`, voices: "Voces de lectura", phrase: "Frase", engine: "Motor", delivery: "Forma de decirlo", play: "Escuchar", off: "Las voces de lectura no están instaladas.", failed: "No se ha podido generar la muestra.", cpu: "Local", gpu: "Residente",
    sample: "No me mires así. La carta la trajo el cartero esta mañana, y yo no la he abierto.", female: "mujer", male: "hombre", neutral: "neutra",
    ages: { child: "infantil", young: "joven", adult: "adulta", mature: "madura", elder: "anciana" },
    deliveries: { neutral: "Normal", whisper: "Susurro", murmur: "En voz baja", shout: "Grito", exclaim: "Exclamación", hurried: "Deprisa", slow: "Despacio", trembling: "Temblorosa", cold: "Fría", thought: "Pensamiento" } },
  en: { models: "Models without a graphics card", ready: "Installed", get: megabytes => `Download, ${megabytes} MB`, coming: value => `Downloading, ${value}%`, voices: "Reading voices", phrase: "Phrase", engine: "Engine", delivery: "Delivery", play: "Listen", off: "The reading voices are not installed.", failed: "The sample could not be generated.", cpu: "Local", gpu: "Resident",
    sample: "Do not look at me like that. The postman brought the letter this morning, and I have not opened it.", female: "female", male: "male", neutral: "neutral",
    ages: { child: "child", young: "young", adult: "adult", mature: "mature", elder: "elder" },
    deliveries: { neutral: "Plain", whisper: "Whisper", murmur: "Murmur", shout: "Shout", exclaim: "Exclaim", hurried: "Hurried", slow: "Slow", trembling: "Trembling", cold: "Cold", thought: "Thought" } },
});

const player = new Audio();
let models = [], data = null, busy = "", timer;

function renderModels() {
  el("models-title").textContent = t("models");
  el("models").hidden = !models.length;
  el("models-list").replaceChildren(...models.map(model => {
    let state;
    if (model.state === "installed") state = node("span", { className: "meta", textContent: t("ready") });
    else if (model.state === "fetching") state = node("span", { className: "meta" }, `${t("coming")(Math.round(model.progress * 100))} `, node("progress", { max: 1, value: model.progress }));
    else state = Object.assign(node("button", { type: "button", textContent: t("get")(Math.round(model.bytes / 1e6)) }), { onclick: () => readModels(`/${model.id}/install`) });
    return node("li", {}, node("span", { textContent: model.name[lang()] ?? model.name.en }), state, model.error ? node("p", { className: "meta", textContent: model.error }) : null);
  }));
}

async function readModels(action = "") {
  clearTimeout(timer);
  const coming = models.some(model => model.state === "fetching");
  const found = await call("/api/speech/models" + action, action ? "POST" : "GET", action ? {} : undefined).catch(() => null);
  if (found) models = found.models;
  renderModels();
  if (models.some(model => model.state === "fetching")) timer = setTimeout(readModels, 1500);
  else if (coming) { el("refresh").click(); readVoices(); }
}

function options(select, entries) {
  const value = select.value;
  select.replaceChildren(...entries.map(([id, label, disabled]) => node("option", { value: id, textContent: label, disabled: Boolean(disabled) })));
  if (entries.some(([id, , disabled]) => id === value && !disabled)) select.value = value;
}

async function listen(voice) {
  busy = voice;
  say("reading-status", "");
  renderVoices();
  try {
    const answer = await call("/api/reading/prepare", "POST", {
      lines: [{ text: el("reading-text").value, voice, lang: lang() === "es" ? "es-ES" : "en-GB", delivery: el("reading-delivery").value }],
      engine: el("reading-engine").value, session: "probar", wait_ms: 60_000,
    });
    const [line] = answer.lines;
    if (line.state !== "ready") throw new Error(line.error?.[lang() === "es" ? "message_es" : "message"] ?? t("failed"));
    player.src = line.url;
    await player.play();
  } catch (error) {
    say("reading-status", error.message || t("failed"), true);
  } finally {
    busy = "";
    renderVoices();
  }
}

function renderVoices() {
  for (const [id, key] of [["reading-title", "voices"], ["reading-text-label", "phrase"], ["reading-engine-label", "engine"], ["reading-delivery-label", "delivery"]]) el(id).textContent = t(key);
  if (!data) return;
  const available = data.engines.some(engine => engine.available);
  options(el("reading-engine"), data.engines.map(engine => [engine.id, t(engine.id), !engine.available]));
  options(el("reading-delivery"), data.deliveries.map(id => [id, t("deliveries")[id] ?? id]));
  if (!el("reading-text").value || el("reading-text").value === el("reading-text").dataset.sample) el("reading-text").value = el("reading-text").dataset.sample = t("sample");
  el("reading-list").replaceChildren(...data.voices.map(voice => {
    const button = Object.assign(node("button", { type: "button", textContent: t("play"), disabled: !available || busy !== "" }), { onclick: () => listen(voice.id) });
    button.setAttribute("aria-label", `${t("play")}: ${voice.name}`);
    const traits = (lang() === "es" ? voice.traits_es : voice.traits) ?? [];
    return node("li", {}, node("strong", { textContent: voice.name }), button, node("p", { className: "meta", textContent: [t(voice.gender), t("ages")[voice.age], traits.join(", ")].filter(Boolean).join(" · ") }));
  }));
  if (!available) say("reading-status", t("off"), true);
}

async function readVoices() {
  data = await call("/api/reading/voices").catch(() => null);
  renderVoices();
}

new MutationObserver(() => { renderModels(); renderVoices(); }).observe(document.documentElement, { attributeFilter: ["lang"] });
el("refresh").addEventListener("click", () => { if (!models.some(model => model.state === "fetching")) readModels(); });
renderVoices();
readModels();
readVoices();

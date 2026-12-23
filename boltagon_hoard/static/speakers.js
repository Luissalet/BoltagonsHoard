// Who speaks in a transcript, the names of the voices and the people whose voice is remembered on this computer.
import { call, el, node, say, twice, words } from "/kit.js";

const t = words({
  es: { heading: "Quién habla", speaker: "Voz", name: "Ponle nombre", apart: "Separar las voces", label: "Voz", working: value => `Separando las voces… ${value} %`, done: "Voces separadas. Deshacer recupera las frases de antes.", fetch: megabytes => `Descargar el modelo de voces${megabytes ? `, ${megabytes} MB` : ""}`, fetching: value => `Descargando el modelo… ${value} %`, is: label => `¿${label} es`, yes: "Sí", no: "No", failed: "No se han podido separar las voces.", renamed: count => count === 1 ? "1 frase cambiada." : `${count} frases cambiadas.`, known: "Voces conocidas", forget: "Olvidar", sure: "Olvidar para siempre", forgotten: name => `Olvidada la voz de ${name}.` },
  en: { heading: "Who is speaking", speaker: "Voice", name: "Name it", apart: "Tell the voices apart", label: "Voice", working: value => `Telling the voices apart… ${value}%`, done: "Voices told apart. Undo brings back the phrases.", fetch: megabytes => `Download the voice model${megabytes ? `, ${megabytes} MB` : ""}`, fetching: value => `Downloading the model… ${value}%`, is: label => `Is ${label}`, yes: "Yes", no: "No", failed: "The voices could not be told apart.", renamed: count => count === 1 ? "1 phrase changed." : `${count} phrases changed.`, known: "Known voices", forget: "Forget", sure: "Forget for good", forgotten: name => `The voice of ${name} is forgotten.` },
});

let timer, current = null, reload = () => {};
const model = view => view?.models.find(item => item.id === "speakers");

/** Draw the box of the open transcript. ``changed`` reloads the transcript when its phrases change. */
export async function showSpeakers(data, changed) {
  clearTimeout(timer);
  reload = changed;
  const id = data.id;
  if (current?.id !== id) current = { id, state: null };
  const [found, models] = await Promise.all([
    call(`/api/transcripts/${id}/voices`).catch(() => null), call("/api/speech/models").catch(() => null),
  ]);
  if (current.id !== id) return;
  const before = current.state;
  current.state = found?.state ?? null;
  if (before === "working" && found?.state !== "working") {
    if (found?.state === "failed") say("review-status", found.error?.message ?? t("failed"), true);
    else say("review-status", t("done"));
    return reload();
  }
  draw(data, found, model(models));
  await loadKnown();
  if (current.id === id && (found?.state === "working" || model(models)?.state === "fetching")) timer = setTimeout(() => showSpeakers(data, changed), 1200);
}

async function ask(id, path, body, message) {
  try {
    const result = await call(`/api/transcripts/${id}/voices${path}`, "POST", body);
    if (message) say("review-status", message(result));
    reload();
  } catch (error) {
    say("review-status", error.message, true);
  }
}

function draw(data, found, speech) {
  const spoken = new Map();
  for (const item of data.segments) spoken.set(item.speaker || "", (spoken.get(item.speaker || "") ?? 0) + item.end_ms - item.start_ms);
  const total = [...spoken.values()].reduce((sum, value) => sum + value, 0) || 1;
  const unnamed = spoken.size === 1 && spoken.has("");
  const rows = [...(unnamed ? [] : spoken)].filter(([name]) => name).map(([name, value]) => {
    const field = node("input", { value: name, maxLength: 80, placeholder: t("name"), id: `voice-${name}` });
    field.setAttribute("aria-label", `${t("speaker")}: ${name}`);
    field.onchange = () => ask(data.id, "/name", { speaker: name, name: field.value.trim() || name }, result => t("renamed")(result.replaced));
    return node("li", {}, field, node("progress", { max: 1, value: value / total }), node("span", { className: "meta", textContent: `${Math.round(value / total * 100)} %` }));
  });
  const maybe = (found?.voices ?? []).filter(voice => voice.maybe).map(({ label, maybe: guess }) => {
    const button = (key, path, body) => Object.assign(node("button", { type: "button", textContent: t(key) }), { onclick: () => ask(data.id, path, body) });
    return node("p", { className: "toolbar" }, node("span", { textContent: `${t("is")(label)} ${guess.name}? (${Math.round(guess.confidence * 100)} %)` }),
      button("yes", "/name", { speaker: label, name: guess.name, uri: guess.uri }), button("no", "/refuse", { speaker: label }));
  });
  let action = null;
  if (found?.state === "working") action = node("p", { className: "meta", role: "status", textContent: t("working")(Math.round(found.progress * 100)) });
  else if (found?.can && !found.installed) {
    if (speech?.state === "fetching") action = node("p", { className: "meta", role: "status", textContent: t("fetching")(Math.round(speech.progress * 100)) });
    else {
      const get = node("button", { type: "button", textContent: t("fetch")(speech ? Math.round(speech.bytes / 1e6) : 0) });
      get.onclick = async () => {
        get.disabled = true;
        await call("/api/speech/models/speakers/install", "POST", {}).catch(error => say("review-status", error.message, true));
        showSpeakers(data, reload);
      };
      action = node("div", {}, get, speech?.error ? node("p", { className: "meta", textContent: speech.error }) : null);
    }
  } else if (found?.can && !found.voices.length) {
    action = Object.assign(node("button", { type: "button", textContent: t("apart") }), { onclick: async event => {
      event.target.disabled = true;
      try { await call(`/api/transcripts/${data.id}/voices`, "POST", { label: t("label") }); showSpeakers(data, reload); } catch (error) { say("review-status", error.message, true); }
    } });
  }
  el("speakers-title").textContent = t("heading");
  // What somebody is writing is left alone.
  if (el("speakers-body").contains(document.activeElement) && document.activeElement.matches("input")) return;
  el("speakers-body").replaceChildren(...maybe, rows.length ? node("ul", { className: "voices" }, ...rows) : "", action ?? "");
  el("speakers-box").hidden = !rows.length && !maybe.length && !action;
}

async function loadKnown() {
  const { people } = await call("/api/speech/speakers/people").catch(() => ({ people: [] }));
  el("known-voices").hidden = !people.length;
  el("known-title").textContent = t("known");
  if (el("known-list").contains(document.activeElement)) return;
  el("known-list").replaceChildren(...people.map(({ id, name }) => {
    const field = node("input", { value: name, maxLength: 80 });
    field.setAttribute("aria-label", `${t("known")}: ${name}`);
    field.onchange = () => call(`/api/speech/speakers/people/${id}`, "PATCH", { name: field.value.trim() || name })
      .catch(error => say("review-status", error.message, true)).then(() => { field.blur(); loadKnown(); });
    return node("li", {}, field, twice(t("forget"), t("sure"), async () => {
      await call(`/api/speech/speakers/people/${id}`, "DELETE").then(() => say("review-status", t("forgotten")(name)), error => say("review-status", error.message, true));
      document.activeElement.blur();
      loadKnown();
    }));
  }));
}

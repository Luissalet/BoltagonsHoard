// The voices of the characters of a world: which each one speaks with, and reading with it.
import { call, el, lang, node, say, words } from "/kit.js";

const t = words({
  es: { heading: "Voces de personajes", none: "Todavía no hay ninguna.", pick: "Elegir del mundo", close: "Cerrar", search: "Buscar personaje", nobody: "Nadie con ese nombre.", hub: "El Hub no responde.", moment: "Momento", latest: "Lo último que se sabe", give: "Darle voz", play: "Escuchar", voice: "Voz", delivery: "Forma de decirlo", speed: "Ritmo", sample: "Frase de prueba", remove: "Quitar", removed: name => `Se ha quitado la voz de ${name}.`, restore: "Recuperar", female: "Voz de mujer", male: "Voz de hombre", neutral: "Voz neutra", years: age => `${age} años`, failed: "No se ha podido escuchar.",
    deliveries: { neutral: "Normal", whisper: "Susurro", murmur: "En voz baja", shout: "Grito", exclaim: "Exclamación", hurried: "Deprisa", slow: "Despacio", trembling: "Temblorosa", cold: "Fría", thought: "Pensamiento" } },
  en: { heading: "Voices of characters", none: "There are none yet.", pick: "Choose from the world", close: "Close", search: "Find a character", nobody: "Nobody with that name.", hub: "The Hub does not answer.", moment: "Moment", latest: "The latest there is", give: "Give them a voice", play: "Listen", voice: "Voice", delivery: "Delivery", speed: "Pace", sample: "Sample phrase", remove: "Remove", removed: name => `The voice of ${name} was removed.`, restore: "Restore", female: "Female voice", male: "Male voice", neutral: "Neutral voice", years: age => `${age} years old`, failed: "It could not be played.",
    deliveries: { neutral: "Plain", whisper: "Whisper", murmur: "Murmur", shout: "Shout", exclaim: "Exclaim", hurried: "Hurried", slow: "Slow", trembling: "Trembling", cold: "Cold", thought: "Thought" } },
});

const BASE = "/api/character-voices";
const HUB = "/api/family/hub/api/";
const sound = new Audio();
let people = [], open = null, voices = [], choose = () => {}, picking = false;

export const chosenCharacter = () => people.find(person => person.id === open) ?? null;
export const leaveCharacter = () => { open = null; };
export const setVoices = list => { voices = list; };

/** Voices made again of the same character and moment: the ones the person did not keep are left out. */
async function current(items) {
  const place = person => `${person.character}#${person.at?.id ?? ""}`;
  const many = [...new Set(items.filter(person => person.character && items.some(other => other !== person && place(other) === place(person))).map(person => person.character))];
  const kept = new Map(await Promise.all(many.map(async uri => {
    const world = await call(`${HUB}world?uri=${encodeURIComponent(uri)}`).catch(() => null);
    return [uri, world?.made ? new Set(world.made.flatMap(row => [row.result?.uri, row.offer?.result?.uri])) : null];
  })));
  return items.filter(person => {
    const known = kept.get(person.character);
    return !known || known.has(person.uri) || !items.some(other => other !== person && place(other) === place(person) && known.has(other.uri));
  });
}

export async function loadCharacters(id = null) {
  people = await current((await call(BASE).catch(() => ({ items: [] }))).items);
  if (id && people.some(person => person.id === id)) open = id;
  if (!chosenCharacter()) open = null;
  render();
  if (id && open) choose(chosenCharacter());
}

async function listen(person, button) {
  button.disabled = true;
  try {
    sound.src = `${BASE}/${person.id}/audio?r=${person.revision}`;
    await sound.play();
  } catch {
    const answer = await fetch(sound.src).then(reply => reply.ok ? null : reply.json()).catch(() => null);
    say("characters-status", answer?.detail?.message ?? answer?.message ?? t("failed"), true);
  } finally {
    button.disabled = false;
  }
}

async function change(person, values) {
  try {
    const fresh = await call(`${BASE}/${person.id}`, "PATCH", values);
    people = people.map(item => item.id === fresh.id ? fresh : item);
    say("characters-status", "");
    render(true);
    choose(fresh);
  } catch (error) {
    say("characters-status", error.message, true);
  }
}

async function remove(person) {
  try {
    await call(`${BASE}/${person.id}`, "DELETE");
  } catch (error) {
    return say("characters-status", error.message, true);
  }
  open = null;
  await loadCharacters();
  choose(null);
  const back = Object.assign(node("button", { type: "button", textContent: t("restore") }), {
    onclick: async () => { await call(`${BASE}/${person.id}/restore`, "POST", {}); say("characters-status", ""); loadCharacters(person.id); },
  });
  el("characters-status").replaceChildren(t("removed")(person.name) + " ", back);
}

function details(person) {
  const options = (rows, value) => rows.map(([id, label]) => node("option", { value: id, textContent: label, selected: id === value }));
  const voice = node("select", { onchange: () => change(person, { voice: voice.value }) },
    ...["female", "male", "neutral"].map(gender => node("optgroup", { label: t(gender) }, ...options(voices.filter(item => item.gender === gender).map(item => [item.id, item.name]), person.voice))));
  const delivery = node("select", { onchange: () => change(person, { delivery: delivery.value }) }, ...options(Object.entries(t("deliveries")), person.delivery));
  const shown = node("output", { value: `${person.speed.toLocaleString(lang())}×` });
  const pace = node("input", { type: "range", min: 0.7, max: 1.4, step: 0.05, value: person.speed, oninput: () => { shown.value = `${Number(pace.value).toLocaleString(lang())}×`; }, onchange: () => change(person, { speed: Number(pace.value) }) });
  const sample = node("textarea", { rows: 3, maxLength: 500, value: person.sample, onchange: () => change(person, { sample: sample.value }) });
  const reasons = [person.parts?.voice, person.parts?.temper, person.parts?.age && (/\D/.test(person.parts.age) ? person.parts.age : t("years")(person.parts.age))].filter(Boolean);
  const drop = Object.assign(node("button", { type: "button", textContent: t("remove") }), { onclick: () => remove(person) });
  return node("div", { className: "character-open" },
    node("label", {}, t("voice"), voice), node("label", {}, t("delivery"), delivery), node("label", {}, `${t("speed")} `, shown, pace), node("label", {}, t("sample"), sample),
    reasons.length ? node("p", { className: "meta", textContent: reasons.join(". ") }) : null, node("div", {}, drop));
}

function render(force = false) {
  el("characters-title").textContent = t("heading");
  el("character-pick").textContent = t(picking ? "close" : "pick");
  // What somebody is writing is left alone.
  if (!force && el("character-list").contains(document.activeElement) && document.activeElement.matches("textarea")) return;
  el("character-list").replaceChildren(...(people.length ? people.map(person => {
    const name = node("button", { type: "button", className: "character-name", textContent: person.name });
    name.setAttribute("aria-expanded", String(person.id === open));
    name.onclick = () => { open = open === person.id ? null : person.id; render(true); choose(chosenCharacter()); };
    const hear = node("button", { type: "button", textContent: t("play") });
    hear.setAttribute("aria-label", `${t("play")}: ${person.name}`);
    hear.onclick = () => listen(person, hear);
    const row = node("li", {}, name, hear, node("p", { className: "meta", textContent: [person.voice_name, person.at?.label?.[lang()] ?? person.at?.label?.es].filter(Boolean).join(" · ") }),
      person.id === open ? details(person) : null);
    Object.assign(row.dataset, { hoardThing: `hoard://boltagon/voice/${person.id}`, hoardType: "voice", hoardTitle: person.name });
    return row;
  }) : [node("li", {}, node("p", { className: "meta", textContent: t("none") }))]));
}

/* ---- choosing somebody of the world ---- */

let turn = 0;
async function search() {
  const mine = ++turn;
  const text = el("character-search").value.trim();
  const found = await call(`${HUB}world/things?type=character&q=${encodeURIComponent(text)}&limit=60`).catch(() => null);
  if (mine !== turn) return;
  if (!found) return el("character-found").replaceChildren(node("li", {}, node("p", { className: "meta", textContent: t("hub") })));
  el("character-found").replaceChildren(...(found.things.length ? found.things.map(thing => {
    const moment = thing.stages?.length > 1 ? node("select", {}, node("option", { value: "", textContent: t("latest") }),
      ...thing.stages.map(stage => node("option", { value: stage.at, textContent: stage.label?.[lang()] ?? stage.label?.es ?? stage.at }))) : null;
    moment?.setAttribute("aria-label", t("moment"));
    const give = node("button", { type: "button", textContent: t("give") });
    give.onclick = () => create(thing, moment?.value ?? "", give);
    return node("li", {}, node("span", {}, node("strong", { textContent: thing.title }), thing.project ? node("span", { className: "meta", textContent: ` ${thing.project.title}` }) : null), give, moment);
  }) : [node("li", {}, node("p", { className: "meta", textContent: t("nobody") }))]));
}

/** The card of the character: from its app, or what the Hub remembers of them when their app is closed. */
async function card(thing, moment) {
  const uri = thing.uri + (moment ? `#at:${moment}` : "");
  try {
    const data = await call(`${HUB}things/material?uri=${encodeURIComponent(uri)}&type=character/json,data/json`);
    return { uri, card: data.json ?? {} };
  } catch (error) {
    const stage = thing.stages?.find(item => item.at === moment);
    const values = moment ? (await call(`${HUB}world?uri=${encodeURIComponent(thing.uri)}`)).thing.stages.find(item => item.at === moment)?.values : thing.values;
    if (!values) throw error;
    return { uri, card: { name: thing.title, uri: thing.uri, project: thing.project?.title, at: stage ? { id: stage.at, label: stage.label, order: stage.order } : null,
      traits: Object.fromEntries(Object.entries(values).map(([part, said]) => [part, { values: said }])) } };
  }
}

async function create(thing, moment, button) {
  button.disabled = true;
  try {
    const found = await card(thing, moment);
    const made = await call(BASE, "POST", { character: found.card, source: found.uri });
    call(`${HUB}world/made`, "POST", { result: { uri: made.uri, type: "voice", title: made.name }, from: found.uri, reads: ["voice", "age", "temper"] }).catch(() => {});
    say("characters-status", "");
    picking = false;
    el("character-picker").hidden = true;
    loadCharacters(made.id);
  } catch (error) {
    say("characters-status", error.message, true);
    button.disabled = false;
  }
}

export function mountCharacters(chosen) {
  choose = chosen;
  el("character-pick").onclick = () => {
    picking = !picking;
    el("character-picker").hidden = !picking;
    el("character-pick").textContent = t(picking ? "close" : "pick");
    el("character-search").placeholder = t("search");
    el("character-search").setAttribute("aria-label", t("search"));
    say("characters-status", "");
    if (picking) { search(); el("character-search").focus(); }
  };
  let typed;
  el("character-search").oninput = () => { clearTimeout(typed); typed = setTimeout(search, 200); };
}

export function renderCharacters() {
  el("character-search").placeholder = t("search");
  render();
}

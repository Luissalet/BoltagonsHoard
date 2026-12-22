/** The characters of a world and the voice each one speaks with. Choosing one reads with their voice. */
import { asThing, call, el, iconButton, locale, node, say, state, t, toast } from "/core.js";
import { copy as reading } from "/reading-voices.js";

const base = "/api/character-voices";
const sound = new Audio();
let people = [];
let open = null;
let voices = [];
let onChoose = () => {};

export const chosenCharacter = () => people.find(person => person.id === open) ?? null;
const moment = person => person.at?.label?.[locale] ?? person.at?.label?.es;

/** Voices made again of the same character and moment: the ones the person did not keep are left out of the list. */
async function current(items) {
  const place = person => `${person.character}#${person.at?.id ?? ""}`;
  const many = [...new Set(items.filter(person => person.character && items.some(other => other !== person && place(other) === place(person))).map(person => person.character))];
  const kept = new Map(await Promise.all(many.map(async uri => {
    const world = await fetch(`/api/family/hub/api/world?uri=${encodeURIComponent(uri)}`).then(reply => reply.json()).catch(() => null);
    return [uri, world?.ok ? new Set(world.made.flatMap(row => [row.result?.uri, row.offer?.result?.uri])) : null];
  })));
  return items.filter(person => {
    const known = kept.get(person.character);
    return !known || known.has(person.uri) || !items.some(other => other !== person && place(other) === place(person) && known.has(other.uri));
  });
}

export async function loadCharacters(id = null) {
  people = await current((await call(base, "GET").catch(() => ({ items: [] }))).items);
  if (id && people.some(person => person.id === id)) open = id;
  if (!chosenCharacter()) open = null;
  render();
  if (id && open) onChoose(chosenCharacter());
}

async function listen(person, button) {
  button.classList.add("waiting");
  try {
    sound.src = `${base}/${person.id}/audio?r=${person.revision}`;
    await sound.play();
  } catch {
    // The sound element does not say why; the service does.
    const answer = await fetch(sound.src).then(reply => reply.ok ? null : reply.json()).catch(() => null);
    say("listen-new-status", (locale === "es" ? answer?.details?.message_es : answer?.message) ?? t("failed"), true);
  } finally {
    button.classList.remove("waiting");
  }
}

function row(person) {
  const choose = node("button", { type: "button", className: "h-fila", onclick: () => { open = open === person.id ? null : person.id; render(); onChoose(chosenCharacter()); } },
    node("b", { textContent: person.name }), node("small", { className: "h-crece", textContent: [person.voice_name, moment(person)].filter(Boolean).join(", ") }));
  choose.setAttribute("aria-pressed", String(person.id === open));
  asThing(choose, person.uri, person.name, "voice");
  const hear = iconButton("play", `${t("listen")}: ${person.name}`, () => listen(person, hear));
  hear.disabled = !state.voices;
  return node("li", {}, choose, hear);
}

const field = (label, control) => node("label", { className: "h-dato" }, node("span", { textContent: label }), control);
const options = (rows, value) => rows.map(([id, label]) => node("option", { value: id, textContent: label, selected: id === value }));

function details(person) {
  const words = reading[locale];
  const voice = node("select", { className: "h-sel", onchange: () => change(person, { voice: voice.value }) },
    ...["female", "male", "neutral"].map(gender => node("optgroup", { label: t(`${gender}Voice`) }, ...options(voices.filter(item => item.gender === gender).map(item => [item.id, item.name]), person.voice))));
  const delivery = node("select", { className: "h-sel", onchange: () => change(person, { delivery: delivery.value }) }, ...options(Object.entries(words.deliveries), person.delivery));
  const pace = node("input", { type: "range", className: "h-des", min: 0.7, max: 1.4, step: 0.05, value: person.speed, oninput: () => { shown.value = `${Number(pace.value).toLocaleString(locale)}×`; }, onchange: () => change(person, { speed: Number(pace.value) }) });
  const shown = node("output", { value: `${person.speed.toLocaleString(locale)}×` });
  const sample = node("textarea", { className: "h-campo", rows: 3, maxLength: 500, value: person.sample, onchange: () => change(person, { sample: sample.value }) });
  const made = document.createElement("hoard-made-from");
  made.setAttribute("uri", person.uri);
  const reasons = [person.parts.voice, person.parts.temper, person.parts.age && (/\D/.test(person.parts.age) ? person.parts.age : t("yearsOld")(person.parts.age))].filter(Boolean);
  const phrase = field(words.text, sample);
  phrase.classList.add("top");
  return [field(t("voice"), voice), field(words.delivery, delivery), field(t("speed"), node("span", { className: "with-value wide" }, pace, shown)), phrase,
    reasons.length ? node("p", { className: "h-sub from-card", textContent: reasons.join(". ") }) : null, made,
    node("div", { className: "h-pie tight" }, node("button", { type: "button", className: "h-btn h-btn-0 h-btn-x", textContent: t("remove"), onclick: () => remove(person) }))].filter(Boolean);
}

async function change(person, values) {
  try {
    const fresh = await call(`${base}/${person.id}`, "PATCH", values);
    people = people.map(item => item.id === fresh.id ? fresh : item);
    render();
    onChoose(fresh);
  } catch (error) {
    say("listen-new-status", error.message, true);
  }
}

async function remove(person) {
  await call(`${base}/${person.id}`, "DELETE");
  open = null;
  await loadCharacters();
  onChoose(null);
  toast(t("voiceRemoved")(person.name), t("restore"), async () => { await call(`${base}/${person.id}/restore`, "POST", {}); loadCharacters(person.id); });
}

async function pick() {
  const found = await window.hoardWorld?.pick({ type: "character", reads: ["voice", "age", "temper"] });
  if (!found) return;
  try {
    const made = await call(base, "POST", { character: found.card, source: found.uri });
    window.hoardWorld.made({ uri: made.uri, type: "voice", title: made.name }, found.uri, { reads: ["voice", "age", "temper"] }).catch(() => {});
    say("listen-new-status", "");
    loadCharacters(made.id);
  } catch (error) {
    say("listen-new-status", error.message, true);
  }
}

export function leaveCharacter() {
  open = null;
}

export function renderCharacters(known = voices) {
  voices = known;
  render();
}

function render() {
  const focus = document.activeElement?.closest?.("#character-open") ? [...el("character-open").querySelectorAll("select, input, textarea")].indexOf(document.activeElement) : -1;
  el("character-list").replaceChildren(...people.map(row));
  const person = chosenCharacter();
  el("character-open").hidden = !person;
  el("character-open").replaceChildren(...(person ? details(person) : []));
  if (focus >= 0) el("character-open").querySelectorAll("select, input, textarea")[focus]?.focus({ preventScroll: true });
}

export function mountCharacters(choose) {
  onChoose = choose;
  el("character-pick").onclick = pick;
  document.addEventListener("hoard-world-changed", () => loadCharacters());
  document.addEventListener("hoard-converted", () => loadCharacters());
}

import { LiveDictation, wavBlob } from "/live-dictation.js";
import { call, client, copyText, draft, el, locale, menu, node, say, state, t } from "/core.js";
import { deliver, placeEntries, placeName, rememberPlace, understand } from "/deliver.js";
import { loadRecent } from "/library.js";
import { Meter } from "/wave.js";

let meter;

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
  draft.keep("note", text.trim() ? { text, id: note.id } : null);
  el("note-copy").disabled = !text.trim();
  el("note-undo").disabled = !note.history.length;
  el("note-style").disabled = !text.trim() || note.busy || Boolean(note.live);
  el("note-new").disabled = Boolean(note.live) || (!text && !note.id);
  el("note-take").disabled = !text.trim() || Boolean(note.live);
  el("note-open").hidden = !note.id;
  if (note.id) el("note-open").href = `#/t/${note.id}`;
  el("mic").setAttribute("aria-pressed", String(Boolean(note.live)));
  el("mic-label").textContent = t(note.live ? "micStop" : "micStart");
  if (state.page === "dictar") el("footer-count").textContent = t("words")(text.trim().split(/\s+/).filter(Boolean).length);
  el("capture-state").textContent = t(note.phase ?? "idle");
  el("capture-help").textContent = t(note.live ? "helpOn" : "help");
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

/** The note as another app receives it: the kept dictation by its address, or its words when it is not kept. */
async function noteThing() {
  const text = el("note-text").value.trim();
  await saveNote();
  const title = text.split("\n")[0].slice(0, 80);
  return note.id ? { uri: `hoard://boltagon/transcript/${note.id}`, title } : { text, title };
}

async function take(place) {
  el("note-order").hidden = true;
  if (!el("note-text").value.trim()) return say("note-status", t("nothingToTake"), true);
  say("note-status", t("takingTo")(placeName(place), place.app_name));
  const job = await deliver(await noteThing(), place);
  say("note-status", job?.state === "done" ? t("takenTo")(placeName(place), place.app_name) : "");
}

/** An order with one clear destination is done; the others are asked in the note, without stopping the dictation. */
function offer(order) {
  const strip = el("note-order");
  const go = async place => {
    if (order.choices.length > 1) rememberPlace(order.phrase, place);
    const again = await understand(el("note-text").value);
    if (again.found) setNote(again.rest);
    await note.finishing;
    if (note.live) await finishNote();
    take(place);
  };
  strip.replaceChildren(node("span", { className: "h-crece", textContent: t("takeWhere") }),
    ...order.choices.slice(0, 4).map(place => node("button", { type: "button", className: "h-btn h-btn-s", textContent: `${placeName(place)}, ${place.app_name}`, onclick: () => go(place) })),
    node("button", { type: "button", className: "h-btn h-btn-0 h-btn-s", textContent: t("leaveIt"), onclick: () => { strip.hidden = true; } }));
  strip.hidden = false;
}

async function addPhrase(phrase) {
  const said = phrase.text.trim();
  if (!said) return;
  note.phrases.push({ start_ms: phrase.start_ms, end_ms: Math.max(phrase.start_ms + 1, phrase.end_ms), text: said, language: phrase.language });
  const order = settings.commands ? await understand(said) : { found: false };
  if (!order.found) return writePhrase(phrase, said);
  const whole = order.sentence && (order.rest || el("note-text").value.trim());
  if (!whole) await writePhrase(phrase, said);
  else if (order.rest) await writePhrase(phrase, order.rest);
  if (!whole || !order.destination) return offer(order);
  // The note is finished and kept before it leaves. This phrase is part of that work, so nothing here waits for it.
  const ended = note.live ? finishNote() : note.finishing;
  Promise.resolve(ended).then(() => take(order.destination));
}

async function writePhrase(phrase, said) {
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

export async function toggleMic() {
  if (note.phase === "opening" || note.phase === "finishing") return;
  if (note.live) return finishNote();
  const live = new LiveDictation({ language: settings.language, vocabulary: settings.vocabulary, pauseMs: settings.pause_ms });
  const offset = note.blocks.length * 50;
  live.addEventListener("level", ({ detail }) => {
    meter.push(detail.level, detail.speaking);
    if (note.phase === "listening") el("capture-state").textContent = `${t("listening")}, ${Math.floor((offset + detail.at) / 60000)}:${String(Math.floor((offset + detail.at) / 1000) % 60).padStart(2, "0")}`;
  });
  live.addEventListener("partial", ({ detail }) => { el("note-partial").textContent = detail.text; });
  live.addEventListener("phrase", ({ detail }) => {
    const phrase = { ...detail, start_ms: detail.start_ms + offset, end_ms: detail.end_ms + offset };
    note.work = note.work.then(() => addPhrase(phrase));
  });
  live.addEventListener("missed", () => say("note-status", t("missed"), true));
  live.addEventListener("lost", () => { say("note-status", t("micLost"), true); finishNote(); });
  document.dispatchEvent(new Event("boltagon-dictating"));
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

function finishNote() {
  if (note.live && note.phase !== "finishing") note.finishing = endNote(note.live);
  return note.finishing;
}

async function endNote(live) {
  note.phase = "finishing";
  renderNote();
  await live.stop();
  await note.work;
  note.blocks = note.blocks.concat(live.blocks);
  note.live = null;
  note.phase = null;
  meter.clear();
  renderNote();
  const text = el("note-text").value.trim();
  if (text && settings.auto_copy) await copyText(text, "note-status");
  await saveNote();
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
  el("note-order").hidden = true;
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

export function mountDictation() {
  meter = new Meter(el("level"));
  const left = draft.read("note");
  if (left?.text) {
    el("note-text").value = left.text;
    note.id = left.id ?? null;
  }
  // On a phone the language is chosen once, with the other preferences, and the bar keeps what is done with a note.
  const phone = matchMedia("(max-width: 760px)");
  const placeLanguage = () => phone.matches ? el("language-slot").append(el("note-language")) : el("note-style").before(el("note-language"));
  phone.addEventListener("change", placeLanguage);
  placeLanguage();
  el("mic").onclick = toggleMic;
  el("note-copy").onclick = () => copyText(el("note-text").value.trim(), "note-status");
  el("note-undo").onclick = () => { if (note.history.length) setNote(note.history.pop(), false); };
  el("note-new").onclick = newNote;
  el("note-take").onclick = async event => {
    const button = event.currentTarget;
    const entries = await placeEntries(null, noteThing).catch(() => []);
    entries.length ? menu(button, entries) : say("note-status", t("noHub"), true);
  };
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
    if (event.code !== "Space" || !event.ctrlKey || event.repeat || state.page !== "dictar") return;
    event.preventDefault();
    toggleMic();
  });
  addEventListener("beforeunload", event => { if (note.live) event.preventDefault(); });
  client.request("/api/dictation/preferences").then(value => { settings = value; renderSettings(); }, () => {});
}

export function renderDictation() {
  el("note-text").placeholder = t("placeholder");
  el("orders").replaceChildren(...t("ordersList").flatMap(([order, result]) => [node("dt", { textContent: order }), node("dd", { textContent: result })]));
  renderSettings();
  renderNote();
}

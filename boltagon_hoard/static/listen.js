/** The Listen page: the list in the order it is heard, everything that is kept, and one reading with its text. The player is
 *  the family's (`<hoard-player>`); what is kept on this device and the places sent later go through `hoardOffline`. */
import { asThing, byDay, call, clock, draft, el, facts, iconButton, locale, menu, node, say, sendFile, state, t, toast } from "/core.js";
import { chosenCharacter, leaveCharacter, loadCharacters, mountCharacters, renderCharacters } from "/characters.js";
import { showPlaces } from "/deliver.js";

const open = { data: null, timer: null };
const list = { items: [], left_ms: 0, settings: {}, forecast: {}, kept: new Map(), keeping: null, chosen: null, hurried: new Set() };
const WORKING = ["queued", "speaking", "writing"];
const working = data => WORKING.includes(data?.state);
const pending = data => working(data) || data?.state === "waiting";
const path = id => `/api/listening/${id ?? open.data.id}`;
const off = () => window.hoardOffline;
const key = id => `audio:${id}`;
const mark = item => `${item.revision}-${item.duration_ms}`;
const local = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const device = /Android|iPhone|iPad|Mobile/.test(navigator.userAgent) ? "phone" : "pc";
/** The whole sound; `m4a` takes a tenth of the space, for anything that has to travel. */
const soundOf = (data, small = !local) => `${path(data.id)}/audio?r=${mark(data)}${small && data.kind !== "sound" ? "&format=m4a" : ""}`;
const player = () => el("listen-player");
let voices = [];
let onVoices = () => {};
let listTimer;

/* ---- where somebody was, also while it cannot be sent ---- */

const DAY = 86400;
const places = () => { try { return JSON.parse(localStorage.getItem("boltagon.places")) ?? {}; } catch { return {}; } };

function notePlace(id, { at = null, finished = false }) {
  const when = Date.now() / 1000, all = places();
  all[id] = { when, at_ms: finished || at === null ? 0 : Math.round(at * 1000), finished };
  for (const [other, place] of Object.entries(all)) if (place.when < when - 30 * DAY) delete all[other];
  try { localStorage.setItem("boltagon.places", JSON.stringify(all)); } catch { /* a private window */ }
}

/** An answer that is older than what was heard on this device (one that was kept, or before the place was sent) gets its place. */
function here(item) {
  const mine = item && places()[item.id];
  if (!mine || mine.when <= (item.place_at ?? 0)) return item;
  const length = item.duration_ms ?? item.length_ms ?? 0, position_ms = Math.min(mine.at_ms, length || mine.at_ms);
  return { ...item, position_ms, finished: mine.finished, place_at: mine.when, place_by: device, queued: item.queued && !mine.finished, left_ms: Math.max(0, length - position_ms) };
}

/** What could not leave before the page was closed leaves when there is somebody to take it. */
const brought = new Set();
function bringPlaces(items) {
  if (!off()?.online) return;
  for (const item of items) {
    const mine = places()[item.id], turn = `${item.id}:${mine?.when}`;
    if (!mine || mine.when <= (item.place_at ?? 0) + 1 || brought.has(turn)) continue;
    brought.add(turn);
    off().send(`${path(item.id)}/place`, { body: { at: mine.at_ms / 1000, ...(mine.finished ? { finished: true } : {}), device }, key: `place:${item.id}`, title: t("lastPlace") }).catch(() => {});
  }
}

const reading = async id => here(await call(path(id), "GET"));

/* ---- the list ---- */

const minutes = ms => { const total = Math.max(1, Math.round(ms / 60000)); return total < 60 ? `${total} min` : `${Math.floor(total / 60)} h${total % 60 ? ` ${total % 60} min` : ""}`; };

export async function loadReadings() {
  clearTimeout(listTimer);
  const query = el("listen-search").value.trim();
  const [found, queue] = await Promise.all([
    call(`/api/listening?limit=200&query=${encodeURIComponent(query)}`, "GET").catch(() => ({ items: [], total: 0 })),
    call("/api/listening/queue", "GET").catch(() => null),
  ]);
  found.items = found.items.map(here);
  if (queue) {
    bringPlaces([...queue.items, ...queue.heard ?? []]);
    const items = queue.items.map(here).filter(item => !item.finished);
    Object.assign(list, queue, { items, left_ms: items.reduce((sum, item) => sum + (item.left_ms ?? 0), 0) });
  }
  await readKept();
  drawQueue(query);
  const rest = query ? found.items : found.items.filter(item => !item.queued);
  el("listen-list").replaceChildren(...byDay(rest, item => readingRow(item), "updated_at"));
  el("rest-title").hidden = !rest.length || Boolean(query) || !list.items.length;
  el("listen-empty").hidden = found.items.length > 0;
  el("listen-empty").textContent = t(query ? "noReadingMatches" : "noReadings");
  if (from.things.length) drawThings();
  if (state.page === "escuchar") {
    el("footer-count").textContent = t("countReadings")(found.total, clock(found.items.reduce((sum, item) => sum + (item.duration_ms ?? 0), 0)));
    if (list.items.some(pending)) listTimer = setTimeout(loadReadings, list.items.some(working) ? 1500 : 6000);
  }
  keepList();
  return [...list.items, ...found.items];
}

export const newestReading = async () => (await loadReadings())[0];

function drawQueue(query = "") {
  const { items, forecast, settings } = list;
  el("queue-part").hidden = !items.length || Boolean(query);
  if (!items.length) return;
  el("queue-total").textContent = minutes(list.left_ms);
  const inTime = list.chosen && new Map(list.chosen.items.map(item => [item.id, item]));
  el("queue-list").replaceChildren(...items.map((item, index) => {
    const row = readingRow(item, true);
    row.classList.toggle("left-out", Boolean(inTime) && !inTime.has(item.id));
    row.draggable = true;
    row.ondragstart = event => { event.dataTransfer.setData("application/x-boltagon-order", item.id); event.dataTransfer.effectAllowed = "copyMove"; };
    row.ondragover = event => { if (event.dataTransfer.types.includes("application/x-boltagon-order")) { event.preventDefault(); row.classList.add("drop-here"); } };
    row.ondragleave = () => row.classList.remove("drop-here");
    row.ondrop = event => { const id = event.dataTransfer.getData("application/x-boltagon-order"); row.classList.remove("drop-here"); if (id) { event.preventDefault(); event.stopPropagation(); move(id, index); } };
    row.onkeydown = event => { const step = { ArrowUp: -1, ArrowDown: 1 }[event.key]; if (event.altKey && step) { event.preventDefault(); move(item.id, index + step, true); } };
    const more = iconButton("puntos", `${t("rowActions")}: ${item.title}`, () => menu(more, [
      [t("moveFirst"), () => move(item.id, 0), index === 0], [t("moveUp"), () => move(item.id, index - 1), index === 0], [t("moveDown"), () => move(item.id, index + 1), index === items.length - 1],
      [t("takeOut"), () => takeOut(item)],
    ]), "h-btn h-btn-0 h-btn-i row-more");
    row.append(more);
    return row;
  }));
  const fits = list.chosen;
  const lines = [];
  if (fits) lines.push(fits.items.length ? t("fitsIn")(fits.items.length, minutes(fits.ms), minutes(fits.minutes * 60000)) : t("nothingFits"));
  if (forecast.pending && !forecast.voices) lines.push(t("noVoices"));
  else if (forecast.late?.length) lines.push(t("lateFor")(forecast.late.length));
  else if (forecast.pending) lines.push(forecast.waiting_for_quiet ? t("whenQuiet")(forecast.pending) : t("readyAt")(forecast.pending, hour(forecast.ready_at)));
  say("queue-note", lines.join(" "), Boolean(forecast.late?.length));
  if (document.activeElement !== el("queue-by")) el("queue-by").value = settings.ready_by ?? "";
  el("queue-mode").value = settings.when ?? "free";
  drawKeep();
}

const hour = iso => { const when = new Date(iso); return when.toLocaleString(locale === "es" ? "es-ES" : "en-GB", { ...(when.toDateString() === new Date().toDateString() ? {} : { weekday: "short" }), hour: "2-digit", minute: "2-digit" }); };

function readingRow(item, queued = false) {
  const started = item.position_ms > 3000 && item.duration_ms && !item.finished;
  const share = working(item) ? item.done / Math.max(1, item.total) : started ? item.position_ms / item.duration_ms : null;
  const bar = share === null ? null : node("span", { className: working(item) ? "h-prog" : "h-prog h-neutro" });
  bar?.style.setProperty("--v", share);
  const failed = ["error", "cancelled"].includes(item.state);
  const small = working(item) ? null : failed ? { className: "bad", textContent: t(item.state === "error" ? "failedShort" : "cancelled") }
    : item.state === "waiting" ? { textContent: `~${minutes(item.length_ms)}` } : { textContent: item.finished ? t("heard") : started ? `−${clock(item.duration_ms - item.position_ms)}` : clock(item.duration_ms) };
  const kept = list.kept.get(item.id);
  const link = node("a", { className: "h-fila", href: `#/escuchar/${item.id}`, title: item.excerpt }, node("span", { className: "h-crece", textContent: item.title }), bar,
    kept?.whole ? node("i", { className: "kept", title: t("keptHere") }) : null, small ? node("small", small) : null);
  asThing(link, item.uri, item.title, "audio");
  if (item.id === state.id) link.setAttribute("aria-current", "true");
  return node("li", { className: queued ? "queued" : "" }, link);
}

async function change(run) {
  try { Object.assign(list, await run()); drawQueue(); if (list.chosen) await choose(); }
  catch (error) { toast(error.message); }
  loadReadings();
}

function move(id, to, focus = false) {
  const ids = list.items.map(item => item.id).filter(other => other !== id);
  ids.splice(Math.max(0, Math.min(to, ids.length)), 0, id);
  list.items.sort((a, b) => ids.indexOf(a.id) - ids.indexOf(b.id));
  drawQueue();
  if (focus) el("queue-list").querySelector(`[href="#/escuchar/${id}"]`)?.focus();
  change(() => call("/api/listening/queue/arrange", "POST", { order: ids }));
}

function takeOut(item) {
  const order = list.items.map(other => other.id);
  change(() => call(`/api/listening/queue/${item.id}`, "DELETE"));
  toast(t("takenOut"), t("restore"), () => change(async () => { await call(`/api/listening/queue/${item.id}`, "POST"); return call("/api/listening/queue/arrange", "POST", { order }); }));
}

/** What fits in a while. Without a connection it is worked out here, whole things only. */
async function choose() {
  const wanted = Number(el("queue-fit").value);
  if (!wanted) { list.chosen = null; return drawQueue(); }
  const rate = player().rate ?? 1;
  list.chosen = await call(`/api/listening/queue/fit?minutes=${wanted}&rate=${Math.min(3, Math.max(0.5, rate))}`, "GET").catch(() => {
    let left = wanted * 60000;
    const items = list.items.filter(item => item.state === "done" && item.left_ms / rate <= left && (left -= item.left_ms / rate, true));
    return { minutes: wanted, ms: wanted * 60000 - left, items: items.map(item => ({ id: item.id, title: item.title, from_ms: item.position_ms, ms: item.left_ms / rate, ready: true })) };
  });
  drawQueue();
}

const asQueue = () => (list.chosen ? list.chosen.items : list.items.filter(item => item.state !== "error" && item.state !== "cancelled"))
  .map(item => ({ id: item.id, title: item.title, ...(item.until_ms ? { until: item.until_ms / 1000 } : {}) }));

async function playList() {
  const queue = asQueue();
  if (!queue.length) return;
  player().queue = queue;
  open.follow = true;
  const first = queue[0];
  const data = await reading(first.id).catch(error => { toast(error.message); return null; });
  if (!data) return;
  await player().load(trackOf(data), { at: placeOf(data), until: first.until ?? null, play: true });
  location.hash = `#/escuchar/${first.id}`;
}

/* ---- on this device, for when there is no connection ---- */

const keeps = () => localStorage.getItem("boltagon.keepList") === "1";

async function readKept() {
  if (!off()) return;
  const kept = await off().kept().catch(() => []);
  list.kept = new Map(kept.filter(item => item.key.startsWith("audio:")).map(item => [item.key.slice(6), item]));
}

function drawKeep(progress = null) {
  el("queue-keep").hidden = !off();
  el("queue-keep").setAttribute("aria-pressed", String(keeps()));
  if (!off() || !keeps()) return say("queue-kept", list.keepError ?? "", Boolean(list.keepError));
  const ready = list.items.filter(item => item.state === "done");
  const whole = list.items.filter(item => list.kept.get(item.id)?.whole);
  const size = whole.reduce((sum, item) => sum + (list.kept.get(item.id).bytes ?? 0), 0);
  say("queue-kept", list.keepError ?? (progress ? t("keepingNow")(progress.title, Math.round(progress.share * 100))
    : t("keptCount")(whole.length, list.items.length, `${Math.max(1, Math.round(size / 1e6)).toLocaleString(locale)} MB`)), Boolean(list.keepError));
  if (whole.length < ready.length && !list.keeping && !list.keepError) keepList();
}

/** One at a time, in the order they are heard: what is at the front is worth more if the train leaves. */
function keepList() {
  if (!off() || !keeps() || list.keeping) return list.keeping;
  // Whoever wants it with them is about to leave: what was waiting for a quiet moment is prepared now.
  for (const item of list.items.filter(item => item.state === "waiting" && item.kind === "text" && !list.hurried.has(item.id))) {
    list.hurried.add(item.id);
    call(`${path(item.id)}/ahead`, "POST", { start: 0 }).catch(() => list.hurried.delete(item.id));
  }
  list.keeping = (async () => {
    list.keepError = null;
    try {
      for (const item of list.items) {
        const had = list.kept.get(item.id);
        if (item.state !== "done" || !keeps() || had?.whole && had.revision === mark(item)) continue;
        await call(path(item.id), "GET");                      // its text and its marks stay too
        const answer = await off().keep(key(item.id), soundOf(item, true), { revision: mark(item), meta: { title: item.title }, progress: (have, of) => drawKeep({ title: item.title, share: of ? have / of : 0 }) });
        if (!answer.ok) {
          list.keepError = answer.reason === "space" ? t("noSpace") : null;
          if (!list.keepError) setTimeout(keepList, 15000);       // a long one is still being written, or the line was lost: it goes on from there
          break;
        }
        await readKept();
      }
      const recent = Object.entries(places()).filter(([, place]) => place.when > Date.now() / 1000 - 2 * DAY).map(([id]) => id);      // to hear again
      const wanted = new Set([...list.items.map(item => item.id), player().track?.id, ...recent]);
      for (const id of list.kept.keys()) if (!wanted.has(id)) await off().release(key(id));
      await readKept();
    } catch { /* no connection now: the next look at the list goes on */ }
    list.keeping = null;
    for (const row of el("queue-list").querySelectorAll("a")) {
      const id = row.getAttribute("href").split("/").pop();
      if (list.kept.get(id)?.whole && !row.querySelector(".kept")) row.querySelector(".h-crece").after(node("i", { className: "kept", title: t("keptHere") }));
    }
    const whole = list.items.filter(item => list.kept.get(item.id)?.whole).length;
    el("queue-kept").textContent = keeps() ? list.keepError ?? t("keptCount")(whole, list.items.length, `${Math.max(1, Math.round([...list.kept.values()].reduce((sum, item) => sum + (item.bytes ?? 0), 0) / 1e6)).toLocaleString(locale)} MB`) : "";
  })();
  return list.keeping;
}

async function toggleKeep() {
  localStorage.setItem("boltagon.keepList", keeps() ? "0" : "1");
  list.keepError = null;
  if (keeps()) { navigator.storage?.persist?.(); await list.keeping; keepList(); }
  else { await list.keeping; for (const id of list.kept.keys()) await off().release(key(id)); await readKept(); drawQueue(); }
  drawKeep();
}

/* ---- one reading ---- */

const placeOf = data => (data.finished ? 0 : data.position_ms / 1000);

/** Ten references in a row are one line, not ten. */
const together = skipped => skipped.reduce((out, item) => {
  const last = out.at(-1);
  if (last?.kind === item.kind && last.before === item.before && item.text.length < 40) last.text += `  ${item.text}`; else out.push({ ...item });
  return out;
}, []);

function trackOf(data) {
  const names = { a: data.voice_name, b: voices.find(voice => voice.id === data.voice_b)?.name ?? data.voice_b };
  const ready = data.state === "done";
  return {
    id: data.id, title: data.title, by: data.kind === "sound" ? data.source?.app_name ?? "" : data.voice_name, lang: data.lang, key: key(data.id), revision: data.revision,
    src: ready ? soundOf(data) : null, seconds: (data.duration_ms ?? 0) / 1000,
    chapters: (data.chapters ?? []).map(chapter => ({ at: chapter.start_ms / 1000, title: chapter.title })),
    lines: data.lines.map(line => ({ text: line.text, kind: line.kind, paragraph: line.paragraph, refs: line.refs, who: names[line.speaker] ?? line.speaker, ...(line.start_ms === undefined ? {} : { at: line.start_ms / 1000, to: line.end_ms / 1000 }) })),
    skipped: together(data.skipped), marks: data.marks, ...(ready ? {} : { clip: index => clipOf(data.id, index) }),
  };
}

/** While it is being prepared each sentence is a file of its own, and the one somebody is waiting for goes first. */
async function clipOf(id, index) {
  const data = open.data?.id === id ? open.data : await reading(id);
  const line = data.lines[index];
  if (line?.state === "ready") return { url: line.url, pause: line.pause_ms };
  if (open.asked !== `${id}:${index}`) {
    open.asked = `${id}:${index}`;
    await call(`${path(id)}/ahead`, "POST", { start: index }).catch(() => {});
    refresh();
  }
  return null;
}

export async function showListening(id, at = null, character = null) {
  loadReadings();
  loadVoices();
  el("listen-new").hidden = Boolean(id);
  el("listen-open").hidden = el("listen-tools").hidden = !id;
  el("voice-tools").hidden = Boolean(id);
  if (!id) {
    loadCharacters(character);
    findThings();
    return paint();
  }
  try {
    const data = await reading(id);
    if (state.id !== id) return;
    const playing = player().track?.id === id;
    if (open.data?.id !== id) { say("listen-status", ""); editText(false); }
    open.data = data;
    // What is sounding goes on until something else is played: opening a text to read it does not stop it.
    if (!playing && !player().playing) await player().load(trackOf(data), { at: at === null ? placeOf(data) : at / 1000 });
    else if (playing && at !== null) player().seek(at / 1000);
    else if (playing) player().update(changes(data));
    show(data);
  } catch (error) {
    say("listen-status", error.message, true);
  }
}

const changes = data => { const { id: _, key: __, ...rest } = trackOf(data); if (player().track?.src) delete rest.src; return rest; };

function show(data) {
  open.data = data;
  clearTimeout(open.timer);
  open.reading = undefined;
  if (document.activeElement !== el("listen-title")) el("listen-title").value = data.title;
  el("listen-voice").value = data.voice;
  el("listen-voice").closest("label").hidden = el("listen-edit").hidden = data.kind === "sound";
  document.querySelector("#view-escuchar").dataset.hoardThing = data.uri;
  el("listen-meta").replaceChildren(...facts([
    [t("length"), data.duration_ms ? clock(data.duration_ms) : `~${minutes(data.length_ms)}`], [t("language"), t(data.lang.startsWith("en") ? "english" : "spanish")],
    [t("from_"), data.source?.title ?? data.source?.uri?.split("/")[2]], [t("lastPlace"), data.place_by && data.position_ms ? t("placeBy")(clock(data.position_ms), data.place_by) : null],
  ]));
  el("listen-source").hidden = !data.source?.uri;
  el("listen-queued").textContent = t(data.queued ? "takeOut" : "putIn");
  el("listen-skipped").hidden = !data.skipped.length;
  el("listen-skipped").textContent = t("seeSkipped")(data.skipped.length);
  showPlaces("listen-places", data.state === "done" ? data.uri : null, () => open.data.title);
  el("listen-progress").hidden = !pending(data);
  el("listen-progress").querySelector(".h-prog").style.setProperty("--v", data.done / Math.max(1, data.total));
  el("listen-progress").querySelector("span").textContent = data.state === "waiting" ? t(voices.length && !state.voices ? "noVoices" : "waitsForQuiet") : t("preparing")(data.done, data.total);
  el("listen-cancel").hidden = data.state === "waiting";
  el("listen-now").hidden = data.state !== "waiting" || data.kind !== "text";
  el("listen-problem").hidden = !["error", "cancelled"].includes(data.state);
  el("listen-problem").querySelector("p").textContent = data.state === "cancelled" ? t("readingCancelled")
    : (locale === "es" ? data.error?.message_es : data.error?.message) ?? t("readingError");
  el("listen-download").replaceChildren(...[["mp3", "MP3"], ["m4a", "M4A"], ["m4b", "M4B"], ["opus", "Opus"], ["wav", "WAV"], ["srt", "SRT"], ["md", "Markdown"], ["txt", "TXT"]].map(([format, label]) => {
    const link = node("a", { className: "h-btn h-btn-s", href: `${path()}/file?format=${format}`, download: "", textContent: label });
    link.setAttribute("aria-disabled", String(!["md", "txt"].includes(format) && (data.state !== "done" || (format !== "srt" && !data.formats.includes(format)))));
    return link;
  }));
  drawMarks(data);
  if (pending(data)) open.timer = setTimeout(refresh, working(data) ? 1000 : 5000);
  paint();
}

async function refresh() {
  clearTimeout(open.timer);
  const id = open.data?.id;
  if (!id) return;
  const data = await reading(id).catch(() => null);
  if (!data || open.data?.id !== id) return;
  const was = open.data.state;
  open.data = data;
  if (player().track?.id === id) player().update(changes(data));
  show(data);
  if (was !== data.state) loadReadings();
}

function drawMarks(data) {
  el("listen-marks-part").hidden = !data.marks.length;
  el("listen-marks").replaceChildren(...data.marks.map(item => {
    const go = node("button", { type: "button", className: "h-fila", title: item.quote, onclick: () => { sound().then(() => { player().jump(item.line); }); } },
      node("span", { className: "h-crece", textContent: item.quote }), node("small", { textContent: clock(item.at_ms) }));
    return node("li", { className: "with-act" }, go, iconButton("quitar", t("removeMark"), () => dropMark(item), "h-btn h-btn-0 h-btn-i row-act"));
  }));
}

async function dropMark(item) {
  await call(`/api/listening/marks/${item.id}`, "DELETE").catch(error => toast(error.message));
  refresh();
}

/** Have the reading that is on show be the one in the player. */
async function sound() {
  if (open.data && player().track?.id !== open.data.id) await player().load(trackOf(open.data), { at: placeOf(open.data) });
}

async function toggle() {
  if (state.view === "escuchar" && state.id && open.data && !player().playing) await sound();
  if (!player().track && list.items.length) return playList();
  player().toggle();
}

function paint() {
  const bar = player();
  bar.hidden = !bar.track || !(state.view === "escuchar" && state.id) && !bar.playing;
  // What is on show can be read while something else sounds.
  const own = open.data && bar.track?.id !== open.data.id ? `${open.data.id}:${open.data.revision}` : null;
  if (own !== open.reading) { open.reading = own; el("listen-text").track = own ? trackOf(open.data) : null; }
}

/* ---- what the player says ---- */

/** Kept even without a connection: the last place replaces the ones that are waiting to be sent. */
function sendPlace(id, body) {
  notePlace(id, body);
  const url = `${path(id)}/place`;
  // With the screen locked it goes on playing: one place waits, the last one, and not one for every few seconds.
  if (off() && (!document.hidden || player().playing)) return off().send(url, { body: { ...body, device }, key: `place:${id}`, title: t("lastPlace") }).catch(() => {});
  return fetch(url, { method: "POST", keepalive: true, headers: { "Content-Type": "application/json", "X-Hoard-Did-At": new Date().toISOString() }, body: JSON.stringify({ ...body, device }) }).catch(() => {});
}

async function keepMark({ id, at, line, text }) {
  const clips = !player().track.src;
  const body = clips ? { line } : { at };
  try {
    const answer = off() ? await off().send(`${path(id)}/marks`, { body, title: text }) : { data: await call(`${path(id)}/marks`, "POST", body) };
    if (answer.error) throw new Error(t("failed"));
    const made = answer.data?.id ? answer.data : null;
    toast(`${t("marked")}: ${(made?.quote ?? text).slice(0, 90)}`, made ? t("undo") : null, () => dropMark(made));
    const track = player().track;
    if (track?.id === id) player().update({ marks: [...track.marks, { line: made?.line ?? line }] });
    if (made) refresh();
  } catch (error) { toast(error.message); }
}

function mountPlayer() {
  const bar = player();
  bar.resolve = async item => {
    const data = await reading(item.id);
    if (["error", "cancelled"].includes(data.state)) return null;
    open.data = open.data?.id === item.id || !open.data ? data : open.data;
    return { ...trackOf(data), at: placeOf(data) };
  };
  bar.addEventListener("hoard-player-time", ({ detail }) => sendPlace(detail.id, { at: detail.at }));
  bar.addEventListener("hoard-player-end", async ({ detail }) => {
    if (list.items.some(item => item.id === detail.id)) bar.queue = asQueue();        // the list goes on, however this one was started
    await sendPlace(detail.id, detail.whole ? { at: 0, finished: true } : { at: detail.at });
    loadReadings();
  });
  bar.addEventListener("hoard-player-mark", ({ detail }) => keepMark(detail));
  bar.addEventListener("hoard-player-change", ({ detail }) => {
    // The next one started on its own: the page goes with it if it was following.
    if (state.view === "escuchar" && state.id && state.id !== detail.id && open.sounding === state.id) location.replace(`#/escuchar/${detail.id}`);
    open.sounding = detail.id;
    paint();
  });
  bar.addEventListener("hoard-player-draw", paint);
  bar.addEventListener("click", event => { if (event.target.closest(".hp-now") && bar.track) location.hash = `#/escuchar/${bar.track.id}`; });
  document.addEventListener("boltagon-dictating", () => bar.pause());        // the microphone would hear the reading
}

/* ---- adding and changing ---- */

async function add(request) {
  try {
    const made = await request;
    el("listen-paste").value = "";
    draft.keep("reading", "");
    say("listen-new-status", "");
    location.hash = `#/escuchar/${made.id ?? made.reading.id}`;
  } catch (error) {
    say("listen-new-status", error.message, true);
  }
}

const addText = () => {
  const text = el("listen-paste").value.trim();
  const voice = el("listen-new-voice").value || null, speed = chosenCharacter()?.speed;
  if (!text) return;
  const page = /^https?:\/\/\S+$/.test(text);
  if (page) say("listen-new-status", t("savingPage"));
  add(call("/api/listening/queue", "POST", { ...(page ? { url: text } : { text }), voice, ...(speed ? { speed } : {}), when: "now" }));
};

async function addFiles(files) {
  for (const file of files) {
    const query = new URLSearchParams({ name: file.name, ...(el("listen-new-voice").value ? { voice: el("listen-new-voice").value } : {}) });
    await add(sendFile(`/api/listening/upload?${query}`, file, share => say("listen-new-status", t("uploading")(file.name, Math.round(share * 100)))));
  }
  el("listen-file").value = "";
}

/* ---- what the other apps have to be heard ---- */

const HEARD = "page,text,document,book,audio";
const from = { things: [], turn: 0, busy: new Set() };
const ofApp = name => String(name ?? "").replace(/['’]s Hoard$/i, "").replace(/ ?Hoard$/i, "");

async function findThings() {
  const words = el("from-search").value.trim(), turn = ++from.turn;
  const got = await call(`/api/family/hub/api/${words ? `find?q=${encodeURIComponent(words)}&limit=24` : "things?limit=60"}&type=${HEARD}`, "GET").catch(() => null);
  if (turn !== from.turn) return;
  from.things = (got?.things ?? []).filter(thing => thing.app !== "boltagon");
  el("from-apps").hidden = !from.things.length && !words;
  el("from-empty").textContent = from.things.length ? "" : t(got ? "nothingFound" : "hubSilent");
  drawThings();
}

function drawThings() {
  const inList = new Map(list.items.map(item => [item.source?.uri, item]));
  el("from-list").replaceChildren(...from.things.map(thing => {
    const item = inList.get(thing.uri), busy = from.busy.has(thing.uri);
    const row = node("button", { type: "button", className: "h-fila", title: thing.summary ?? "", disabled: busy, onclick: () => (item ? putOut(item) : putIn(thing)) },
      node("i", { className: "tick" }), node("span", { className: "h-crece", textContent: thing.title }), node("small", { textContent: busy ? "…" : ofApp(thing.app_name ?? thing.app) }));
    row.setAttribute("aria-pressed", String(Boolean(item)));
    row.setAttribute("aria-label", t(item ? "comesOut" : "goesIn")(thing.title));
    return node("li", {}, row);
  }));
}

async function putIn(thing) {
  from.busy.add(thing.uri);
  drawThings();
  try {
    await call("/api/listening/queue", "POST", { uri: thing.uri, title: thing.title ?? "", when: "now" });
    toast(`${t("inTheList")(1)}: ${thing.title}`);
  } catch (error) { toast(error.message); }
  from.busy.delete(thing.uri);
  await loadReadings();
}

async function putOut(item) {
  await call(`/api/listening/queue/${item.id}`, "DELETE").catch(error => toast(error.message));
  await loadReadings();
}

/** Things of any app, dropped here. */
async function addThings(event) {
  let things = [];
  try { const given = JSON.parse(event.dataTransfer.getData("application/x-hoard-thing")); things = (Array.isArray(given) ? given : given.things ?? given.items ?? [given]).filter(thing => thing?.uri); } catch { /* not a thing */ }
  if (!things.length) return;
  try {
    const answer = await call("/api/listening/queue", "POST", { things: things.map(({ uri, title }) => ({ uri, title: title ?? "" })) });
    toast(t("inTheList")(answer.added.length));
  } catch (error) { toast(error.message); }
  loadReadings();
}

async function edit(values) {
  const again = "voice" in values || "text" in values;
  if (again && player().track?.id === open.data.id) player().pause();
  try {
    const data = await call(path(), "PATCH", values);
    open.data = data;
    if (again || player().track?.id !== data.id) { if (!player().playing) { await player().load(null); await player().load(trackOf(data), { at: 0 }); } }
    else player().update({ title: data.title });
    show(data);
    say("listen-status", "");
    loadReadings();
    return true;
  } catch (error) {
    say("listen-status", error.message, true);
    return false;
  }
}

async function editText(start) {
  el("listen-editor").hidden = !start;
  el("listen-scroll").hidden = start;
  if (!start) return;
  const { text } = await call(`${path()}?text=true`, "GET");
  el("listen-editor-text").value = text;
  el("listen-editor-text").focus();
}

async function loadVoices() {
  if (voices.length) return;
  const answer = await call("/api/reading/voices", "GET").catch(() => null);
  voices = answer?.voices ?? [];
  state.voices = Boolean(answer?.engines.some(engine => engine.available));
  onVoices();
  renderListening();
}

/** A short phrase in that voice, before choosing it. */
const probe = new Audio();
async function sample(voice, button) {
  player().pause();
  button.classList.add("waiting");
  try {
    const { lines } = await call("/api/reading/prepare", "POST", { lines: [{ text: el("listen-paste").value.trim().split(/(?<=[.!?…])\s/)[0]?.slice(0, 220) || t("voiceSample"), voice, lang: locale === "es" ? "es-ES" : "en-GB" }], session: "voice-sample", wait_ms: 20000 });
    if (lines[0].state !== "ready") throw new Error((locale === "es" ? lines[0].error?.message_es : lines[0].error?.message) ?? t("failed"));
    probe.src = lines[0].url;
    await probe.play();
  } catch (error) {
    say("listen-new-status", error.message, true);
  } finally {
    button.classList.remove("waiting");
  }
}

export function renderListening() {
  const kinds = { female: t("femaleVoice"), male: t("maleVoice"), neutral: t("neutralVoice") };
  for (const id of ["listen-voice", "listen-new-voice"]) {
    const value = el(id).value || open.data?.voice || "";
    el(id).replaceChildren(...Object.entries(kinds).map(([gender, label]) => node("optgroup", { label },
      ...voices.filter(voice => voice.gender === gender).map(voice => node("option", {
        value: voice.id, textContent: `${voice.name}, ${(locale === "es" ? voice.traits_es : voice.traits).join(", ")}`,
      })))));
    if (voices.some(voice => voice.id === value)) el(id).value = value;
  }
  const chosen = el("listen-new-voice").value;
  el("voice-list").replaceChildren(...Object.entries(kinds).flatMap(([gender, label]) => [node("li", { className: "group", textContent: label }),
    ...voices.filter(voice => voice.gender === gender).map(voice => {
      const choose = node("button", { type: "button", className: "h-fila", onclick: () => { leaveCharacter(); el("listen-new-voice").value = voice.id; renderListening(); } },
        node("b", { textContent: voice.name }), node("small", { className: "h-crece", textContent: (locale === "es" ? voice.traits_es : voice.traits).join(", ") }));
      choose.setAttribute("aria-pressed", String(voice.id === chosen));
      const hear = iconButton("play", `${t("listen")}: ${voice.name}`, () => sample(voice.id, hear));
      hear.disabled = !state.voices;
      return node("li", {}, choose, hear);
    })]));
  renderCharacters(voices);
  const fit = el("queue-fit").value;
  el("queue-fit").replaceChildren(node("option", { value: "", textContent: t("wholeList") }), ...[15, 30, 45, 60, 90, 120, 180].map(value => node("option", { value, textContent: t("whatFits")(minutes(value * 60000)) })));
  el("queue-fit").value = fit;
  el("listen-paste").placeholder = t("pasteText");
  el("from-search").placeholder = t("searchApps");
  if (list.items.length) drawQueue(el("listen-search").value.trim());
  if (open.data) show(open.data);
}

export const listenActions = { play: toggle, paint, mark: () => player().mark() };

export function mountListening(voicesLoaded) {
  onVoices = voicesLoaded;
  mountPlayer();
  mountCharacters(person => { if (person) el("listen-new-voice").value = person.voice; renderListening(); });
  loadVoices();
  let timer;
  el("listen-search").oninput = () => { clearTimeout(timer); timer = setTimeout(loadReadings, 250); };
  let typing;
  el("from-search").oninput = () => { clearTimeout(typing); typing = setTimeout(findThings, 180); };
  el("queue-play").onclick = playList;
  el("queue-fit").onchange = choose;
  el("queue-keep").onclick = toggleKeep;
  el("queue-by").onchange = () => change(() => call("/api/listening/queue/arrange", "POST", { ready_by: el("queue-by").value }));
  el("queue-mode").onchange = () => change(() => call("/api/listening/queue/arrange", "POST", { when: el("queue-mode").value }));
  el("listen-add").onclick = addText;
  el("listen-paste").value = draft.read("reading") ?? "";
  el("listen-paste").oninput = () => draft.keep("reading", el("listen-paste").value);
  el("listen-paste").onkeydown = event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) addText(); };
  el("listen-file").onchange = () => addFiles([...el("listen-file").files]);
  for (const zone of [el("listen-new"), el("listen-side")]) {
    const things = event => event.dataTransfer.types.includes("application/x-hoard-thing");
    const own = event => event.dataTransfer.types.includes("application/x-boltagon-order");
    for (const type of ["dragenter", "dragover"]) zone.addEventListener(type, event => { if (!own(event) && (things(event) || zone.id === "listen-new")) { event.preventDefault(); zone.classList.add("over"); } });
    for (const type of ["dragleave", "drop"]) zone.addEventListener(type, () => zone.classList.remove("over"));
    zone.addEventListener("drop", event => {
      if (own(event)) return;
      if (things(event)) { event.preventDefault(); event.stopPropagation(); return addThings(event); }
      if (zone.id !== "listen-new") return;
      event.preventDefault();
      if (event.dataTransfer.files.length) return addFiles([...event.dataTransfer.files]);
      const text = event.dataTransfer.getData("text/plain");
      if (text) { el("listen-paste").value = text; addText(); }
    });
  }
  el("listen-title").onchange = () => edit({ title: el("listen-title").value });
  el("listen-voice").onchange = () => edit({ voice: el("listen-voice").value });
  const toText = () => { if (el("app").dataset.ve === "inspector") el("show-details").click(); };      // on a phone the panel covers the text
  el("listen-edit").onclick = () => { editText(el("listen-editor").hidden); toText(); };
  el("listen-editor-cancel").onclick = () => editText(false);
  el("listen-editor-save").onclick = async () => { if (await edit({ text: el("listen-editor-text").value })) editText(false); };
  el("listen-skipped").onclick = () => { const on = el("listen-text").toggleAttribute("skipped"); el("listen-skipped").setAttribute("aria-pressed", String(on)); toText(); };
  el("listen-queued").onclick = async () => {
    const { id, queued } = open.data;
    await change(() => call(`/api/listening/queue/${id}`, queued ? "DELETE" : "POST"));
    refresh();
  };
  el("listen-text").addEventListener("hoard-player-pick", async ({ detail }) => { await sound(); player().jump(detail.line, true); });
  el("listen-now").onclick = async () => { await call(`${path()}/ahead`, "POST", { start: 0 }).catch(error => say("listen-status", error.message, true)); refresh(); };
  el("listen-source").onclick = () => call("/api/transcripts/open", "POST", { uri: open.data.source.uri }).then(
    answer => { if (!answer.ok) throw new Error(); }).catch(() => toast(t("openFailed")));
  el("listen-cancel").onclick = async () => { show(await call(`${path()}/cancel`, "POST", {})); };
  el("listen-retry").onclick = async () => { show(await call(`${path()}/retry`, "POST", {})); };
  el("listen-delete").onclick = async () => {
    const { id } = open.data;
    if (player().track?.id === id) await player().load(null);
    await call(path(id), "DELETE");
    open.data = null;
    location.hash = "#/escuchar";
    toast(t("readingRemoved"), t("restore"), async () => { await call(`${path(id)}/restore`, "POST", {}); location.hash = `#/escuchar/${id}`; });
  };
  document.addEventListener("keydown", event => {
    if (state.view !== "escuchar" || !player().track || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target.closest("input, textarea, select, button, a, [contenteditable], [role=menu]")) return;
    const bar = player();
    const run = { ArrowLeft: () => (event.shiftKey ? bar.paragraph(-1) : bar.jump(bar.line - 1)), ArrowRight: () => (event.shiftKey ? bar.paragraph(1) : bar.jump(bar.line + 1)), m: () => bar.mark(), M: () => bar.mark() }[event.key];
    if (run) { event.preventDefault(); run(); }
  });
  addEventListener("hoard-offline", ({ detail }) => { if (["online", "sent"].includes(detail?.what) && state.page === "escuchar") { clearTimeout(listTimer); listTimer = setTimeout(loadReadings, 800); } });
  if (!local || localStorage.getItem("boltagon.offline")) window.addEventListener("load", () => off()?.register?.());
}

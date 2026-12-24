// The list to listen to: what is there in its order, adding to it, and one reading with its text, its marks and its player.
import { call, clock, draft, el, lang, minutes, node, say, words } from "/kit.js";
import { chosenCharacter, leaveCharacter, loadCharacters, mountCharacters, renderCharacters, setVoices } from "/characters.js";
import { fillPlaces } from "/deliver.js";

const t = words({
  es: {
    listen: "Escuchar", search: "Buscar en lo guardado", queue: "Para escuchar", others: "Otras lecturas", everything: "Lecturas", playAll: "Escuchar la lista", time: "Tengo", whole: "Toda la lista", minutesLeft: value => `${value} min`,
    fits: (count, took, asked) => `Caben ${count}: ${took} de ${asked}.`, nothingFits: "No cabe nada entero en ese rato.", noVoices: "No hay voces de lectura instaladas.", late: count => count === 1 ? "Una cosa no va a estar a tiempo." : `${count} cosas no van a estar a tiempo.`, quiet: count => `${count} por preparar: se hará con la máquina libre.`, readyAt: (count, when) => `${count} por preparar, listo ${when}.`,
    when: "Cuándo se prepara", neededBy: "La necesito para", prepare: "Preparar", free: "Con la máquina libre", now: "En cuanto llegue", keepList: "Tenerla sin conexión", kept: "guardada aquí", keptCount: (have, all, size) => `${have} de ${all} guardadas en este aparato, ${size}.`, keeping: (title, share) => `Guardando ${title}, ${share} %`, noSpace: "No queda sitio en este aparato.",
    up: "Subir", down: "Bajar", out: "Quitar de la lista", into: "Poner en la lista", takenOut: "Quitada de la lista.", restore: "Recuperar", noReadings: "Todavía no hay nada que escuchar.", noMatches: "Nada contiene eso.",
    failed: "Ha fallado", cancelled: "Cancelada", heard: "Escuchada", preparing: (done, all) => `Preparando ${done} de ${all} frases`, waiting: "Espera a que la máquina esté libre.",
    newReading: "Lectura nueva", paste: "Pega un texto, Markdown o la dirección de una página", voice: "Voz", lastVoice: "La última que usaste", chooseDocument: "Elegir documento", read: "Leer", savingPage: "Guardando la página…", uploading: (name, share) => `Subiendo ${name} · ${share} %`,
    fromApps: "De tus apps", searchApps: "Buscar en tus apps", nothingFound: "No hay nada con eso.", hubSilent: "El Hub no responde.", add: "Añadir", added: "En la lista",
    back: "Volver a la lista", title: "Título", prepareNow: "Preparar ya", cancel: "Cancelar", retry: "Reintentar", editText: "Editar texto", save: "Guardar", remove: "Borrar", removed: "Lectura borrada.", download: "Descargar…", source: "Abrir el original", openFailed: "No se ha podido abrir desde el Hub.",
    speed: "Velocidad", previous: "Frase anterior", next: "Frase siguiente", play: "Escuchar", pause: "Pausa", mark: "Marcar esta frase", marks: "Marcado", removeMark: "Quitar", marked: "Marcada.", sleep: "Apagar en…", sleepOff: "No apagar", skipped: count => `No se lee (${count})`, nothingSounds: "Todavía no se puede escuchar.",
    chapters: "Capítulos", length: "Duración", lastPlace: (at, by) => `Vas por ${at}${by ? ` (${by === "phone" ? "móvil" : "ordenador"})` : ""}`,
  },
  en: {
    listen: "Listen", search: "Search what is kept", queue: "To listen to", others: "Other readings", everything: "Readings", playAll: "Play the list", time: "I have", whole: "The whole list", minutesLeft: value => `${value} min`,
    fits: (count, took, asked) => `${count} fit: ${took} of ${asked}.`, nothingFits: "Nothing fits whole in that time.", noVoices: "No reading voices are installed.", late: count => count === 1 ? "One thing will not be ready in time." : `${count} things will not be ready in time.`, quiet: count => `${count} to prepare: it will be done while the machine is free.`, readyAt: (count, when) => `${count} to prepare, ready ${when}.`,
    when: "When it is prepared", neededBy: "I need it by", prepare: "Prepare", free: "While the machine is free", now: "As soon as it arrives", keepList: "Keep it without a connection", kept: "kept here", keptCount: (have, all, size) => `${have} of ${all} kept on this device, ${size}.`, keeping: (title, share) => `Keeping ${title}, ${share}%`, noSpace: "There is no room left on this device.",
    up: "Up", down: "Down", out: "Take off the list", into: "Put on the list", takenOut: "Taken off the list.", restore: "Restore", noReadings: "There is nothing to listen to yet.", noMatches: "Nothing contains that.",
    failed: "Failed", cancelled: "Cancelled", heard: "Heard", preparing: (done, all) => `Preparing ${done} of ${all} phrases`, waiting: "Waiting for the machine to be free.",
    newReading: "New reading", paste: "Paste a text, Markdown or the address of a page", voice: "Voice", lastVoice: "The last one you used", chooseDocument: "Choose a document", read: "Read", savingPage: "Saving the page…", uploading: (name, share) => `Uploading ${name} · ${share}%`,
    fromApps: "From your apps", searchApps: "Search your apps", nothingFound: "Nothing with that.", hubSilent: "The Hub does not answer.", add: "Add", added: "On the list",
    back: "Back to the list", title: "Title", prepareNow: "Prepare now", cancel: "Cancel", retry: "Try again", editText: "Edit text", save: "Save", remove: "Delete", removed: "Reading deleted.", download: "Download…", source: "Open the original", openFailed: "It could not be opened from the Hub.",
    speed: "Speed", previous: "Previous phrase", next: "Next phrase", play: "Listen", pause: "Pause", mark: "Mark this phrase", marks: "Marked", removeMark: "Remove", marked: "Marked.", sleep: "Stop in…", sleepOff: "Do not stop", skipped: count => `Not read (${count})`, nothingSounds: "It cannot be played yet.",
    chapters: "Chapters", length: "Length", lastPlace: (at, by) => `You are at ${at}${by ? ` (${by === "phone" ? "phone" : "computer"})` : ""}`,
  },
});

const WORKING = ["queued", "speaking", "writing"];
const pending = data => [...WORKING, "waiting"].includes(data?.state);
const path = id => `/api/listening/${id}`;
const local = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const device = /Android|iPhone|iPad|Mobile/.test(navigator.userAgent) ? "phone" : "pc";
const mark = item => `${item.revision}-${item.duration_ms}`;
const key = id => `audio:${id}`;
const soundOf = (item, small = !local) => `${path(item.id)}/audio?r=${mark(item)}${small && item.kind !== "sound" ? "&format=m4a" : ""}`;
const off = () => window.hoardOffline;

let voices = [];
const list = { items: [], left_ms: 0, settings: {}, forecast: {}, kept: new Map(), keeping: null, keepError: null, hurried: new Set(), chosen: null };
const view = { id: null, data: null, timer: null, line: -1, editing: false };
const audio = new Audio();
/** What sounds: a whole file when the reading is ready, or a file for each phrase while it is being prepared. */
const player = { data: null, clips: false, index: 0, until: null, queue: [], sent: 0, sleep: null, waiting: false, turn: 0 };
let listTimer, listening = false, turn = 0;

const visible = () => !el("view-escuchar").hidden;
const inList = () => visible() && !el("listen-home").hidden;

/* ---- the list ---- */

export async function loadList() {
  clearTimeout(listTimer);
  const mine = ++turn;
  const query = el("listen-search").value.trim();
  const [found, queue] = await Promise.all([
    call(`/api/listening?limit=200&query=${encodeURIComponent(query)}`).catch(() => ({ items: [] })),
    call("/api/listening/queue").catch(() => null),
  ]);
  if (mine !== turn) return;
  if (queue) Object.assign(list, queue, { items: queue.items.filter(item => !item.finished) });
  await readKept();
  drawQueue(query);
  const rest = query ? found.items : found.items.filter(item => !item.queued);
  el("listen-rest-title").textContent = t(query || !list.items.length ? "everything" : "others");
  el("listen-rest").replaceChildren(...rest.map(item => row(item)));
  el("listen-rest-title").hidden = !rest.length;
  el("listen-empty").hidden = found.items.length > 0 || list.items.length > 0;
  el("listen-empty").textContent = t(query ? "noMatches" : "noReadings");
  if (!el("from-apps").open) el("from-list").replaceChildren(); else drawThings();
  if (inList() && list.items.some(pending)) listTimer = setTimeout(loadList, list.items.some(item => WORKING.includes(item.state)) ? 1500 : 6000);
  keepList();
}

function facts(item) {
  const failed = item.state === "error" ? t("failed") : item.state === "cancelled" ? t("cancelled") : null;
  const started = item.position_ms > 3000 && item.duration_ms && !item.finished;
  return [failed, WORKING.includes(item.state) ? t("preparing")(item.done, item.total) : null,
    item.state === "waiting" ? `~${minutes(item.length_ms)}` : item.finished ? t("heard") : started ? `−${clock(item.duration_ms - item.position_ms)}` : item.duration_ms ? clock(item.duration_ms) : null,
    item.kind === "sound" ? item.source?.app_name : item.voice_name, list.kept.get(item.id)?.whole ? t("kept") : null].filter(Boolean).join(" · ");
}

const button = (label, run, props = {}) => Object.assign(node("button", { type: "button", textContent: label }), { onclick: run }, props);

function row(item, position = null) {
  const actions = node("span", { className: "row-actions" });
  if (position !== null) {
    actions.append(
      button("↑", () => move(item.id, position - 1), { title: t("up"), disabled: position === 0, ariaLabel: `${t("up")}: ${item.title}` }),
      button("↓", () => move(item.id, position + 1), { title: t("down"), disabled: position === list.items.length - 1, ariaLabel: `${t("down")}: ${item.title}` }),
      button("✕", () => takeOut(item), { title: t("out"), ariaLabel: `${t("out")}: ${item.title}` }));
  } else if (!item.queued) actions.append(button(t("into"), () => change(() => call(`/api/listening/queue/${item.id}`, "POST"))));
  const line = node("li", {}, node("a", { href: `#/escuchar/${item.id}`, textContent: item.title }), actions, node("p", { className: "meta", textContent: facts(item) }));
  line.dataset.id = item.id;
  Object.assign(line.dataset, { hoardThing: `hoard://boltagon/reading/${item.id}`, hoardType: "audio", hoardTitle: item.title });
  if (position !== null) reorder(line, item, position);
  return line;
}

/** A row of the list also moves by dragging it or with Alt and the arrows. */
const ORDER = "application/x-boltagon-order";
function reorder(line, item, position) {
  const moving = event => event.dataTransfer.types.includes(ORDER);
  line.draggable = true;
  line.ondragstart = event => { event.dataTransfer.setData(ORDER, item.id); event.dataTransfer.effectAllowed = "move"; };
  line.ondragover = event => { if (moving(event)) { event.preventDefault(); line.classList.add("drop-here"); } };
  line.ondragleave = event => { if (!line.contains(event.relatedTarget)) line.classList.remove("drop-here"); };
  line.ondrop = event => {
    line.classList.remove("drop-here");
    if (!moving(event)) return;
    event.preventDefault();
    move(event.dataTransfer.getData(ORDER), position);
  };
  line.onkeydown = event => {
    const step = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!event.altKey || !step) return;
    event.preventDefault();
    const to = position + step;
    if (to < 0 || to >= list.items.length) return;
    list.focus = item.id;
    move(item.id, to);
  };
}

function drawQueue(query = "") {
  const { items, forecast, settings, chosen } = list;
  el("queue-part").hidden = !items.length || Boolean(query);
  if (!items.length) return;
  el("queue-total").textContent = minutes(items.reduce((sum, item) => sum + (item.left_ms ?? 0), 0));
  const inTime = chosen && new Set(chosen.items.map(item => item.id));
  el("queue-list").replaceChildren(...items.map((item, index) => {
    const line = row(item, index);
    line.classList.toggle("left-out", Boolean(inTime) && !inTime.has(item.id));
    return line;
  }));
  if (list.focus) el("queue-list").querySelector(`li[data-id="${list.focus}"] a`)?.focus();
  const lines = [];
  if (chosen) lines.push(chosen.items.length ? t("fits")(chosen.items.length, minutes(chosen.ms), minutes(chosen.minutes * 60000)) : t("nothingFits"));
  if (forecast.pending && forecast.voices === false) lines.push(t("noVoices"));
  else if (forecast.late?.length) lines.push(t("late")(forecast.late.length));
  else if (forecast.pending) lines.push(forecast.waiting_for_quiet ? t("quiet")(forecast.pending) : t("readyAt")(forecast.pending, hour(forecast.ready_at)));
  say("queue-note", lines.join(" "), Boolean(forecast.late?.length));
  if (document.activeElement !== el("queue-by")) el("queue-by").value = settings.ready_by ?? "";
  el("queue-mode").value = settings.when ?? "free";
  drawKeep();
}

const hour = iso => {
  const when = new Date(iso);
  return when.toLocaleString(lang() === "es" ? "es-ES" : "en-GB", { ...(when.toDateString() === new Date().toDateString() ? {} : { weekday: "short" }), hour: "2-digit", minute: "2-digit" });
};

async function change(run) {
  try {
    Object.assign(list, await run());
    if (list.chosen) await fit();
  } catch (error) {
    say("queue-status", error.message, true);
  }
  await loadList();
  list.focus = null;
}

function move(id, to) {
  const ids = list.items.map(item => item.id).filter(other => other !== id);
  ids.splice(Math.max(0, Math.min(to, ids.length)), 0, id);
  change(() => call("/api/listening/queue/arrange", "POST", { order: ids }));
}

function takeOut(item) {
  const order = list.items.map(other => other.id);
  change(async () => {
    const result = await call(`/api/listening/queue/${item.id}`, "DELETE");
    el("queue-status").replaceChildren(t("takenOut") + " ", button(t("restore"), () => change(async () => {
      el("queue-status").textContent = "";
      await call(`/api/listening/queue/${item.id}`, "POST");
      return call("/api/listening/queue/arrange", "POST", { order });
    })));
    return result;
  });
}

async function fit() {
  const wanted = Number(el("queue-fit").value);
  if (!wanted) list.chosen = null;
  else {
    const rate = Math.min(3, Math.max(0.5, audio.playbackRate || 1));
    list.chosen = await call(`/api/listening/queue/fit?minutes=${wanted}&rate=${rate}`).catch(() => {
      let left = wanted * 60000;                      // without a connection it is worked out here, whole things only
      const items = list.items.filter(item => item.state === "done" && item.left_ms / rate <= left && (left -= item.left_ms / rate, true));
      return { minutes: wanted, ms: wanted * 60000 - left, items: items.map(item => ({ id: item.id, title: item.title })) };
    });
  }
  drawQueue();
}

const asQueue = () => (list.chosen ? list.chosen.items : list.items.filter(item => !["error", "cancelled"].includes(item.state)))
  .map(item => ({ id: item.id, until: item.until_ms ? item.until_ms / 1000 : null }));

async function playList() {
  const queue = asQueue();
  if (!queue.length) return;
  player.queue = queue;
  const [first] = queue;
  location.hash = `#/escuchar/${first.id}`;
  await start(first.id, { play: true, until: first.until });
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
  const whole = list.items.filter(item => list.kept.get(item.id)?.whole);
  const size = whole.reduce((sum, item) => sum + (list.kept.get(item.id).bytes ?? 0), 0);
  say("queue-kept", list.keepError ?? (progress ? t("keeping")(progress.title, Math.round(progress.share * 100))
    : t("keptCount")(whole.length, list.items.length, `${Math.max(1, Math.round(size / 1e6)).toLocaleString(lang())} MB`)), Boolean(list.keepError));
}

/** One at a time, in the order they are heard. */
function keepList() {
  if (!off() || !keeps() || list.keeping) return list.keeping;
  // Whoever wants it with them is about to leave: what was waiting for a quiet moment is prepared now.
  for (const item of list.items.filter(item => item.state === "waiting" && item.kind === "text" && !list.hurried.has(item.id))) {
    list.hurried.add(item.id);
    call(`${path(item.id)}/ahead`, "POST", { start: 0 }).catch(() => list.hurried.delete(item.id));
  }
  list.keeping = (async () => {
    list.keepError = null;
    let kept = 0;
    try {
      for (const item of list.items) {
        const had = list.kept.get(item.id);
        if (item.state !== "done" || !keeps() || had?.whole && had.revision === mark(item)) continue;
        await call(path(item.id));                              // its text and its marks stay too
        const answer = await off().keep(key(item.id), soundOf(item, true), { revision: mark(item), meta: { title: item.title }, progress: (have, of) => drawKeep({ title: item.title, share: of ? have / of : 0 }) });
        if (!answer.ok) {
          list.keepError = answer.reason === "space" ? t("noSpace") : null;
          break;
        }
        kept += 1;
        await readKept();
      }
      const wanted = new Set([...list.items.map(item => item.id), player.data?.id]);
      for (const id of list.kept.keys()) if (!wanted.has(id)) await off().release(key(id));
      await readKept();
    } catch { /* no connection now: the next look at the list goes on */ }
    list.keeping = null;
    drawKeep();
    if (kept && inList()) loadList();
  })();
  return list.keeping;
}

async function toggleKeep() {
  localStorage.setItem("boltagon.keepList", keeps() ? "0" : "1");
  list.keepError = null;
  if (keeps()) {
    navigator.storage?.persist?.();
    drawKeep();
    await list.keeping;
    keepList();
  } else {
    await list.keeping;
    for (const id of list.kept.keys()) await off().release(key(id));
    await readKept();
    drawQueue();
  }
}

/* ---- the player ---- */

const lineAt = (data, seconds) => Math.max(0, data.lines.findLastIndex(line => line.start_ms !== undefined && line.start_ms <= seconds * 1000 + 30));

/** Seconds from the start, also while each phrase is a file of its own. */
function position() {
  if (!player.data) return 0;
  if (!player.clips) return audio.currentTime;
  return player.data.lines.slice(0, player.index).reduce((sum, line) => sum + ((line.duration_ms ?? 0) + (line.pause_ms ?? 0)) / 1000, 0) + audio.currentTime;
}

/** The sound kept on this device when it is the reading as it is now: it plays without a connection. */
async function sound(data) {
  const held = off() ? (await off().kept().catch(() => [])).find(item => item.key === key(data.id)) : null;
  return (held?.whole && held.revision === mark(data) && await off().url(held.key).catch(() => null)) || soundOf(data);
}

async function start(id, { at = null, line = null, play = false, until = null } = {}) {
  const mine = ++player.turn;
  let data = await call(path(id)).catch(error => { say("player-status", error.message, true); return null; });
  if (!data || mine !== player.turn) return;
  if (["error", "cancelled"].includes(data.state)) return say("player-status", t("nothingSounds"), true);
  player.data = data;
  player.clips = data.state !== "done";
  player.until = until;
  el("player-bar").hidden = false;
  el("player-title").textContent = data.title;
  el("player-title").href = `#/escuchar/${data.id}`;
  say("player-status", "");
  const from = at ?? (data.finished ? 0 : data.position_ms / 1000);
  if (player.clips) {
    let left = from * 1000;
    let index = line ?? data.lines.findIndex(item => (left -= (item.duration_ms ?? Infinity) + (item.pause_ms ?? 0)) < 0);
    await clip(Math.max(0, index), play, mine);
  } else {
    if (audio.dataset.track !== `${data.id}:${mark(data)}`) {
      const source = await sound(data);
      if (mine !== player.turn) return;
      audio.dataset.track = `${data.id}:${mark(data)}`;
      audio.src = source;
    }
    const seek = line !== null && data.lines[line]?.start_ms !== undefined ? data.lines[line].start_ms / 1000 : from;
    const go = () => { audio.currentTime = seek; if (play) audio.play().catch(() => {}); };
    audio.readyState ? go() : audio.addEventListener("loadedmetadata", go, { once: true });
  }
  if ("mediaSession" in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: data.title, artist: data.voice_name, album: "Boltagon" });
  follow();
}

/** While it is being prepared, the phrase somebody is waiting for goes first. */
async function clip(index, play, mine = player.turn) {
  let data = player.data;
  if (index >= data.lines.length) return finish();
  player.index = index;
  player.waiting = true;
  follow();
  for (let tries = 0; data.lines[index].state !== "ready" && data.state !== "done" && tries < 120; tries += 1) {
    if (!tries) await call(`${path(data.id)}/ahead`, "POST", { start: index }).catch(() => {});
    say("player-status", t("preparing")(data.done, data.total));
    await new Promise(next => setTimeout(next, 700));
    data = await call(path(data.id)).catch(() => data);
    if (mine !== player.turn) return;
    player.data = data;
  }
  player.waiting = false;
  if (data.state === "done") return start(data.id, { line: index, play, until: player.until });
  const url = data.lines[index].url;
  if (!url) return say("player-status", t("nothingSounds"), true);
  say("player-status", "");
  audio.dataset.track = "";
  audio.src = url;
  if (play) await audio.play().catch(() => {});
}

function jump(by) {
  if (!player.data) return;
  const now = player.clips ? player.index : lineAt(player.data, audio.currentTime);
  const to = Math.max(0, Math.min(player.data.lines.length - 1, now + by));
  if (player.clips) clip(to, !audio.paused, ++player.turn);
  else audio.currentTime = (player.data.lines[to].start_ms ?? 0) / 1000;
}

/** To the start of the next paragraph, or back to the start of this one (of the one before, if already there). */
function paragraph(by) {
  if (!player.data) return;
  const lines = player.data.lines;
  const now = player.clips ? player.index : lineAt(player.data, audio.currentTime);
  const starts = lines.map((line, index) => index).filter(index => !index || lines[index].paragraph !== lines[index - 1].paragraph);
  const to = by > 0 ? starts.find(index => index > now) : starts.findLast(index => index < now);
  if (to !== undefined) jump(to - now);
}

function playerKeys(event) {
  if (!visible() || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.target.closest("input, textarea, select, button, a, audio, [contenteditable]")) return;
  const key = event.key.toLowerCase();
  const run = key === "r" ? toggle : !player.data ? null : {
    arrowleft: () => (event.shiftKey ? paragraph(-1) : jump(-1)),
    arrowright: () => (event.shiftKey ? paragraph(1) : jump(1)),
    m: () => keepMark(),
  }[key];
  if (run) { event.preventDefault(); run(); }
}

/** A file or a piece of text let go on the box for something new is added, as if chosen or pasted. */
function acceptDrop(box) {
  const wanted = event => ["Files", "text/plain"].some(type => event.dataTransfer.types.includes(type)) && !event.dataTransfer.types.includes(ORDER);
  for (const type of ["dragenter", "dragover"]) box.addEventListener(type, event => { if (wanted(event)) { event.preventDefault(); box.classList.add("over"); } });
  box.addEventListener("dragleave", event => { if (!box.contains(event.relatedTarget)) box.classList.remove("over"); });
  box.addEventListener("drop", event => {
    box.classList.remove("over");
    if (!wanted(event)) return;
    event.preventDefault();
    if (event.dataTransfer.files.length) return addFiles([...event.dataTransfer.files]);
    const text = event.dataTransfer.getData("text/plain").trim();
    if (text) { el("listen-paste").value = text; addText(); }
  });
}

/** Kept even without a connection: the last place replaces the ones waiting to be sent. */
function sendPlace(body) {
  const id = player.data?.id;
  if (!id) return Promise.resolve();
  const url = `${path(id)}/place`;
  if (off()) return off().send(url, { body: { ...body, device }, key: `place:${id}`, title: t("listen") }).catch(() => {});
  return fetch(url, { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, device }) }).catch(() => {});
}

async function finish() {
  const id = player.data?.id;
  await sendPlace({ at: 0, finished: true });
  audio.pause();
  await forward(id);
}

/** The next of the list starts on its own, and the page goes with it if it was following. */
async function forward(id) {
  const at = player.queue.findIndex(item => item.id === id);
  const next = at < 0 ? null : player.queue[at + 1];
  if (next) {
    if (visible() && view.id === id) location.hash = `#/escuchar/${next.id}`;
    await start(next.id, { play: true, until: next.until });
  }
  if (inList()) loadList();
}

function toggle() {
  if (view.id && view.data && visible() && (!player.data || player.data.id !== view.id) && audio.paused) return start(view.id, { play: true });
  if (!player.data) return playList();
  if (audio.paused) audio.play().catch(() => {}); else audio.pause();
}

/** Show where the sound is: in the bar and in the text of the reading on show. */
function follow() {
  const data = player.data;
  if (!data) return;
  const index = player.clips ? player.index : lineAt(data, audio.currentTime);
  el("player-time").textContent = player.clips ? `${index + 1}/${data.lines.length}` : `${clock(audio.currentTime * 1000)} / ${clock(data.duration_ms ?? 0)}`;
  el("player-play").textContent = t(audio.paused ? "play" : "pause");
  if (view.id !== data.id || !visible()) return;
  if (view.line === index && el("listen-lines").querySelector(".current")) return;
  view.line = index;
  for (const item of el("listen-lines").querySelectorAll("li")) item.classList.toggle("current", Number(item.dataset.index) === index);
  const current = el("listen-lines").querySelector(".current");
  const box = current?.getBoundingClientRect();
  if (box && !audio.paused && (box.top < 90 || box.bottom > innerHeight - 110)) current.scrollIntoView({ block: "center" });
}

async function keepMark(line = null) {
  const data = player.data?.id === view.id || view.id === null || !visible() ? player.data : view.data;
  if (!data) return;
  const body = line !== null ? { line } : player.data?.id === data.id ? (player.clips ? { line: player.index } : { at: audio.currentTime }) : { line: 0 };
  try {
    const url = `${path(data.id)}/marks`;
    const answer = off() ? await off().send(url, { body, title: data.title }) : { data: await call(url, "POST", body) };
    if (answer.error) throw new Error(answer.error);
    say("player-status", t("marked"));
    if (view.id === data.id) refresh();
  } catch (error) {
    say("player-status", error.message, true);
  }
}

function setSleep() {
  clearTimeout(player.sleep);
  const value = Number(el("player-sleep").value);
  if (value) player.sleep = setTimeout(() => { audio.pause(); el("player-sleep").value = ""; }, value * 60000);
}

/* ---- one reading ---- */

export async function showListen(id, at = null, character = null) {
  view.id = id && id !== "nueva" ? id : null;
  el("listen-home").hidden = Boolean(view.id);
  el("listen-open").hidden = !view.id;
  clearTimeout(view.timer);
  await loadVoices();
  if (!view.id) {
    if (!player.data) el("player-bar").hidden = true;
    loadList();
    loadCharacters(character);
    if (id === "nueva") { el("listen-paste").focus({ preventScroll: true }); el("listen-new").scrollIntoView({ block: "start" }); }
    return;
  }
  if (view.data?.id !== view.id) {
    view.data = null;
    view.line = -1;
    el("listen-lines").replaceChildren();
    el("listen-title").value = "";
    say("listen-status", "");
    editText(false);
    scrollTo(0, 0);
  }
  try {
    const data = await call(path(view.id));
    if (view.id !== data.id) return;
    show(data);
    // What sounds goes on until something else is played: opening a text to read it does not stop it.
    if (player.data?.id !== data.id && audio.paused && data.state === "done") await start(data.id, { at: at === null ? null : at / 1000 });
    else if (at !== null) await start(data.id, { at: at / 1000, play: !audio.paused });
    else if (player.data?.id !== data.id && audio.paused) offer(data);
    follow();
  } catch (error) {
    el("listen-reading").hidden = true;
    say("listen-status", error.message, true);
  }
}

/** The bar for a reading that is on show and not loaded yet: pressing «Listen» starts it. */
function offer(data) {
  player.turn += 1;
  player.data = null;
  audio.dataset.track = "";
  audio.removeAttribute("src");
  el("player-bar").hidden = ["error", "cancelled"].includes(data.state);
  el("player-title").textContent = data.title;
  el("player-title").href = `#/escuchar/${data.id}`;
  el("player-time").textContent = "";
  el("player-play").textContent = t("play");
  say("player-status", "");
}

/** Outside the list the bar only stays when something has been loaded in it. */
export function leaveListen() {
  clearTimeout(view.timer);
  clearTimeout(listTimer);
  view.id = null;
  if (!player.data) el("player-bar").hidden = true;
}

async function refresh() {
  clearTimeout(view.timer);
  const id = view.id;
  if (!id || !visible()) return;
  const data = await call(path(id)).catch(() => null);
  if (!data || view.id !== id) return;
  if (player.data?.id === id) {
    const ready = player.clips && data.state === "done" && !player.waiting && audio.paused;
    player.data = data;
    if (ready) await start(id, { line: player.index });
  } else if (!player.data && data.state === "done") await start(id);
  show(data);
}

/** Ten references in a row are one line, not ten. */
const together = skipped => skipped.reduce((out, item) => {
  const last = out.at(-1);
  if (last?.kind === item.kind && last.before === item.before && item.text.length < 40) last.text += `  ${item.text}`; else out.push({ ...item });
  return out;
}, []);

function show(data) {
  view.data = data;
  clearTimeout(view.timer);
  el("listen-reading").hidden = false;
  if (document.activeElement !== el("listen-title")) el("listen-title").value = data.title;
  Object.assign(el("listen-meta").dataset, { hoardThing: data.uri, hoardType: "audio", hoardTitle: data.title, hoardDrag: "off" });
  el("listen-meta").textContent = [
    data.duration_ms ? clock(data.duration_ms) : `~${minutes(data.length_ms)}`, data.kind === "sound" ? data.source?.app_name : data.voice_name,
    data.source?.title ?? data.source?.uri?.split("/")[2], data.position_ms && !data.finished ? t("lastPlace")(clock(data.position_ms), data.place_by) : data.finished ? t("heard") : null,
  ].filter(Boolean).join(" · ");
  el("listen-voice").value = data.voice;
  el("listen-voice").closest("label").hidden = el("listen-edit").hidden = data.kind === "sound";
  el("listen-queued").textContent = t(data.queued ? "out" : "into");
  el("listen-source").hidden = !data.source?.uri;
  el("listen-progress").hidden = !pending(data);
  el("listen-progress").querySelector("progress").value = data.done / Math.max(1, data.total);
  el("listen-progress").querySelector("span").textContent = data.state === "waiting" ? t("waiting") : t("preparing")(data.done, data.total);
  el("listen-cancel").hidden = data.state === "waiting";
  el("listen-now").hidden = data.state !== "waiting" || data.kind !== "text";
  el("listen-problem").hidden = !["error", "cancelled"].includes(data.state);
  el("listen-problem").querySelector("p").textContent = data.state === "cancelled" ? t("cancelled")
    : (lang() === "es" ? data.error?.message_es : data.error?.message) ?? t("failed");
  el("listen-download").replaceChildren(node("option", { value: "", textContent: t("download") }),
    ...[["mp3", "MP3"], ["m4a", "M4A"], ["m4b", "M4B"], ["opus", "Opus"], ["wav", "WAV"], ["srt", "SRT"], ["md", "Markdown"], ["txt", "TXT"]]
      .filter(([format]) => ["md", "txt"].includes(format) || data.state === "done" && (format === "srt" || data.formats.includes(format)))
      .map(([format, label]) => node("option", { value: format, textContent: label })));
  const chapters = (data.chapters ?? []).filter(chapter => chapter.start_ms !== undefined && chapter.start_ms !== null);
  el("listen-chapters").closest("label").hidden = chapters.length < 2;
  el("listen-chapters").replaceChildren(node("option", { value: "", textContent: t("chapters") }), ...chapters.map(chapter => node("option", { value: String(chapter.start_ms), textContent: `${clock(chapter.start_ms)} ${chapter.title}` })));
  if (!view.editing) drawLines(data);
  el("listen-marks-box").hidden = !data.marks.length;
  el("listen-marks").replaceChildren(...data.marks.map(item => node("li", {},
    node("a", { href: "#", textContent: item.quote, onclick: event => { event.preventDefault(); start(data.id, { line: item.line, play: true }); } }),
    button(t("removeMark"), () => call(`/api/listening/marks/${item.id}`, "DELETE").then(refresh, error => say("listen-status", error.message, true))),
    node("p", { className: "meta", textContent: [clock(item.at_ms ?? 0), item.note].filter(Boolean).join(" · ") }))));
  el("listen-skipped").hidden = !data.skipped.length;
  el("listen-skipped").querySelector("summary").textContent = t("skipped")(data.skipped.length);
  el("listen-skipped").querySelector("ul").replaceChildren(...together(data.skipped).map(item => node("li", {}, node("p", { textContent: item.text }))));
  if (data.state === "done") fillPlaces("listen-take", { uri: data.uri, thing: async () => ({ uri: data.uri, title: data.title }), status: "listen-status", made: "listen-made" });
  else { el("listen-take").closest("label").hidden = true; el("listen-made").hidden = true; }
  if (pending(data)) view.timer = setTimeout(refresh, WORKING.includes(data.state) ? 1000 : 5000);
}

function drawLines(data) {
  const names = { a: data.voice_name, b: voices.find(voice => voice.id === data.voice_b)?.name ?? data.voice_b };
  const headings = new Set((data.chapters ?? []).map(chapter => chapter.title));
  let previous = null;
  el("listen-lines").replaceChildren(...data.lines.map(line => {
    const who = names[line.speaker] ?? line.speaker;
    const time = button(line.start_ms === undefined ? "▸" : clock(line.start_ms), () => { player.queue = player.queue.length ? player.queue : asQueue(); start(data.id, { line: line.index, play: true }); }, { className: "time", ariaLabel: `${t("play")}: ${line.text.slice(0, 40)}` });
    const text = node(headings.has(line.text) || line.kind === "heading" ? "h2" : "p", { textContent: line.text });
    const item = node("li", { className: "phrase" }, time, node("div", { className: "said" }, who && who !== previous ? node("p", { className: "meta", textContent: who }) : null, text), button("⚑", () => keepMark(line.index), { title: t("mark"), ariaLabel: `${t("mark")}: ${line.text.slice(0, 40)}` }));
    previous = who;
    item.dataset.index = line.index;
    item.classList.toggle("current", player.data?.id === data.id && view.line === line.index);
    return item;
  }));
}

async function patch(values) {
  try {
    const data = await call(path(view.id), "PATCH", values);
    say("listen-status", "");
    if (player.data?.id === data.id) { player.turn += 1; audio.pause(); player.data = null; el("player-bar").hidden = true; audio.dataset.track = ""; }
    show(data);
    return true;
  } catch (error) {
    say("listen-status", error.message, true);
    return false;
  }
}

async function editText(on) {
  view.editing = on;
  el("listen-editor").hidden = !on;
  el("listen-lines").hidden = on;
  if (!on) return;
  const data = await call(`${path(view.id)}?text=true`).catch(error => { say("listen-status", error.message, true); return null; });
  if (data) { el("listen-editor-text").value = data.text; el("listen-editor-text").focus(); }
}

async function act(method, action = "") {
  try {
    await call(path(view.id) + action, method, method === "POST" ? {} : undefined);
    refresh();
  } catch (error) {
    say("listen-status", error.message, true);
  }
}

async function removeReading() {
  const id = view.id;
  try {
    await call(path(id), "DELETE");
  } catch (error) {
    return say("listen-status", error.message, true);
  }
  if (player.data?.id === id) { player.turn += 1; audio.pause(); player.data = null; el("player-bar").hidden = true; audio.dataset.track = ""; }
  location.hash = "#/escuchar";
  el("listen-new-status").replaceChildren(t("removed") + " ", button(t("restore"), async () => {
    await call(`${path(id)}/restore`, "POST", {});
    el("listen-new-status").textContent = "";
    location.hash = `#/escuchar/${id}`;
  }));
}

/* ---- adding ---- */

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

function addText() {
  const text = el("listen-paste").value.trim();
  if (!text) return el("listen-paste").focus();
  const voice = el("listen-new-voice").value || null, speed = chosenCharacter()?.speed;
  const page = /^https?:\/\/\S+$/.test(text);
  if (page) say("listen-new-status", t("savingPage"));
  add(call("/api/listening/queue", "POST", { ...(page ? { url: text } : { text }), voice, ...(speed ? { speed } : {}), when: "now" }));
}

async function addFiles(files) {
  for (const file of files) {
    const query = new URLSearchParams({ name: file.name, ...(el("listen-new-voice").value ? { voice: el("listen-new-voice").value } : {}) });
    say("listen-new-status", t("uploading")(file.name, 0));
    await add(new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open("POST", `/api/listening/upload?${query}`);
      request.upload.onprogress = ({ loaded, total }) => say("listen-new-status", t("uploading")(file.name, Math.round(loaded / total * 100)));
      request.onload = () => {
        const body = JSON.parse(request.responseText || "{}");
        if (request.status < 300) return resolve(body);
        const detail = body.detail ?? body;
        reject(new Error((lang() === "es" && detail.details?.message_es) || detail.message || t("failed")));
      };
      request.onerror = () => reject(new Error(t("failed")));
      request.send(file);
    }));
  }
  el("listen-file").value = "";
}

/* ---- what the other apps have to be heard ---- */

const from = { things: [], turn: 0, busy: new Set(), error: null };

async function findThings() {
  const text = el("from-search").value.trim(), mine = ++from.turn;
  const got = await call(`/api/family/hub/api/${text ? `find?q=${encodeURIComponent(text)}&limit=24` : "things?limit=60"}&type=page,text,document,book,audio`).catch(() => null);
  if (mine !== from.turn) return;
  from.things = (got?.things ?? []).filter(thing => thing.app !== "boltagon");
  from.error = got ? (from.things.length ? null : t("nothingFound")) : t("hubSilent");
  drawThings();
}

function drawThings() {
  const listed = new Map(list.items.map(item => [item.source?.uri, item]));
  say("from-status", from.error ?? "");
  el("from-list").replaceChildren(...from.things.map(thing => {
    const item = listed.get(thing.uri);
    const toggleThing = button(t(item ? "out" : "add"), async () => {
      from.busy.add(thing.uri);
      drawThings();
      try {
        if (item) await call(`/api/listening/queue/${item.id}`, "DELETE");
        else await call("/api/listening/queue", "POST", { uri: thing.uri, title: thing.title ?? "", when: "now" });
        from.error = null;
      } catch (error) { from.error = error.message; }
      from.busy.delete(thing.uri);
      await loadList();
    }, { disabled: from.busy.has(thing.uri), ariaLabel: `${t(item ? "out" : "add")}: ${thing.title}` });
    return node("li", {}, node("span", { textContent: thing.title }), toggleThing, node("p", { className: "meta", textContent: [thing.app_name ?? thing.app, item ? t("added") : null].filter(Boolean).join(" · ") }));
  }));
}

/* ---- page ---- */

async function loadVoices() {
  if (!voices.length) voices = (await call("/api/reading/voices").catch(() => ({ voices: [] }))).voices;
  setVoices(voices);
  for (const [id, blank] of [["listen-new-voice", true], ["listen-voice", false]]) {
    const select = el(id), value = select.value;
    select.replaceChildren(...(blank ? [node("option", { value: "", textContent: t("lastVoice") })] : []), ...voices.map(voice => node("option", { value: voice.id, textContent: voice.name })));
    select.value = value;
    if (select.selectedIndex < 0) select.selectedIndex = 0;
  }
}

export function renderListen() {
  for (const item of document.querySelectorAll("[data-listen]")) item.textContent = t(item.dataset.listen);
  for (const item of document.querySelectorAll("[data-listen-aria]")) item.setAttribute("aria-label", t(item.dataset.listenAria));
  el("listen-search").placeholder = t("search");
  el("from-search").placeholder = t("searchApps");
  el("listen-paste").placeholder = t("paste");
  el("queue-fit").replaceChildren(node("option", { value: "", textContent: t("whole") }), ...[10, 20, 30, 45, 60, 90].map(value => node("option", { value: String(value), textContent: t("minutesLeft")(value) })));
  el("player-sleep").replaceChildren(node("option", { value: "", textContent: t("sleep") }), ...[15, 30, 45, 60].map(value => node("option", { value: String(value), textContent: t("minutesLeft")(value) })), node("option", { value: "0", textContent: t("sleepOff") }));
  renderCharacters();
  follow();
}

export function mountListen() {
  mountCharacters(person => {
    el("listen-new-voice").value = person?.voice ?? "";
  });
  el("listen-paste").value = draft.read("reading");
  el("listen-paste").oninput = () => draft.keep("reading", el("listen-paste").value);
  el("listen-new").addEventListener("submit", event => { event.preventDefault(); addText(); });
  el("listen-paste").onkeydown = event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); addText(); } };
  acceptDrop(el("listen-new"));
  document.addEventListener("keydown", playerKeys);
  el("listen-file").onchange = () => addFiles([...el("listen-file").files]);
  let typed;
  el("listen-search").oninput = () => { clearTimeout(typed); typed = setTimeout(loadList, 250); };
  el("from-apps").ontoggle = () => { if (el("from-apps").open) findThings(); };
  let asked;
  el("from-search").oninput = () => { clearTimeout(asked); asked = setTimeout(findThings, 250); };
  el("queue-play").onclick = playList;
  el("queue-fit").onchange = fit;
  el("queue-by").onchange = () => change(() => call("/api/listening/queue/arrange", "POST", { ready_by: el("queue-by").value }));
  el("queue-mode").onchange = () => change(() => call("/api/listening/queue/arrange", "POST", { when: el("queue-mode").value }));
  el("queue-keep").onclick = toggleKeep;
  el("listen-title").onchange = () => patch({ title: el("listen-title").value });
  el("listen-voice").onchange = () => patch({ voice: el("listen-voice").value });
  el("listen-queued").onclick = async () => {
    try {
      await call(`/api/listening/queue/${view.id}`, view.data.queued ? "DELETE" : "POST");
      refresh();
    } catch (error) { say("listen-status", error.message, true); }
  };
  el("listen-source").onclick = async () => {
    const answer = await call("/api/transcripts/open", "POST", { uri: view.data.source.uri }).catch(() => null);
    if (!answer?.ok) say("listen-status", t("openFailed"), true);
  };
  el("listen-download").onchange = () => {
    const format = el("listen-download").value;
    el("listen-download").value = "";
    if (format) node("a", { href: `${path(view.id)}/file?format=${format}`, download: "" }).click();
  };
  el("listen-chapters").onchange = () => {
    const at = el("listen-chapters").value;
    el("listen-chapters").value = "";
    if (at) start(view.id, { at: Number(at) / 1000, play: true });
  };
  el("listen-edit").onclick = () => editText(!view.editing);
  el("listen-editor-cancel").onclick = () => { editText(false); show(view.data); };
  el("listen-editor-save").onclick = async () => {
    const text = el("listen-editor-text").value.trim();
    if (!text) return;
    view.editing = false;
    if (await patch({ text })) editText(false); else view.editing = true;
  };
  el("listen-delete").onclick = () => {
    const made = el("listen-delete");
    if (made.dataset.sure) { delete made.dataset.sure; made.textContent = t("remove"); return removeReading(); }
    made.dataset.sure = "1";
    made.textContent = `${t("remove")}?`;
    setTimeout(() => { delete made.dataset.sure; made.textContent = t("remove"); }, 5000);
  };
  el("listen-now").onclick = async () => { await call(`${path(view.id)}/ahead`, "POST", { start: 0 }).catch(error => say("listen-status", error.message, true)); refresh(); };
  el("listen-cancel").onclick = () => act("POST", "/cancel");
  el("listen-retry").onclick = () => act("POST", "/retry");
  el("player-play").onclick = toggle;
  el("player-previous").onclick = () => jump(-1);
  el("player-next").onclick = () => jump(1);
  el("player-mark").onclick = () => keepMark(player.clips ? player.index : null);
  el("player-rate").onchange = () => {
    audio.defaultPlaybackRate = audio.playbackRate = Number(el("player-rate").value);
    localStorage.setItem("boltagon.rate", el("player-rate").value);
    if (list.chosen) fit();
  };
  el("player-rate").value = localStorage.getItem("boltagon.rate") ?? "1";
  audio.defaultPlaybackRate = audio.playbackRate = Number(el("player-rate").value) || 1;
  el("player-sleep").onchange = setSleep;
  audio.preload = "metadata";
  audio.ontimeupdate = () => {
    follow();
    if (player.until !== null && position() >= player.until) {
      player.until = null;
      audio.pause();
      sendPlace({ at: position() });
      forward(player.data.id);
    } else if (!audio.paused && Math.abs(position() - player.sent) >= 5) {
      player.sent = position();
      sendPlace({ at: player.sent });
    }
  };
  audio.onplay = () => { listening = true; follow(); };
  audio.onpause = () => {
    follow();
    if (listening && player.data && !audio.ended) sendPlace({ at: position() });
  };
  audio.onended = () => {
    if (!player.clips) return finish();
    const line = player.data.lines[player.index];
    const mine = player.turn;
    setTimeout(() => { if (mine === player.turn) clip(player.index + 1, true, mine); }, line?.pause_ms ?? 0);
  };
  if ("mediaSession" in navigator) {
    for (const [action, run] of [["play", toggle], ["pause", () => audio.pause()], ["previoustrack", () => jump(-1)], ["nexttrack", () => jump(1)]]) {
      try { navigator.mediaSession.setActionHandler(action, run); } catch { /* not in this browser */ }
    }
  }
  document.addEventListener("boltagon-dictating", () => audio.pause());        // the microphone would hear the reading
  // A phone keeps the list with its sound, and sends where it is and what was marked when the connection is back.
  import("/api/family/offline.js").then(() => {
    if (!local || localStorage.getItem("boltagon.offline")) off()?.register?.();      // on this computer itself there is nothing to be away from
    if (inList()) loadList();
  }, () => {});
}

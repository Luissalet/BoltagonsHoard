/** The listening library: what is kept to listen, and the player that follows each phrase. */
import { call, clock, el, locale, node, say, sendFile, state, t } from "/core.js";

const audio = new Audio();
audio.preload = "auto";
audio.preservesPitch = true;
const RATES = [0.8, 1, 1.15, 1.3, 1.5, 1.75, 2];
const open = { data: null, index: 0, mode: "file", playing: false, waiting: false, timer: null, gap: null, saved: 0 };
const busy = data => ["queued", "speaking"].includes(data?.state);
const path = id => `/api/listening/${id ?? open.data.id}`;
let voices = [];
let listTimer;

/* ---- the list ---- */

export async function loadReadings() {
  clearTimeout(listTimer);
  const query = el("listen-search").value.trim();
  const { items } = await call(`/api/listening?query=${encodeURIComponent(query)}`, "GET").catch(() => ({ items: [] }));
  el("listen-list").replaceChildren(...items.map(readingRow));
  el("listen-empty").hidden = items.length > 0;
  el("listen-empty").textContent = t(query ? "noReadingMatches" : "noReadings");
  if (state.view === "escuchar" && items.some(busy)) listTimer = setTimeout(loadReadings, 1500);
  return items;
}

function readingRow(item) {
  const left = item.duration_ms ? item.duration_ms - item.position_ms : 0;
  const facts = [
    item.source?.title, item.voice_name,
    busy(item) ? t("preparing")(item.done, item.total) : item.state === "done"
      ? item.finished ? t("heard") : item.position_ms > 3000 ? t("left")(clock(left)) : clock(item.duration_ms) : t(item.state === "error" ? "readingError" : "cancelled"),
  ].filter(Boolean).join(" · ");
  const row = node("li", {}, node("a", { href: `#/escuchar/${item.id}`, textContent: item.title }), node("p", { className: "meta", textContent: facts }));
  if (item.position_ms > 3000 && item.duration_ms && !item.finished) {
    const bar = node("progress", { max: item.duration_ms, value: item.position_ms });
    bar.setAttribute("aria-hidden", "true");
    row.append(bar);
  }
  row.dataset.id = item.id;
  if (item.id === open.data?.id) row.setAttribute("aria-current", "true");
  return row;
}

/* ---- one reading ---- */

export async function showListening(id, at = null) {
  loadReadings();
  loadVoices();
  el("listen-new").hidden = Boolean(id);
  el("listen-open").hidden = !id;
  document.body.classList.toggle("listening-open", Boolean(id));
  if (!id) return;
  try {
    const data = await call(path(id), "GET");
    if (open.data?.id !== id) {
      stop();
      Object.assign(open, { data, index: 0 });
      audio.removeAttribute("src");
      const start = at ?? (data.finished ? 0 : data.position_ms);
      if (data.state === "done") seekTo(start);
      say("listen-status", "");
    } else if (at !== null && data.state === "done") seekTo(at);
    show(data);
  } catch (error) {
    el("listen-text").replaceChildren();
    say("listen-status", error.message, true);
  }
}

function show(data) {
  const redraw = open.shown !== `${data.id}:${data.revision}`;
  open.data = data;
  clearTimeout(open.timer);
  if (document.activeElement !== el("listen-title")) el("listen-title").value = data.title;
  const voice = voices.find(item => item.id === data.voice);
  el("listen-voice").value = data.voice;
  el("listen-meta").textContent = [data.source?.title ?? data.source?.uri, voice?.name ?? data.voice_name, data.duration_ms ? clock(data.duration_ms) : null].filter(Boolean).join(" · ");
  el("listen-source").hidden = !data.source?.uri;
  el("listen-progress").hidden = !busy(data);
  el("listen-progress").querySelector("progress").max = Math.max(1, data.total);
  el("listen-progress").querySelector("progress").value = data.done;
  el("listen-progress").querySelector("span").textContent = t("preparing")(data.done, data.total);
  el("listen-problem").hidden = !["error", "cancelled"].includes(data.state);
  el("listen-problem").querySelector("p").textContent = data.state === "cancelled" ? t("readingCancelled")
    : (locale === "es" ? data.error?.message_es : data.error?.message) ?? t("readingError");
  el("listen-download").querySelectorAll("option[value]").forEach(option => { option.disabled = option.value && !["md", "txt"].includes(option.value) && data.state !== "done"; });
  if (redraw) drawText(data);
  drawChapters(data);
  if (busy(data)) open.timer = setTimeout(refresh, 1000);
  paint();
}

async function refresh() {
  const id = open.data?.id;
  if (!id) return;
  const data = await call(path(id), "GET").catch(() => null);
  if (!data || open.data?.id !== id) return;
  show(data);
  if (open.waiting) playLine(open.index);
  if (!busy(data)) loadReadings();
}

function drawText(data) {
  open.shown = `${data.id}:${data.revision}`;
  const blocks = [];
  let paragraph = null;
  for (const line of data.lines) {
    if (line.paragraph !== paragraph) {
      paragraph = line.paragraph;
      blocks.push(node(line.kind === "heading" ? "h3" : "p", { className: line.kind }));
    }
    const text = line.kind === "heading" ? line.text.replace(/\.$/, "") : line.text;
    const phrase = node("span", { className: "phrase-line", textContent: text });
    phrase.dataset.index = line.index;
    blocks.at(-1).append(phrase, " ");
  }
  el("listen-text").lang = data.lang;
  el("listen-text").replaceChildren(...blocks);
}

function drawChapters(data) {
  const chapters = data.lines.filter(line => line.mark);
  el("listen-chapters").hidden = chapters.length < 2;
  const key = chapters.map(line => `${line.index}:${line.start_ms ?? ""}`).join();
  if (el("listen-chapters").dataset.key === `${data.id}${key}`) return;
  el("listen-chapters").dataset.key = `${data.id}${key}`;
  el("listen-chapters").replaceChildren(...chapters.map(line => {
    const button = node("button", { type: "button" }, node("span", { textContent: line.mark }),
      line.start_ms !== undefined ? node("time", { textContent: clock(line.start_ms) }) : null);
    button.dataset.index = line.index;
    button.onclick = () => jump(line.index, true);
    return node("li", {}, button);
  }));
  const ticks = data.duration_ms ? chapters.slice(1).map(line => {
    const tick = node("i");
    tick.style.left = `${line.start_ms / data.duration_ms * 100}%`;
    return tick;
  }) : [];
  el("listen-ticks").replaceChildren(...ticks);
}

/* ---- the player ---- */

const lineAt = ms => Math.max(0, open.data.lines.findLastIndex(line => line.start_ms <= ms + 20));

function useFile() {
  open.mode = "file";
  const url = new URL(`${path()}/audio?r=${open.data.revision}-${open.data.duration_ms}`, location.href).href;
  if (audio.src !== url) audio.src = url;
  audio.playbackRate = Number(el("listen-rate").value) || 1;
}

function seekTo(ms) {
  useFile();
  audio.currentTime = ms / 1000;
  open.index = lineAt(ms);
  paint(true);
}

/** Before the whole reading is joined, each phrase is its own file and follows the one before. */
function playLine(index) {
  clearTimeout(open.gap);
  const line = open.data.lines[index];
  if (!line) return stop(true);
  open.index = index;
  if (open.data.state === "done") {
    open.waiting = false;
    seekTo(line.start_ms);
    return audio.play().catch(() => stop());
  }
  open.mode = "clips";
  if (line.state !== "ready") {
    if (!open.waiting) call(`${path()}/ahead`, "POST", { start: index }).catch(() => {});
    open.waiting = true;
    clearTimeout(open.timer);
    open.timer = setTimeout(refresh, 350);
    return paint(true);
  }
  open.waiting = false;
  audio.src = line.url;
  audio.playbackRate = Number(el("listen-rate").value) || 1;
  audio.play().catch(() => stop());
  paint(true);
}

function play() {
  if (!open.data || open.data.state === "error") return;
  open.playing = true;
  if (open.data.state === "done") {
    useFile();
    if (audio.currentTime * 1000 >= open.data.duration_ms - 300) audio.currentTime = 0;
    audio.play().catch(() => stop());
  } else playLine(open.index);
  if ("mediaSession" in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: open.data.title, artist: open.data.voice_name, artwork: [{ src: "/icon-512.png", sizes: "512x512" }] });
  paint();
}

function stop(finished = false) {
  open.playing = open.waiting = false;
  clearTimeout(open.gap);
  audio.pause();
  if (open.data) savePlace(finished);
  paint();
}

const toggle = () => (open.playing ? stop() : play());

function jump(index, start = open.playing) {
  if (!open.data?.lines[index]) return;
  open.playing = start;
  if (open.data.state === "done") {
    seekTo(open.data.lines[index].start_ms);
    if (start) play();
  } else if (start) playLine(index);
  else { open.index = index; paint(true); }
}

function savePlace(finished = false) {
  if (open.mode !== "file" || !open.data?.duration_ms || !audio.src) return;
  const ms = finished ? 0 : Math.round(audio.currentTime * 1000);
  open.saved = performance.now();
  Object.assign(open.data, { position_ms: ms, finished });
  fetch(path(), { method: "PATCH", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ position_ms: ms, finished }) }).catch(() => {});
}

audio.ontimeupdate = () => {
  if (open.mode !== "file" || !open.data) return;
  const index = lineAt(audio.currentTime * 1000);
  const moved = index !== open.index;
  open.index = index;
  paint(moved);
  if (open.playing && performance.now() - open.saved > 5000) savePlace();
};
audio.onended = () => {
  if (open.mode === "file") return stop(true);
  const line = open.data.lines[open.index];
  open.gap = setTimeout(() => { if (open.playing) playLine(open.index + 1); }, (line?.pause_ms ?? 0) / audio.playbackRate);
};
audio.onpause = () => { if (open.mode === "file" && open.playing && !audio.ended && !audio.seeking) stop(); };

function paint(follow = false) {
  const data = open.data;
  el("player-bar").hidden = !data || (state.view !== "escuchar" && !open.playing);
  if (!data) return;
  const total = data.duration_ms ?? 0;
  const at = open.mode === "file" && total ? audio.currentTime * 1000 : 0;
  el("listen-play").setAttribute("aria-pressed", String(open.playing));
  el("listen-play").setAttribute("aria-label", t(open.playing ? "pause" : "listen"));
  el("listen-play").classList.toggle("waiting", open.waiting);
  el("player-title").textContent = data.title;
  el("player-title").href = `#/escuchar/${data.id}`;
  el("listen-seek").disabled = !total;
  el("listen-seek").max = total || 1;
  if (!el("listen-seek").matches(":active")) el("listen-seek").value = at;
  el("listen-seek").style.setProperty("--played", total ? at / total : 0);
  el("listen-time").textContent = total ? `${clock(at)} / ${clock(total)}` : t("preparing")(data.done, data.total);
  const chapter = data.lines.findLastIndex(line => line.mark && line.index <= open.index);
  for (const button of el("listen-chapters").querySelectorAll("button")) button.toggleAttribute("aria-current", Number(button.dataset.index) === chapter);
  for (const phrase of el("listen-text").querySelectorAll(".phrase-line.now")) if (Number(phrase.dataset.index) !== open.index) phrase.classList.remove("now");
  const now = el("listen-text").querySelector(`[data-index="${open.index}"]`);
  now?.classList.add("now");
  if (follow && open.playing && now && state.view === "escuchar") {
    const box = now.getBoundingClientRect();
    if (box.top < 90 || box.bottom > innerHeight - 170) now.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }
}

/* ---- adding and changing ---- */

async function add(request) {
  try {
    const made = await request;
    el("listen-paste").value = "";
    say("listen-new-status", "");
    location.hash = `#/escuchar/${made.id}`;
  } catch (error) {
    say("listen-new-status", error.message, true);
  }
}

const addText = () => {
  const text = el("listen-paste").value.trim();
  if (text) add(call("/api/listening", "POST", { text, voice: el("listen-new-voice").value || null }));
};

async function addFiles(files) {
  for (const file of files) {
    const query = new URLSearchParams({ name: file.name, ...(el("listen-new-voice").value ? { voice: el("listen-new-voice").value } : {}) });
    await add(sendFile(`/api/listening/upload?${query}`, file, share => say("listen-new-status", t("uploading")(file.name, Math.round(share * 100)))));
  }
  el("listen-file").value = "";
}

async function change(values) {
  const again = "voice" in values || "text" in values;
  if (again && open.playing) stop();
  try {
    const data = await call(path(), "PATCH", values);
    if (again) { audio.removeAttribute("src"); open.mode = "clips"; }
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
  el("listen-text").hidden = start;
  if (!start) return;
  const { text } = await call(`${path()}?text=true`, "GET");
  el("listen-editor-text").value = text;
  el("listen-editor-text").focus();
}

async function loadVoices() {
  if (voices.length) return;
  const answer = await call("/api/reading/voices", "GET").catch(() => null);
  voices = answer?.voices ?? [];
  renderListening();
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
  el("listen-rate").replaceChildren(...RATES.map(rate => node("option", { value: rate, textContent: `${rate.toLocaleString(locale)}×` })));
  el("listen-rate").value = localStorage.getItem("boltagon.rate") || 1;
  el("listen-paste").placeholder = t("pasteText");
  el("listen-search").placeholder = t("searchReadings");
  if (open.data) paint();
}

export function mountListening() {
  let timer;
  el("listen-search").oninput = () => { clearTimeout(timer); timer = setTimeout(loadReadings, 250); };
  el("listen-add").onclick = addText;
  el("listen-paste").onkeydown = event => { if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) addText(); };
  el("listen-file").onchange = () => addFiles([...el("listen-file").files]);
  const zone = el("listen-new");
  for (const type of ["dragenter", "dragover"]) zone.addEventListener(type, event => { event.preventDefault(); zone.classList.add("over"); });
  for (const type of ["dragleave", "drop"]) zone.addEventListener(type, () => zone.classList.remove("over"));
  zone.addEventListener("drop", event => {
    event.preventDefault();
    if (event.dataTransfer.files.length) return addFiles([...event.dataTransfer.files]);
    const text = event.dataTransfer.getData("text/plain");
    if (text) { el("listen-paste").value = text; addText(); }
  });
  el("listen-play").onclick = toggle;
  el("listen-back").onclick = () => jump(open.index - 1);
  el("listen-next").onclick = () => jump(open.index + 1);
  el("listen-seek").oninput = () => { if (open.data?.state === "done") seekTo(Number(el("listen-seek").value)); };
  el("listen-rate").onchange = () => { audio.playbackRate = Number(el("listen-rate").value); localStorage.setItem("boltagon.rate", el("listen-rate").value); };
  el("listen-text").onclick = event => {
    const phrase = event.target.closest(".phrase-line");
    if (phrase && getSelection().isCollapsed) jump(Number(phrase.dataset.index), true);
  };
  el("listen-title").onchange = () => change({ title: el("listen-title").value });
  el("listen-voice").onchange = () => change({ voice: el("listen-voice").value });
  el("listen-edit").onclick = () => editText(el("listen-editor").hidden);
  el("listen-editor-cancel").onclick = () => editText(false);
  el("listen-editor-save").onclick = async () => { if (await change({ text: el("listen-editor-text").value })) editText(false); };
  el("listen-source").onclick = () => call("/api/transcripts/open", "POST", { uri: open.data.source.uri }).then(
    answer => { if (!answer.ok) throw new Error(); }).catch(() => say("listen-status", t("openFailed"), true));
  el("listen-cancel").onclick = async () => { show(await call(`${path()}/cancel`, "POST", {})); };
  el("listen-retry").onclick = async () => { show(await call(`${path()}/retry`, "POST", {})); };
  el("listen-download").onchange = () => {
    const format = el("listen-download").value;
    el("listen-download").value = "";
    if (format) node("a", { href: `${path()}/file?format=${format}`, download: "" }).click();
  };
  el("listen-delete").onclick = async () => {
    const { id } = open.data;
    stop();
    await call(path(id), "DELETE");
    open.data = null;
    paint();
    location.hash = "#/escuchar";
    const restore = node("button", { type: "button", textContent: t("restore") });
    restore.onclick = async () => { await call(`${path(id)}/restore`, "POST", {}); el("listen-new-status").replaceChildren(); location.hash = `#/escuchar/${id}`; };
    el("listen-new-status").replaceChildren(t("readingRemoved") + " ", restore);
  };
  document.addEventListener("keydown", event => {
    if (state.view !== "escuchar" || !open.data || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target.closest("input, textarea, select, button, a, [contenteditable]")) return;
    const run = { k: toggle, ArrowLeft: () => jump(open.index - 1), ArrowRight: () => jump(open.index + 1) }[event.key];
    if (run) { event.preventDefault(); run(); }
  });
  if ("mediaSession" in navigator) {
    for (const [action, run] of [["play", play], ["pause", () => stop()], ["previoustrack", () => jump(open.index - 1)], ["nexttrack", () => jump(open.index + 1)]]) navigator.mediaSession.setActionHandler(action, run);
  }
  addEventListener("pagehide", () => { if (open.playing) savePlace(); });
}

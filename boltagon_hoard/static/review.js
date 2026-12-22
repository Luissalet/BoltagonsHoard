/** One transcript: its sound, its phrases, who says them and where it goes. */
import { api, call, clock, copyText, el, facts, iconButton, locale, menu, node, say, state, t, toast } from "/core.js";
import { showPlaces } from "/deliver.js";
import { followProposals, phraseChanges, proposedForPhrase, proposedPhrases, proposedText, proposedTitle } from "/proposed.js";
import { loadLibrary } from "/library.js";
import { Wave } from "/wave.js";

const RATES = [1, 1.25, 1.5, 2];
const FORMATS = [["srt", "SRT"], ["vtt", "WebVTT"], ["txt", "TXT"], ["md", "Markdown"], ["json", "JSON"]];
export const review = { data: null, player: null, timer: null, until: null };
let wave;
const base = () => `/api/transcripts/${review.data.id}`;
const busy = data => ["queued", "running"].includes(data.status);

/** ``mine`` is the phrase somebody was writing (`{ key, was }`): when another window or an agent has changed the transcript
 *  meanwhile, it goes in anyway if that phrase is still the one it was; if it is another one now, the person decides. */
async function act(path, method, body, message, mine = null) {
  try {
    const result = await call(base() + path, method, body);
    if (result.segments) showReview(result);
    say("review-status", typeof message === "function" ? message(result) : message ?? "");
    return result;
  } catch (error) {
    if (error.code === "revision_conflict" && mine) {
      const now = await call(base(), "GET").catch(() => null), theirs = now?.segments.find(item => item.key === mine.key);
      if (theirs) {
        const again = () => act(path, method, { ...body, revision: review.data.revision }, message, { key: mine.key, was: review.data.segments.find(item => item.key === mine.key)?.text });
        showReview(now);
        if (theirs.text === mine.was) return again();
        toast(`${error.message} ${t("yours")(body.text)}`, t("use"), again);
        return null;
      }
    }
    say("review-status", error.message, true);
    toast(error.message);
    if (error.code === "revision_conflict") openReview(review.data.id);
    return null;
  }
}

export async function openReview(id, target) {
  clearTimeout(review.timer);
  el("review").hidden = !id;
  el("review-tools").hidden = !id;
  el("review-empty").hidden = Boolean(id);
  if (!id) return;
  try {
    const data = await call(`/api/transcripts/${id}`, "GET");
    if (state.view !== "t" || state.id !== id) return;
    if (review.data?.id !== id) {
      review.player?.pause();
      Object.assign(review, { player: null, sound: null, until: null });
      el("player").replaceChildren();
      el("review-scroll").scrollTop = 0;
      say("review-status", "");
    }
    showReview(data);
    followProposals(data.uri, () => { if (review.data?.id === id) drawPhrases(review.data); });
    if (target) {
      const phrase = data.segments.find(item => item.key === target.phrase)
        ?? data.segments.findLast(item => target.at !== null && item.start_ms <= target.at);
      if (phrase) {
        rowOf(phrase.key)?.scrollIntoView({ block: "center" });
        goTo(target.at !== null ? target.at / 1000 : phrase.start_ms / 1000);
      }
    }
    if (!busy(data)) loadVoices(id);
    if (busy(data)) review.timer = setTimeout(() => openReview(id), 1500);
    else if (review.wasBusy) loadLibrary();
    review.wasBusy = busy(data);
  } catch (error) {
    review.data = null;
    el("review").hidden = el("review-tools").hidden = true;
    el("review-empty").hidden = false;
    toast(error.message);
  }
}

const rowOf = key => el("phrases").querySelector(`[data-key="${CSS.escape(key)}"]`);

/* ---- the sound ---- */

function goTo(seconds) {
  if (!review.player) return wave.move(seconds);
  review.until = null;
  review.player.currentTime = seconds;
  follow();
}

function playPhrase(item) {
  if (!review.player) return;
  review.until = item.end_ms / 1000;
  review.player.currentTime = item.start_ms / 1000;
  review.player.play().catch(() => {});
}

const togglePlay = () => {
  if (!review.player) return;
  review.until = null;
  review.player.paused ? review.player.play().catch(() => {}) : review.player.pause();
};

function step(by) {
  const at = (review.player?.currentTime ?? 0) * 1000;
  const items = review.data.segments;
  const now = items.findLastIndex(item => item.start_ms <= at + 20);
  const item = items[Math.min(items.length - 1, Math.max(0, now + by))];
  if (item) goTo(item.start_ms / 1000);
}

function follow() {
  const { player, data } = review;
  if (!player || !data) return;
  const seconds = player.currentTime;
  if (review.until !== null && seconds >= review.until + 0.1) {
    review.until = null;
    player.pause();
  }
  wave.move(seconds);
  el("wave-time").textContent = t("of")(clock(seconds * 1000), clock((player.duration || data.duration_ms / 1000 || 0) * 1000));
  const current = data.segments.findLast(item => item.start_ms <= seconds * 1000 + 20)?.key;
  if (current === review.current) return;
  review.current = current;
  for (const row of el("phrases").children) row.classList.toggle("current", row.dataset.key === current);
  const row = current && !player.paused ? rowOf(current) : null;
  const area = el("review-scroll").getBoundingClientRect(), box = row?.getBoundingClientRect();
  if (box && (box.top < area.top + 20 || box.bottom > area.bottom - 60)) {
    row.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }
}

async function mountPlayer(data) {
  el("sound").hidden = !data.media && !data.segments.length;
  el("wave-play").disabled = el("wave-back").disabled = el("wave-next").disabled = !data.media;
  wave.show(review.sound, data.segments, (data.duration_ms ?? 0) / 1000);
  if (!data.media) { el("wave-time").textContent = clock(data.duration_ms ?? 0); return wave.move(0); }
  if (review.player) return;
  const player = review.player = node(data.media.mime.startsWith("video/") ? "video" : "audio", { preload: "metadata", src: base() + "/media", volume: Number(el("wave-volume").value) });
  player.playbackRate = Number(localStorage.getItem("boltagon.reviewRate")) || 1;
  player.ontimeupdate = player.onloadedmetadata = follow;
  const tick = () => { if (!player.paused) { follow(); requestAnimationFrame(tick); } };
  player.onplay = player.onpause = () => {
    el("wave-play").setAttribute("aria-pressed", String(!player.paused));
    paintLabels();
    tick();
  };
  player.onclick = togglePlay;
  el("player").replaceChildren(player);
  el("wave-play").setAttribute("aria-pressed", "false");
  review.current = null;
  wave.move(0);
  const { id } = data;
  const sound = await api(`/api/transcripts/${id}/shape`).catch(() => null);
  if (review.data?.id !== id) return;
  review.sound = sound;
  wave.show(sound, review.data.segments, (review.data.duration_ms ?? 0) / 1000);
}

/* ---- the phrases ---- */

function caretWord(box) {
  const selection = getSelection();
  if (!selection.rangeCount || !box.contains(selection.anchorNode)) return review.caret?.key === box.dataset.key ? review.caret.word : 0;
  const range = selection.getRangeAt(0).cloneRange();
  range.selectNodeContents(box);
  range.setEnd(selection.anchorNode, selection.anchorOffset);
  return range.toString().trim().split(/\s+/).filter(Boolean).length;
}

function phraseRow(item, index, all) {
  const revision = () => review.data.revision;
  const path = `/segments/${encodeURIComponent(item.key)}`;
  const time = node("button", { type: "button", className: "time", textContent: clock(item.start_ms), title: t("play")(clock(item.start_ms)), disabled: !review.data.media, onclick: () => playPhrase(item) });
  time.setAttribute("aria-label", t("play")(clock(item.start_ms)));
  const speaker = node("input", { className: "speaker", value: item.speaker ?? "", placeholder: t("speaker"), maxLength: 80, title: item.speaker ?? "" });
  speaker.setAttribute("aria-label", t("speaker"));
  speaker.setAttribute("list", "speakers");
  speaker.onchange = () => act(path, "PATCH", { speaker: speaker.value, revision: revision() });
  const text = node("div", { className: "text", textContent: item.text, contentEditable: "plaintext-only", spellcheck: false, lang: item.language || "" });
  text.dataset.key = item.key;
  text.setAttribute("role", "textbox");
  text.setAttribute("aria-label", t("phraseText"));
  text.onfocus = () => { text.spellcheck = true; };
  text.onkeydown = event => {
    if (event.key === "Enter") { event.preventDefault(); text.blur(); }
    if (event.key === "Escape") { text.textContent = item.text; text.blur(); }
  };
  text.onkeyup = text.onmouseup = () => { review.caret = { key: item.key, word: caretWord(text) }; };
  text.onblur = () => {
    const value = text.textContent.replace(/\s+/g, " ").trim();
    if (value !== item.text) act(path, "PATCH", { text: value, revision: revision() }, undefined, { key: item.key, was: item.text });
  };
  const proposed = proposedForPhrase(item.key);
  const said = node("div", { className: "said" }, proposedText(path.slice(1) + "/text", item.text) ?? text, ...proposed.removal);
  const recognise = async language => {
    const line = node("p", { className: "proposed-swap", textContent: t("recognising") });
    said.querySelector("p")?.remove();
    said.append(line);
    try {
      const answer = await call(base() + path + "/recognise", "POST", language ? { language } : {});
      line.replaceChildren(node("ins", { textContent: answer.text || t("proposal")("") }),
        node("button", { type: "button", className: "h-btn h-btn-s", textContent: t("use"), disabled: !answer.text, onclick: () => act(path, "PATCH", { text: answer.text, language: answer.language, revision: revision() }) }),
        node("button", { type: "button", className: "h-btn h-btn-0 h-btn-s", textContent: t("dismiss"), onclick: () => line.remove() }));
    } catch (error) {
      line.textContent = error.message;
    }
  };
  const more = iconButton("puntos", t("more"), () => menu(more, [
    [t("again"), () => recognise(), !review.data.media],
    [t(locale === "es" ? "againEn" : "againEs"), () => recognise(locale === "es" ? "en" : "es"), !review.data.media],
    [t("merge"), () => act(path + "/merge", "POST", { revision: revision() }), index === all.length - 1],
    [t("split"), () => {
      const word = review.caret?.key === item.key ? review.caret.word : 0;
      if (!word || word >= item.text.split(" ").length) return toast(t("splitHelp"));
      act(path + "/split", "POST", { word, revision: revision() });
    }],
    [t("drop"), () => act(`${path}?revision=${revision()}`, "DELETE").then(done => done && toast(t("dropped"), t("undo"), () => act("/undo", "POST", {})))],
  ]), "h-btn h-btn-0 h-btn-i more");
  const row = node("li", { className: "phrase" }, time, node("div", { className: "who" }, speaker, ...proposed.speaker, ...proposed.times), said, more);
  row.dataset.key = item.key;
  row.dataset.phraseChange = phraseChanges(item.key);
  row.classList.toggle("same", index > 0 && Boolean(item.speaker) && all[index - 1].speaker === item.speaker && !proposed.speaker.length && !proposed.times.length);
  row.classList.toggle("leaving", proposed.removal.length > 0);
  row.classList.toggle("current", item.key === review.current);
  return row;
}

/** The phrases with what is proposed for them in its place. What somebody is typing is left alone. */
function drawPhrases(data) {
  if (document.activeElement?.closest?.("#phrases") && document.activeElement.matches("[contenteditable], input")) return;
  const added = proposedPhrases();
  const ghosts = after => added.filter(entry => entry.after === after).map(({ item, controls, id }) => {
    const row = node("li", { className: "phrase arriving" }, node("span", { className: "time", textContent: clock(item.start_ms) }), node("div", { className: "who" }, node("span", { className: "speaker", textContent: item.speaker ?? "" })),
      node("div", { className: "said" }, node("ins", { textContent: item.text }), " ", controls));
    row.dataset.phraseChange = id;
    return row;
  });
  el("phrases").replaceChildren(...ghosts(null), ...data.segments.flatMap((item, index, all) => [phraseRow(item, index, all), ...ghosts(item.key)]));
  const title = proposedTitle();
  el("review-title-change").hidden = !title.length;
  el("review-title-change").replaceChildren(...title);
  el("review-document-text").replaceChildren(proposedText("document", data.document) ?? data.document);
}

/** Telling apart who speaks, and the names that a voice may have: they are asked, with how likely they are, and written with a yes. */
async function loadVoices(id) {
  const before = review.voices?.transcript_id === id ? review.voices.state : null;
  clearTimeout(review.voicesTimer);
  loadKnown();
  const found = await call(`/api/transcripts/${id}/voices`, "GET").catch(() => null);
  if (review.data?.id !== id) return;
  review.voices = found;
  if (found?.state === "working") review.voicesTimer = setTimeout(() => loadVoices(id), 1200);
  else if (before === "working") {
    if (found?.state === "failed") toast((locale === "es" && found.error?.message_es) || found.error?.message);
    else toast(t("voicesDone"), t("undo"), () => act("/undo", "POST", {}));
    return openReview(id);
  }
  drawVoices(review.data);
}

/** The model comes once, when somebody asks for it; meanwhile it says how much has arrived. */
async function fetchVoicesModel(id) {
  let model = (await call("/api/speech/models/speakers/install", "POST", {}).catch(error => toast(error.message)))?.models.find(item => item.id === "speakers");
  while (model?.state === "fetching" && review.data?.id === id) {
    el("voices-apart").replaceChildren(node("span", { className: "h-carga", role: "status", textContent: t("voicesFetching")(Math.round(model.progress * 100)) }));
    await new Promise(done => setTimeout(done, 1000));
    model = (await api("/api/speech/models").catch(() => null))?.models.find(item => item.id === "speakers");
  }
  if (model?.error) toast(model.error);
  if (review.data?.id === id) loadVoices(id);
}

function drawApart(data) {
  const found = review.voices?.transcript_id === data.id ? review.voices : null, id = data.id;
  const ask = async (path, body) => { if (await act(path, "POST", body)) loadVoices(id); };
  const rows = (found?.voices ?? []).filter(voice => voice.maybe).map(({ label, maybe }) => node("div", { role: "group" },
    node("span", {}, t("voiceIs")(label), node("b", { textContent: maybe.name }), "?", node("i", { textContent: `${Math.round(maybe.confidence * 100)} %` })),
    node("button", { type: "button", className: "h-btn h-btn-s", textContent: t("yes"), onclick: () => ask("/voices/name", { speaker: label, name: maybe.name, uri: maybe.uri }) }),
    node("button", { type: "button", className: "h-btn h-btn-0 h-btn-s", textContent: t("no"), onclick: () => ask("/voices/refuse", { speaker: label }) })));
  if (found?.state === "working") rows.push(node("span", { className: "h-carga", role: "status", textContent: t("voicesWorking")(Math.round(found.progress * 100)) }));
  else if (found?.can && !found.installed) rows.push(node("button", { type: "button", className: "h-btn h-btn-s", textContent: t("voicesFetch"), onclick: () => fetchVoicesModel(id) }));
  else if (found?.can && !found.voices.length) rows.push(node("button", { type: "button", className: "h-btn h-btn-s", textContent: t("voicesApart"), onclick: () => ask("/voices", { label: t("voiceLabel") }) }));
  el("voices-apart").replaceChildren(...rows);
  return rows.length > 0;
}

/** The people whose voice is remembered on this computer: their name can be changed, and they can be forgotten. */
async function loadKnown() {
  const { people } = await api("/api/speech/speakers/people").catch(() => ({ people: [] }));
  el("known-part").hidden = !people.length;
  el("known").replaceChildren(...people.map(({ id, name }) => {
    const field = node("input", { value: name, maxLength: 80 }), forget = node("button", { type: "button", className: "h-btn h-btn-0 h-btn-s", textContent: t("forgetVoice") });
    field.setAttribute("aria-label", `${t("knownVoices")}: ${name}`);
    field.onchange = () => call(`/api/speech/speakers/people/${id}`, "PATCH", { name: field.value.trim() || name }).catch(error => toast(error.message)).then(loadKnown);
    forget.onclick = async () => {              // it cannot be undone: the second press does it
      if (!forget.dataset.sure) {
        forget.dataset.sure = "1";
        Object.assign(forget, { textContent: t("forgetVoiceNow"), className: "h-btn h-btn-x h-btn-s" });
        setTimeout(() => { if (forget.isConnected) loadKnown(); }, 5000);
        return;
      }
      await call(`/api/speech/speakers/people/${id}`, "DELETE").then(() => toast(t("voiceForgotten")(name)), error => toast(error.message));
      loadKnown();
    };
    return node("li", {}, field, forget);
  }));
}

function drawVoices(data) {
  const spoken = new Map();
  for (const item of data.segments) spoken.set(item.speaker || "", (spoken.get(item.speaker || "") ?? 0) + item.end_ms - item.start_ms);
  const total = [...spoken.values()].reduce((sum, value) => sum + value, 0) || 1;
  const unknown = spoken.size === 1 && spoken.has("");
  el("voices-part").hidden = !drawApart(data) && (!data.segments.length || unknown);
  el("voices").replaceChildren(...(unknown ? [] : [...spoken]).map(([name, value]) => {
    const field = node("input", { value: name, placeholder: t("nameVoice"), maxLength: 80 });
    field.setAttribute("aria-label", `${t("speaker")}: ${name || t("unnamed")}`);
    field.onchange = async () => { if (await act("/voices/name", "POST", { speaker: name, name: field.value.trim() }, result => t("replaced")(result.replaced))) loadVoices(data.id); };
    field.disabled = !name;
    const bar = node("div", { className: "h-prog h-neutro" });
    bar.style.setProperty("--v", value / total);
    return node("li", {}, field, bar, node("small", { textContent: `${Math.round(value / total * 100)} %` }));
  }));
}

const when = value => new Date(value).toLocaleString(locale === "es" ? "es-ES" : "en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).replace(/[.]/g, "");

function showReview(data) {
  const typing = document.activeElement?.closest?.("#phrases, #review-title");
  const active = busy(data);
  review.data = data;
  if (document.activeElement !== el("review-title")) el("review-title").value = data.title;
  document.querySelector("#view-t").dataset.hoardThing = data.uri;
  el("review-meta").replaceChildren(...facts([
    [t("kind"), t("source")[data.source]], [t("length"), data.duration_ms ? clock(data.duration_ms) : null], [t("when"), when(data.created_at)],
    [t("language"), { es: t("spanish"), en: t("english") }[data.language?.slice(0, 2)] ?? data.language], [t("phrases"), String(data.segments_count || "")], [t("file"), data.media?.name],
  ]));
  el("review-progress").hidden = !active;
  el("review-progress").querySelector(".h-prog").style.setProperty("--v", data.progress);
  el("review-progress").querySelector("span").textContent = `${t(data.status)}, ${Math.round(data.progress * 100)} %`;
  el("review-error").hidden = !["error", "cancelled"].includes(data.status);
  el("review-error").querySelector("p").textContent = [t(data.status), (locale === "es" && data.error?.message_es) || data.error?.message].filter(Boolean).join(". ");
  el("review-retry").hidden = !data.media;
  showPlaces("review-places", !active && (data.document || data.segments.length) ? data.uri : null, () => review.data.title);
  el("review-document").hidden = !data.document;
  el("review-undo").disabled = !data.can_undo || active;
  el("review-copy").disabled = !data.document && !data.text;
  for (const id of ["replace-form", "send-form"]) el(id).hidden = active || !data.segments.length;
  mountPlayer(data);
  drawVoices(data);
  el("review-export").replaceChildren(...FORMATS.map(([format, label]) => {
    const link = node("a", { className: "h-btn h-btn-s", href: `${base()}/export?format=${format}`, download: "", textContent: label, title: t(format) });
    link.setAttribute("aria-disabled", String(active || (!data.segments.length && !["txt", "md"].includes(format))));
    return link;
  }), ...(data.media ? [node("a", { className: "h-btn h-btn-s", href: base() + "/media", download: data.media.name, textContent: t("sound") })] : []));
  el("sends").replaceChildren(...data.sends.map(sent => {
    const uri = sent.receipt.result?.uri;
    return node("li", {}, `${t("sentTo")[sent.app] ?? sent.app}, ${when(sent.created_at)}`,
      uri ? node("button", { type: "button", className: "h-btn h-btn-0 h-btn-s", textContent: t("open"), onclick: () => openUri(uri) }) : null);
  }));
  el("phrases-empty").hidden = active || data.segments.length > 0 || Boolean(data.document);
  if (typing && active) return;
  el("speakers")?.remove();
  el("review-tools").append(node("datalist", { id: "speakers" }, ...[...new Set(data.segments.map(item => item.speaker).filter(Boolean))].map(value => node("option", { value }))));
  drawPhrases(data);
}

async function openUri(uri) {
  const answer = await call("/api/transcripts/open", "POST", { uri }).catch(() => null);
  if (!answer?.ok) toast(t("openFailed"));
}

export async function loadProjects() {
  const { items } = await api("/api/transcripts/projects").catch(() => ({ items: [] }));
  const chosen = el("send-project").value;
  el("send-project").replaceChildren(node("option", { value: "", textContent: t("noProject") }), ...items.map(item => node("option", { value: item.id, textContent: item.name })));
  el("send-project").value = items.some(item => item.id === chosen) ? chosen : "";
}

function paintLabels() {
  const label = t(review.player && !review.player.paused ? "pause" : "listen");
  Object.assign(el("wave-play"), { title: label }).setAttribute("aria-label", label);
}

export function renderReview() {
  const rate = Number(localStorage.getItem("boltagon.reviewRate")) || 1;
  el("wave-rate").replaceChildren(...RATES.map(value => {
    const button = node("button", { type: "button", textContent: `${value.toLocaleString(locale)}×` });
    button.setAttribute("aria-pressed", String(value === rate));
    button.onclick = () => {
      localStorage.setItem("boltagon.reviewRate", value);
      if (review.player) review.player.playbackRate = value;
      renderReview();
    };
    return button;
  }));
  paintLabels();
  if (review.data) showReview(review.data);
}

export const reviewActions = { play: togglePlay, undo: () => act("/undo", "POST", {}), copy: () => copyText(review.data.document || review.data.text, "review-status") };

export function mountReview() {
  wave = new Wave(el("wave"), goTo);
  document.addEventListener("hoard-proposal-applied", ({ detail }) => { if (detail.uri === review.data?.uri) openReview(review.data.id); });
  el("wave-play").onclick = togglePlay;
  el("wave-back").onclick = () => step(-1);
  el("wave-next").onclick = () => step(1);
  el("wave-volume").oninput = () => { if (review.player) review.player.volume = Number(el("wave-volume").value); };
  el("review-title").onchange = () => act("", "PATCH", { title: el("review-title").value }).then(loadLibrary);
  el("review-title").onkeydown = event => { if (event.key === "Enter") el("review-title").blur(); };
  el("review-copy").onclick = async () => { await reviewActions.copy(); toast(el("review-status").textContent); };
  el("review-undo").onclick = reviewActions.undo;
  el("review-cancel").onclick = () => act("/cancel", "POST", {});
  el("review-retry").onclick = async () => { const { id } = review.data; await act("/retry", "POST", {}); openReview(id); };
  el("review-delete").onclick = async () => {
    const { id } = review.data;
    if (!await act("", "DELETE")) return;
    review.player?.pause();
    location.hash = "#/transcripciones";
    toast(t("removed"), t("restore"), async () => { await call(`/api/transcripts/${id}/restore`, "POST", {}); location.hash = `#/t/${id}`; });
  };
  el("replace-form").onsubmit = event => {
    event.preventDefault();
    act("/replace", "POST", { find: el("replace-find").value.trim(), replacement: el("replace-by").value.trim(), revision: review.data.revision }, result => t("replaced")(result.replaced));
  };
  el("send-form").onsubmit = async event => {
    event.preventDefault();
    el("send").disabled = true;
    say("review-status", t("sending"));
    await act("/send", "POST", { target: el("send-target").value, project_id: el("send-project").value || null }, t("sent"));
    el("send").disabled = false;
  };
}

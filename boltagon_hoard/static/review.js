import { api, call, clock, copyText, el, locale, node, say, state, t } from "/core.js";
import { followProposals, phraseChanges, proposedForPhrase, proposedPhrases, proposedText, proposedTitle } from "/proposed.js";

export const review = { data: null, player: null, timer: null, until: null };
const base = () => `/api/transcripts/${review.data.id}`;

async function act(path, method, body, message) {
  try {
    const result = await call(base() + path, method, body);
    if (result.segments) showReview(result);
    say("review-status", typeof message === "function" ? message(result) : message ?? "");
    return result;
  } catch (error) {
    say("review-status", error.message, true);
    if (error.code === "revision_conflict") openReview(review.data.id);
    return null;
  }
}

export async function openReview(id, target) {
  clearTimeout(review.timer);
  try {
    const data = await call(`/api/transcripts/${id}`, "GET");
    if (state.view !== "t") return;
    if (review.data?.id !== id) {
      review.player = null;
      el("player").replaceChildren();
      say("review-status", "");
    }
    showReview(data);
    followProposals(data.uri, () => { if (review.data?.id === id) drawPhrases(review.data); });
    if (target) {
      const phrase = data.segments.find(item => item.key === target.phrase)
        ?? data.segments.findLast(item => target.at !== null && item.start_ms <= target.at);
      const row = phrase && el("phrases").querySelector(`[data-key="${CSS.escape(phrase.key)}"]`);
      row?.scrollIntoView({ block: "center" });
      row?.classList.add("current");
      if (phrase && review.player) review.player.currentTime = phrase.start_ms / 1000;
    }
    if (["queued", "running"].includes(data.status)) review.timer = setTimeout(() => openReview(id), 1500);
  } catch (error) {
    el("review-tools").hidden = true;
    el("phrases").replaceChildren();
    el("review-error").hidden = false;
    el("review-error").querySelector("p").textContent = error.message;
    el("review-retry").hidden = true;
  }
}

function playPhrase(item) {
  if (!review.player) return;
  review.until = item.end_ms / 1000;
  review.player.currentTime = item.start_ms / 1000;
  review.player.play().catch(() => {});
}

function mountPlayer(data) {
  if (!data.media || review.player) return;
  const kind = data.media.mime.startsWith("video/") ? "video" : "audio";
  const player = review.player = node(kind, { controls: true, preload: "metadata", src: base() + "/media" });
  player.ontimeupdate = () => {
    const ms = player.currentTime * 1000;
    if (review.until !== null && player.currentTime >= review.until + 0.1) {
      review.until = null;
      player.pause();
    }
    let current = null;
    for (const item of review.data.segments) if (item.start_ms <= ms + 20) current = item.key;
    for (const row of el("phrases").children) row.classList.toggle("current", row.dataset.key === current);
  };
  player.onseeking = () => { if (Math.abs(player.currentTime - (review.until ?? -1)) > 30) review.until = null; };
  el("player").replaceChildren(player);
}

function caretWord(box) {
  const selection = getSelection();
  if (!selection.rangeCount || !box.contains(selection.anchorNode)) return review.caret?.key === box.dataset.key ? review.caret.word : 0;
  const range = selection.getRangeAt(0).cloneRange();
  range.selectNodeContents(box);
  range.setEnd(selection.anchorNode, selection.anchorOffset);
  return range.toString().trim().split(/\s+/).filter(Boolean).length;
}

function phraseRow(item) {
  const revision = () => review.data.revision;
  const path = `/segments/${encodeURIComponent(item.key)}`;
  const time = node("button", { type: "button", className: "time", textContent: clock(item.start_ms), title: t("play")(clock(item.start_ms)), disabled: !review.data.media });
  time.setAttribute("aria-label", t("play")(clock(item.start_ms)));
  time.onclick = () => playPhrase(item);
  const speaker = node("input", { className: "speaker", value: item.speaker ?? "", placeholder: t("speaker"), maxLength: 80 });
  speaker.setAttribute("aria-label", t("speaker"));
  speaker.setAttribute("list", "speakers");
  speaker.onchange = () => act(path, "PATCH", { speaker: speaker.value, revision: revision() });
  const text = node("div", { className: "text", textContent: item.text, contentEditable: "plaintext-only", spellcheck: true, lang: item.language || "" });
  text.dataset.key = item.key;
  text.setAttribute("role", "textbox");
  text.setAttribute("aria-label", t("phraseText"));
  const save = () => {
    const value = text.textContent.replace(/\s+/g, " ").trim();
    if (value !== item.text) act(path, "PATCH", { text: value, revision: revision() });
  };
  text.onkeydown = event => {
    if (event.key === "Enter") { event.preventDefault(); text.blur(); }
    if (event.key === "Escape") { text.textContent = item.text; text.blur(); }
  };
  text.onkeyup = text.onmouseup = () => { review.caret = { key: item.key, word: caretWord(text) }; };
  text.onblur = save;
  const proposed = proposedForPhrase(item.key);
  const said = node("div", { className: "said" }, node("div", { className: "who" }, speaker, ...proposed.speaker, ...proposed.times), proposedText(path.slice(1) + "/text", item.text) ?? text, ...proposed.removal);
  const recognise = async language => {
    const line = node("p", { className: "proposal", textContent: t("recognising") });
    said.querySelector(".proposal")?.remove();
    said.append(line);
    try {
      const answer = await call(base() + path + "/recognise", "POST", language ? { language } : {});
      const use = node("button", { type: "button", textContent: t("use"), disabled: !answer.text });
      use.onclick = () => act(path, "PATCH", { text: answer.text, language: answer.language, revision: revision() });
      const dismiss = node("button", { type: "button", textContent: t("dismiss") });
      dismiss.onclick = () => line.remove();
      line.replaceChildren(node("span", { textContent: t("proposal")(answer.text) }), use, dismiss);
    } catch (error) {
      line.textContent = error.message;
    }
  };
  const more = node("details", { className: "more" });
  const entry = (label, run, disabled = false) => {
    const button = node("button", { type: "button", textContent: label, disabled });
    button.onclick = () => { more.open = false; run(); };
    return button;
  };
  const summary = node("summary", { textContent: "⋯" });
  summary.setAttribute("aria-label", t("more"));
  const last = review.data.segments.at(-1)?.key === item.key;
  more.append(summary, node("div", { className: "menu" },
    entry(t("again"), () => recognise(), !review.data.media),
    entry(t(locale === "es" ? "againEn" : "againEs"), () => recognise(locale === "es" ? "en" : "es"), !review.data.media),
    entry(t("merge"), () => act(path + "/merge", "POST", { revision: revision() }), last),
    entry(t("split"), () => {
      const word = review.caret?.key === item.key ? review.caret.word : 0;
      if (!word || word >= item.text.split(" ").length) return say("review-status", t("splitHelp"), true);
      act(path + "/split", "POST", { word, revision: revision() });
    }),
    entry(t("drop"), () => act(`${path}?revision=${revision()}`, "DELETE"))));
  const row = node("li", { className: "phrase" }, time, said, more);
  row.dataset.key = item.key;
  row.dataset.phraseChange = phraseChanges(item.key);
  row.classList.toggle("leaving", proposed.removal.length > 0);
  return row;
}

/** The phrases with what is proposed for them in its place. What somebody is typing is left alone. */
function drawPhrases(data) {
  if (document.activeElement?.closest?.("#phrases")?.contains(document.activeElement) && document.activeElement.matches("[contenteditable], input")) return;
  const added = proposedPhrases();
  const ghosts = after => added.filter(entry => entry.after === after).map(({ item, controls, id }) => {
    const row = node("li", { className: "phrase arriving" }, node("span", { className: "time", textContent: clock(item.start_ms) }),
      node("div", { className: "said" }, item.speaker ? node("span", { className: "speaker", textContent: item.speaker }) : null, node("ins", { textContent: item.text }), controls));
    row.dataset.phraseChange = id;
    return row;
  });
  el("phrases").replaceChildren(...ghosts(null), ...data.segments.flatMap(item => [phraseRow(item), ...ghosts(item.key)]));
  const title = proposedTitle();
  el("review-title-change").hidden = !title.length;
  el("review-title-change").replaceChildren(...title);
  el("review-document-text").replaceChildren(proposedText("document", data.document) ?? data.document);
}

function showReview(data) {
  const typing = document.activeElement?.closest?.("#phrases, #review-title");
  const active = ["queued", "running"].includes(data.status);
  review.data = data;
  el("review-title").value = document.activeElement === el("review-title") ? el("review-title").value : data.title;
  el("review-meta").textContent = [
    t("source")[data.source], data.duration_ms ? clock(data.duration_ms) : null, data.language, t("fragments")(data.segments_count), active ? null : data.media?.name,
  ].filter(Boolean).join(" · ");
  el("review-progress").hidden = !active;
  el("review-progress").querySelector("progress").value = data.progress;
  el("review-progress").querySelector("span").textContent = `${t(data.status)} · ${Math.round(data.progress * 100)} %`;
  el("review-error").hidden = !["error", "cancelled"].includes(data.status);
  el("review-error").querySelector("p").textContent = [t(data.status), (locale === "es" && data.error?.message_es) || data.error?.message].filter(Boolean).join(". ");
  el("review-retry").hidden = !data.media;
  el("review-document").hidden = !data.document;
  el("review-tools").hidden = active && !data.segments.length;
  el("review-undo").disabled = !data.can_undo || active;
  for (const id of ["replace-form", "send-form"]) el(id).hidden = active || !data.segments.length;
  mountPlayer(data);
  el("sends").replaceChildren(...data.sends.map(sent => {
    const uri = sent.receipt.result?.uri;
    const when = new Date(sent.created_at).toLocaleString(locale === "es" ? "es-ES" : "en-GB", { dateStyle: "short", timeStyle: "short" });
    const link = node("button", { type: "button", textContent: t("open") });
    link.onclick = () => openUri(uri);
    return node("li", {}, `${t("sentTo")[sent.app] ?? sent.app} · ${when} `, uri ? link : null);
  }));
  el("phrases-empty").hidden = active || data.segments.length > 0 || Boolean(data.document);
  if (typing && active) return;
  const names = node("datalist", { id: "speakers" }, ...[...new Set(data.segments.map(item => item.speaker).filter(Boolean))].map(value => node("option", { value })));
  el("speakers")?.remove();
  el("review-tools").append(names);
  drawPhrases(data);
}

async function openUri(uri) {
  const answer = await call("/api/transcripts/open", "POST", { uri }).catch(() => null);
  if (!answer?.ok) say("review-status", t("openFailed"), true);
}

export async function loadProjects() {
  const { items } = await api("/api/transcripts/projects").catch(() => ({ items: [] }));
  const chosen = el("send-project").value;
  el("send-project").replaceChildren(node("option", { value: "", textContent: t("noProject") }), ...items.map(item => node("option", { value: item.id, textContent: item.name })));
  el("send-project").value = items.some(item => item.id === chosen) ? chosen : "";
}

export function mountReview() {
  document.addEventListener("hoard-proposal-applied", ({ detail }) => { if (detail.uri === review.data?.uri) openReview(review.data.id); });
  el("review-title").onchange = () => act("", "PATCH", { title: el("review-title").value });
  el("review-copy").onclick = () => copyText(review.data.document || review.data.text, "review-status");
  el("review-undo").onclick = () => act("/undo", "POST", {});
  el("review-cancel").onclick = () => act("/cancel", "POST", {});
  el("review-retry").onclick = async () => { const id = review.data.id; await act("/retry", "POST", {}); openReview(id); };
  el("review-export").onchange = () => {
    const format = el("review-export").value;
    el("review-export").value = "";
    if (format) node("a", { href: `${base()}/export?format=${format}`, download: "" }).click();
  };
  el("review-delete").onclick = async () => {
    const { id } = review.data;
    if (!await act("", "DELETE")) return;
    location.hash = "#/transcripciones";
    const restore = node("button", { type: "button", textContent: t("restore") });
    restore.onclick = async () => { await call(`/api/transcripts/${id}/restore`, "POST", {}); location.hash = `#/t/${id}`; };
    el("upload-status").replaceChildren(t("removed") + " ", restore);
  };
  el("replace-form").onsubmit = event => {
    event.preventDefault();
    act("/replace", "POST", { find: el("replace-find").value.trim(), replacement: el("replace-by").value.trim(), revision: review.data.revision },
      result => t("replaced")(result.replaced));
  };
  el("send-form").onsubmit = async event => {
    event.preventDefault();
    el("send").disabled = true;
    say("review-status", t("sending"));
    await act("/send", "POST", { target: el("send-target").value, project_id: el("send-project").value || null }, t("sent"));
    el("send").disabled = false;
  };
  document.addEventListener("click", event => {
    for (const menu of document.querySelectorAll(".phrase .more[open]")) if (!menu.contains(event.target)) menu.open = false;
  });
}

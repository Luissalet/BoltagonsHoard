import { api, call, clock, el, locale, node, say, sendFile, showService, state, t } from "/core.js";

function itemRow(item) {
  const when = new Date(item.created_at).toLocaleString(locale === "es" ? "es-ES" : "en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const state = item.status === "done" ? null : item.status === "running" ? `${t("running")} ${Math.round(item.progress * 100)} %` : t(item.status);
  const facts = [t("source")[item.source], when, item.duration_ms ? clock(item.duration_ms) : null, state].filter(Boolean).join(" · ");
  const copyButton = node("button", { type: "button", textContent: t("copy"), disabled: !item.excerpt });
  copyButton.onclick = async () => {
    const view = await call(`/api/transcripts/${item.id}`, "GET");
    await navigator.clipboard.writeText(view.document || view.text).catch(() => {});
    copyButton.textContent = t("copied");
    setTimeout(() => { copyButton.textContent = t("copy"); }, 1500);
  };
  return node("li", {},
    node("a", { href: `#/t/${item.id}`, textContent: item.title }), copyButton,
    item.excerpt && item.excerpt !== item.title ? node("p", { className: "excerpt", textContent: item.excerpt }) : null,
    node("p", { className: "meta", textContent: facts }));
}

export async function loadRecent() {
  const { items } = await api("/api/transcripts?limit=8").catch(() => ({ items: [] }));
  el("recent-list").replaceChildren(...(items.length ? items.map(itemRow) : [node("li", {}, node("p", { className: "meta", textContent: t("noRecent") }))]));
}

let libraryTimer;
export async function loadLibrary() {
  clearTimeout(libraryTimer);
  const query = el("library-search").value.trim();
  try {
    const { items } = await api(`/api/transcripts?query=${encodeURIComponent(query)}`);
    el("library-list").replaceChildren(...items.map(itemRow));
    el("library-empty").hidden = items.length > 0;
    el("library-empty").textContent = t(query ? "noMatches" : "noTranscripts");
    if (state.view === "transcripciones" && items.some(item => ["queued", "running"].includes(item.status))) libraryTimer = setTimeout(loadLibrary, 1500);
  } catch {
    showService(null);
  }
}

async function upload(file, language) {
  return sendFile(`/api/transcripts/upload?${new URLSearchParams({ name: file.name, language })}`, file,
    share => say("upload-status", t("uploading")(file.name, Math.round(share * 100))));
}

async function uploadAll(files) {
  const made = [];
  try {
    for (const file of files) made.push(await upload(file, el("upload-language").value));
    say("upload-status", made.length ? t("uploaded")(made.length) : "");
  } catch (error) {
    say("upload-status", error.message, true);
  }
  el("upload").value = "";
  await loadLibrary();
  if (files.length === 1 && made.length === 1) location.hash = `#/t/${made[0].id}`;
}

export function mountLibrary() {
  let searchTimer;
  el("library-search").oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadLibrary, 250); };
  el("upload").onchange = () => uploadAll([...el("upload").files]);
  for (const type of ["dragenter", "dragover"]) el("drop").addEventListener(type, event => { event.preventDefault(); el("drop").classList.add("over"); });
  for (const type of ["dragleave", "drop"]) el("drop").addEventListener(type, () => el("drop").classList.remove("over"));
  el("drop").addEventListener("drop", event => { event.preventDefault(); uploadAll([...event.dataTransfer.files]); });
}

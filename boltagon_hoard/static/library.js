/** What was dictated or recorded: the lists of the left column and the way in for new recordings. */
import { api, asThing, byDay, call, clock, el, iconButton, node, say, sendFile, showService, state, t, toast } from "/core.js";

let shown = [];
export const newest = () => shown.find(item => item.status === "done") ?? shown[0];

function itemRow(item) {
  const active = ["queued", "running"].includes(item.status);
  const bar = active ? node("span", { className: "h-prog" }) : null;
  bar?.style.setProperty("--v", item.progress);
  const link = node("a", { className: "h-fila", href: `#/t/${item.id}`, title: item.excerpt || item.title },
    node("span", { className: "h-crece", textContent: item.title }), bar,
    active ? null : node("small", item.status === "done" ? { textContent: item.duration_ms ? clock(item.duration_ms) : "" } : { className: "bad", textContent: t(item.status) }));
  asThing(link, item.uri, item.title, "text");
  if (state.view === "t" && state.id === item.id) link.setAttribute("aria-current", "true");
  return node("li", {}, link);
}

export async function loadRecent() {
  const { items } = await api("/api/transcripts?limit=100").catch(() => ({ items: [] }));
  const notes = items.filter(item => item.source === "dictation");
  const row = item => {
    const line = itemRow(item);
    const copy = iconButton("copiar", t("copy"), async event => {
      event.preventDefault();
      const view = await call(`/api/transcripts/${item.id}`, "GET");
      await navigator.clipboard.writeText(view.document || view.text).then(() => toast(t("copied")), () => toast(t("copyFailed")));
    }, "h-btn h-btn-0 h-btn-i row-act");
    line.classList.add("with-act");
    line.append(copy);
    return line;
  };
  el("recent-list").replaceChildren(...(notes.length ? byDay(notes, row) : [node("li", { className: "side-status", textContent: t("noRecent") })]));
}

let timer;
export async function loadLibrary() {
  clearTimeout(timer);
  const query = el("library-search").value.trim();
  try {
    const { items, total } = await api(`/api/transcripts?limit=200&query=${encodeURIComponent(query)}`);
    shown = items;
    el("library-list").replaceChildren(...byDay(items, itemRow));
    el("library-empty").hidden = items.length > 0;
    el("library-empty").textContent = t(query ? "noMatches" : "noTranscripts");
    el("footer-count").textContent = t("countTranscripts")(total, clock(items.reduce((sum, item) => sum + (item.duration_ms ?? 0), 0)));
    if (["t", "transcripciones"].includes(state.view) && items.some(item => ["queued", "running"].includes(item.status))) timer = setTimeout(loadLibrary, 1500);
    return items;
  } catch {
    showService(null);
    return [];
  }
}

async function uploadAll(files) {
  const made = [];
  try {
    for (const file of files) {
      const query = new URLSearchParams({ name: file.name, language: el("upload-language").value });
      made.push(await sendFile(`/api/transcripts/upload?${query}`, file, share => say("upload-status", t("uploading")(file.name, Math.round(share * 100)))));
    }
    say("upload-status", made.length > 1 ? t("uploaded")(made.length) : "");
  } catch (error) {
    say("upload-status", error.message, true);
  }
  el("upload").value = "";
  await loadLibrary();
  if (made.length) location.hash = `#/t/${made[0].id}`;
}

export function mountLibrary() {
  let searching;
  el("library-search").oninput = () => { clearTimeout(searching); searching = setTimeout(loadLibrary, 250); };
  el("upload").onchange = () => uploadAll([...el("upload").files]);
  // Files from the desktop can be dropped anywhere on these two columns; things of the family go their own way.
  for (const zone of [el("library"), el("view-t")]) {
    const files = event => [...(event.dataTransfer?.types ?? [])].includes("Files");
    zone.addEventListener("dragover", event => { if (files(event)) { event.preventDefault(); zone.classList.add("over"); } });
    zone.addEventListener("dragleave", event => { if (!zone.contains(event.relatedTarget)) zone.classList.remove("over"); });
    zone.addEventListener("drop", event => {
      zone.classList.remove("over");
      if (files(event)) { event.preventDefault(); event.stopPropagation(); uploadAll([...event.dataTransfer.files]); }
    });
  }
}

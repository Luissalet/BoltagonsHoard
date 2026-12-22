import { client, dress, el, hears, icon, locale, setLocale, showService, state, t } from "/core.js";
import { mountDictation, renderDictation, toggleMic } from "/dictate.js";
import { loadLibrary, loadRecent, mountLibrary, newest } from "/library.js";
import { listenActions, mountListening, newestReading, renderListening, showListening } from "/listen.js";
import { leaveProposals } from "/proposed.js";
import { loadProjects, mountReview, openReview, renderReview, review, reviewActions } from "/review.js";

const PAGE = { dictar: "dictar", transcripciones: "transcripciones", t: "transcripciones", escuchar: "escuchar" };
const small = matchMedia("(max-width: 760px)");
let health = null;

/** On a phone one column is seen at a time: the list, what is open, or its details. */
function look(panel) {
  panel ? el("app").dataset.ve = panel : delete el("app").dataset.ve;
  // While dictating there is nowhere to go back to: the button opens the earlier notes.
  const notes = state.page === "dictar" && !panel;
  el("back").hidden = panel === "lateral" && state.page !== "dictar";
  el("back").replaceChildren(icon(notes ? "transcripcion" : "volver"));
  Object.assign(el("back"), { title: t(notes ? "recent" : "back") }).setAttribute("aria-label", t(notes ? "recent" : "back"));
}

let visits = 0;
async function route() {
  // A slow list must not bring somebody back to the page they have left.
  const visit = visits += 1;
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  const [name, id] = path.split("/");
  const last = small.matches && !name ? localStorage.getItem("boltagon.page") : null;      // a phone opens where it was left
  if (last && last !== "dictar" && PAGE[last] === last) return location.replace(`#/${last}`);
  const page = PAGE[name] ?? "dictar";
  localStorage.setItem("boltagon.page", page);
  const target = new URLSearchParams(query);
  const at = target.has("at") ? Number(target.get("at")) : null;
  const changed = state.page !== page;
  Object.assign(state, { page, view: name === "t" && !id ? "transcripciones" : name in PAGE ? name : "dictar", id: id ?? null });
  clearTimeout(review.timer);
  for (const part of document.querySelectorAll("[data-page]")) part.hidden = part.dataset.page !== page;
  for (const link of document.querySelectorAll("[data-view]")) {
    link.dataset.view === page ? link.setAttribute("aria-current", "page") : link.removeAttribute("aria-current");
  }
  if (state.view !== "t") { review.player?.pause(); leaveProposals(); }
  look(page !== "dictar" && !id ? "lateral" : null);
  listenActions.paint();
  if (page === "dictar") { loadRecent(); renderDictation(); }
  if (page === "transcripciones") {
    if (changed) loadProjects();
    if (state.view === "t") openReview(id, target.size ? { phrase: target.get("phrase"), at } : null);
    await loadLibrary();
    if (visit === visits && state.view === "transcripciones" && !small.matches) {
      const first = newest();
      first ? location.replace(`#/t/${first.id}`) : openReview(null);
    }
  }
  if (page === "escuchar") {
    if (!id && !small.matches) {
      const first = await newestReading();
      if (visit === visits) location.replace(`#/escuchar/${first?.id ?? "nueva"}`);
      return;
    }
    showListening(id === "nueva" ? null : id, at, target.get("personaje"));
  }
}

function paintFooter() {
  const speech = health?.stt?.state;
  el("footer-speech").textContent = t(["ready", "degraded"].includes(speech) || hears(health) ? "speechReady" : ["prewarming", "loading", "cold"].includes(speech) ? "speechWarming" : "speechOff");
  el("footer-voices").textContent = t(state.voices ? "voicesReady" : "voicesOff");
}

function renderLocale() {
  document.documentElement.lang = locale === "es" ? "es-ES" : "en";
  dress();
  el("language").textContent = t("switchLabel");
  el("language").lang = locale === "es" ? "en" : "es-ES";
  el("try").href = "/probar?lang=" + locale;
  for (const [id, key] of [["library-search", "search"], ["listen-search", "searchReadings"]]) Object.assign(el(id), { placeholder: t(key) }).setAttribute("aria-label", t(key));
  renderDictation();
  renderReview();
  renderListening();
  paintFooter();
}

el("language").onclick = () => {
  setLocale(locale === "es" ? "en" : "es");
  renderLocale();
  route();
};
el("theme").onclick = () => {
  const light = document.documentElement.dataset.theme !== "light";
  light ? document.documentElement.dataset.theme = "light" : delete document.documentElement.dataset.theme;
  localStorage.setItem("boltagon.theme", light ? "light" : "dark");
  dispatchEvent(new Event("resize"));
  renderReview();
};
el("back").onclick = () => {
  if (el("app").dataset.ve === "inspector") return look(null);
  if (state.page === "dictar") return look(el("app").dataset.ve ? null : "lateral");
  location.hash = `#/${state.page}`;
};
el("show-details").onclick = () => look(el("app").dataset.ve === "inspector" ? null : "inspector");
addEventListener("hashchange", route);
addEventListener("pointermove", event => {
  const button = event.target.closest?.(".h-btn");
  if (button) button.style.setProperty("--x", `${event.clientX - button.getBoundingClientRect().x}px`);
}, { passive: true });
document.addEventListener("keydown", event => {
  if (event.key.toLowerCase() !== "r" || event.ctrlKey || event.metaKey || event.altKey || event.target.closest("input, textarea, select, [contenteditable]")) return;
  const play = { t: reviewActions.play, escuchar: listenActions.play }[state.view];
  if (play) { event.preventDefault(); play(); }
});

const own = kind => things => things.length === 1 && things[0].app === "boltagon" && things[0].kind === kind;
const word = key => ({ es: t(key), en: t(key) });
window.hoardGestures = Object.assign(window.hoardGestures || {}, {
  ctrlK: true,
  open: thing => { location.hash = thing.kind === "voice" ? `#/escuchar/nueva?personaje=${thing.id}` : thing.kind === "reading" ? `#/escuchar/${thing.id}` : `#/t/${thing.id}`; },
  actions: () => [
    { id: "dictate", title: word("actDictate"), icon: "audio", keys: "Ctrl Espacio", always: false, run: () => { location.hash = "#/dictar"; setTimeout(toggleMic, 60); } },
    { id: "new-reading", title: word("newReading"), icon: "plus", run: () => { location.hash = "#/escuchar/nueva"; } },
    { id: "add", title: word("addRecording"), icon: "plus", run: () => { location.hash = "#/transcripciones"; el("upload").click(); } },
    { id: "play", title: word("actPlay"), icon: "play", keys: "R", when: () => ["t", "escuchar"].includes(state.view), run: () => (state.view === "t" ? reviewActions : listenActions).play() },
    { id: "undo", title: word("actUndo"), icon: "previous", when: things => own("transcript")(things) && review.data?.can_undo, run: reviewActions.undo },
    { id: "copy", title: word("copyText"), icon: "copy", when: things => state.view === "t" && own("transcript")(things), run: reviewActions.copy },
  ],
});
document.addEventListener("hoard-converted", () => { state.page === "escuchar" ? showListening(state.id) : loadLibrary(); });

mountDictation();
mountLibrary();
mountReview();
mountListening(paintFooter);
renderLocale();
route();
client.health({ signal: AbortSignal.timeout(6000) }).then(found => {
  health = found;
  document.title = found.name;
  showService(found);
  paintFooter();
}, () => showService(null));

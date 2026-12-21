import { client, copy, el, locale, setLocale, showService, state, t } from "/core.js";
import { mountDictation, renderDictation } from "/dictate.js";
import { loadLibrary, loadRecent, mountLibrary } from "/library.js";
import { mountListening, renderListening, showListening } from "/listen.js";
import { leaveProposals } from "/proposed.js";
import { loadProjects, mountReview, openReview, review } from "/review.js";

const PAGES = ["dictar", "transcripciones", "escuchar", "t"];

function route() {
  const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
  const [name, id] = path.split("/");
  const view = state.view = name === "t" && !id ? "transcripciones" : PAGES.includes(name) ? name : "dictar";
  const target = new URLSearchParams(query);
  const at = target.has("at") ? Number(target.get("at")) : null;
  clearTimeout(review.timer);
  for (const section of PAGES) el("view-" + section).hidden = section !== view;
  for (const link of document.querySelectorAll("[data-view]")) {
    const current = link.dataset.view === (view === "t" ? "transcripciones" : view);
    current ? link.setAttribute("aria-current", "page") : link.removeAttribute("aria-current");
  }
  if (view !== "t") { review.player?.pause(); leaveProposals(); }
  if (view === "dictar") loadRecent();
  if (view === "transcripciones") loadLibrary();
  if (view === "escuchar") showListening(id, at);
  if (view === "t") {
    openReview(id, target.size ? { phrase: target.get("phrase"), at } : null);
    loadProjects();
  }
}


function renderLocale() {
  document.documentElement.lang = locale === "es" ? "es-ES" : "en";
  for (const item of document.querySelectorAll("[data-copy]")) item.textContent = t(item.dataset.copy);
  for (const item of document.querySelectorAll("[data-aria]")) item.setAttribute("aria-label", t(item.dataset.aria));
  el("language").textContent = t("switchLabel");
  el("language").lang = locale === "es" ? "en" : "es-ES";
  el("try").href = "/probar?lang=" + locale;
  el("library-search").placeholder = t("search");
  renderDictation();
  renderListening();
}

el("language").onclick = () => {
  setLocale(locale === "es" ? "en" : "es");
  renderLocale();
  route();
};
addEventListener("hashchange", route);
mountDictation();
mountLibrary();
mountReview();
mountListening();
renderLocale();
route();
client.health({ signal: AbortSignal.timeout(6000) }).then(health => {
  el("app-name").textContent = document.title = health.name;
  showService(health);
}, () => showService(null));

/** The frame of the test page: one part at a time, and the theme. */
import { dress, el, t } from "/core.js";

const parts = [...document.querySelectorAll(".try-page")];

function show() {
  const wanted = location.hash.slice(1);
  const part = parts.find(item => item.id === wanted) ?? parts[0];
  for (const item of parts) item.hidden = item !== part;
  for (const link of document.querySelectorAll(".try-nav a")) link.setAttribute("aria-current", String(link.hash === `#${part.id}`));
}

function words() {
  dress(document.querySelector(".h-barra"));
  dress(document.querySelector(".places"));
  for (const item of document.querySelectorAll("[data-try-copy]")) item.textContent = t(item.dataset.tryCopy);
}

el("theme").onclick = () => {
  const light = document.documentElement.dataset.theme !== "light";
  light ? document.documentElement.dataset.theme = "light" : delete document.documentElement.dataset.theme;
  localStorage.setItem("boltagon.theme", light ? "light" : "dark");
};
el("show-details").onclick = () => { el("app").dataset.ve === "inspector" ? delete el("app").dataset.ve : el("app").dataset.ve = "inspector"; };
addEventListener("hashchange", show);
words();
show();

import { api, call, el, icon, locale, node, t, toast } from "/core.js";

/** What is said, taken to the app where it belongs. The Hub converts it and its notice follows the delivery. */
const both = words => words?.[locale] || words?.es || words?.en || "";
export const placeName = place => both(place.label) || both(place.does);
const list = uri => api("/api/destinations?limit=40" + (uri ? "&uri=" + encodeURIComponent(uri) : ""));

/** ``thing``: a kept transcript or reading ({uri, title}), or loose words ({text, title}). */
export async function deliver(thing, place) {
  let way = place;
  if (thing.uri) {
    // The same destination is reached another way from a kept thing than from loose words.
    const { items } = await list(thing.uri).catch(() => ({ items: [] }));
    way = items.find(item => item.target === place.target) ?? items.find(item => item.app === place.app && item.to === place.to);
  }
  if (!way || !window.hoardGestures?.convert) { toast(t("noHub")); return null; }
  const [job] = await window.hoardGestures.convert([thing], { route: way.route, to: way.to, title: thing.title });
  return job;
}

export const understand = text => call("/api/dictation/destination", "POST", { text }).catch(() => ({ found: false }));
export const rememberPlace = (phrase, place) => call("/api/dictation/destination", "PUT", { phrase, target: place.target }).catch(() => {});

export async function placeEntries(uri, thing) {
  const { items } = await list(uri);
  return items.slice(0, 14).map(place => [`${placeName(place)}, ${place.app_name}`, async () => deliver(await thing(), place)]);
}

const drawn = new Map();
/** The list of an inspector: what has come out of this thing, and what it can become. */
export async function showPlaces(id, uri, title) {
  const box = el(id);
  if (!uri) { box.hidden = true; drawn.delete(id); return; }
  if (drawn.get(id) === uri + locale) return;
  drawn.set(id, uri + locale);
  box.hidden = true;
  const found = await list(uri).catch(() => null);
  if (drawn.get(id) !== uri + locale) return;
  if (!found) { drawn.delete(id); return; }
  let whole = false;
  const paint = () => {
    const rows = whole ? found.items : found.items.slice(0, 6);
    box.replaceChildren(
      ...(found.made.length ? [node("h3", { className: "part", textContent: t("madeFrom") }), node("ul", { className: "ways" }, ...found.made.map(made =>
        node("li", {}, node("button", { type: "button", className: "h-fila", title: made.title, onclick: () => window.hoardGestures?.openThing?.(made) }, icon("transcripcion"), node("b", { textContent: made.title }), node("small", { textContent: made.stale ? t("outOfDate") : made.app_name })))))] : []),
      ...(rows.length ? [node("h3", { className: "part", textContent: t("convertTo") }), node("ul", { className: "ways" }, ...rows.map(place =>
        node("li", {}, node("button", { type: "button", className: "h-fila", title: both(place.does), onclick: () => deliver({ uri, title: title() }, place) }, node("b", { textContent: placeName(place) }), node("small", { textContent: place.app_name })))))] : []),
      ...(found.items.length > rows.length ? [node("button", { type: "button", className: "h-btn h-btn-0 h-btn-s", textContent: t("moreWays")(found.items.length - rows.length), onclick: () => { whole = true; paint(); } })] : []),
    );
    box.hidden = !box.childElementCount;
  };
  paint();
}
document.addEventListener("hoard-converted", () => drawn.clear());

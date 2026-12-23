// What is said, taken to the app where it belongs: the note being dictated, a kept transcript or a reading.
import { call, el, lang, node, say, words } from "/kit.js";

const t = words({
  es: { take: "Llevar a…", to: name => `Llevar a ${name}`, keep: "Dejarlo en la nota", going: "Llevándolo…", gone: name => `Llevado a ${name}.`, running: name => `En marcha en ${name}.`, failed: "No se ha podido llevar", confirm: "Confirmar", needs: "Falta una confirmación.", input: "Falta un dato: termínalo en el Hub.", made: "De aquí salió", old: "desactualizado", open: "Abrir", several: "¿A cuál?" },
  en: { take: "Take to…", to: name => `Take to ${name}`, keep: "Leave it in the note", going: "Taking it…", gone: name => `Taken to ${name}.`, running: name => `On its way to ${name}.`, failed: "It could not be taken there", confirm: "Confirm", needs: "It needs a confirmation.", input: "It needs more details: finish it in the Hub.", made: "Made from this", old: "out of date", open: "Open", several: "Which one?" },
});

const HUB = "/api/family/hub/api/materials/convert";
const said = value => value?.[lang()] || value?.es || value?.en || "";
const placeName = place => `${said(place.label) || said(place.does) || place.to || ""} · ${place.app_name}`;
const listing = uri => call("/api/destinations?limit=40" + (uri ? "&uri=" + encodeURIComponent(uri) : ""));

/** Carry ``thing`` ({uri} or {text}) by ``place`` and follow it, saying how it goes in the element ``status``. */
async function carry(thing, place, status, done) {
  say(status, t("going"));
  try {
    let way = place;
    if (thing.uri) {
      const { items } = await listing(thing.uri);
      way = items.find(item => item.target === place.target) ?? items.find(item => item.app === place.app && item.to === place.to) ?? place;
    }
    let job = await call(HUB, "POST", { ...thing, route: way.route, ...(way.to ? { to: way.to } : {}), lang: lang() });
    for (let turn = 0; job.id && ["running", "waiting", "queued"].includes(job.state) && turn < 120; turn += 1) {
      await new Promise(next => setTimeout(next, 700));
      job = await call(`${HUB}?id=${encodeURIComponent(job.id)}`);
    }
    if (job.state === "needs_confirm") {
      const button = node("button", { type: "button", textContent: t("confirm") });
      button.onclick = async () => { try { await call(HUB + "/resume", "POST", { id: job.id, confirm: true }); say(status, t("gone")(way.app_name)); done?.(); } catch (error) { say(status, error.message, true); } };
      return el(status).replaceChildren(t("needs") + " ", button);
    }
    if (job.state === "needs_input") return say(status, t("input"), true);
    if (job.state === "failed") return say(status, `${t("failed")}: ${job.error?.message ?? job.error ?? ""}`, true);
    say(status, ["running", "waiting", "queued"].includes(job.state) ? t("running")(way.app_name) : t("gone")(way.app_name));
    done?.();
  } catch (error) {
    say(status, `${t("failed")}: ${error.message}`, true);
  }
}

/** The select «Take to…» of one place of the page. ``thing`` says what is carried when it is chosen. */
export async function fillPlaces(select, { uri = null, thing, status, made = null }) {
  const box = el(select);
  const key = `${uri ?? "text"}:${lang()}`;
  box.dataset.key = key;
  let found = await listing(uri).catch(() => null);
  if (box.dataset.key !== key) return;
  const items = found?.items ?? [];
  box.closest("label").hidden = !items.length;
  box.replaceChildren(node("option", { value: "", textContent: t("take") }), ...items.map((place, index) => node("option", { value: String(index), textContent: placeName(place) })));
  box.onchange = async () => {
    const place = items[Number(box.value)];
    const chosen = box.value !== "";
    box.value = "";
    if (!chosen) return;
    const source = await thing();
    if (source) await carry(source, place, status, made ? () => fillPlaces(select, { uri, thing, status, made }) : null);
  };
  if (!made) return;
  const list = el(made);
  list.hidden = !found?.made?.length;
  list.replaceChildren(...(found?.made?.length ? [node("li", { className: "meta", textContent: t("made") }), ...found.made.map(item => {
    const open = node("button", { type: "button", textContent: t("open") });
    open.onclick = () => call("/api/transcripts/open", "POST", { uri: item.uri }).catch(error => say(status, error.message, true));
    return node("li", {}, `${item.app_name} · ${item.title ?? ""}${item.stale ? ` (${t("old")})` : ""} `, open);
  })] : []));
}

/** A note that ends with where it goes («añádelo a la lista de la compra»): offer to take it there. */
export async function offerOrder(text, { strip, status, keep }) {
  const box = el(strip);
  box.hidden = true;
  if (!text) return;
  const found = await call("/api/dictation/destination", "POST", { text }).catch(() => null);
  if (!found?.found) return;
  const choices = found.destination ? [found.destination] : found.choices;
  box.hidden = false;
  box.replaceChildren(
    node("span", { textContent: found.destination ? `«${found.said ?? found.phrase}»` : t("several") }),
    ...choices.map(place => {
      const button = node("button", { type: "button", className: "primary", textContent: found.destination ? t("to")(placeName(place)) : placeName(place) });
      button.onclick = async () => {
        box.hidden = true;
        if (!found.destination) await call("/api/dictation/destination", "PUT", { phrase: found.phrase, target: place.target }).catch(() => {});
        keep(found.rest);
        await carry({ text: found.rest }, place, status);
      };
      return button;
    }),
    Object.assign(node("button", { type: "button", textContent: t("keep") }), { onclick: () => { box.hidden = true; } }),
  );
}

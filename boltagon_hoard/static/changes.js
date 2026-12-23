// What an agent proposes for the open transcript: each change is kept or discarded one by one, and can be undone.
import { call, clock, el, node, say, words } from "/kit.js";

const t = words({
  es: { by: agent => `Propuesta de ${agent || "tu agente"}`, keep: "Aceptar", discard: "Descartar", keepAll: "Aceptar todo", discardAll: "Descartar todo", undo: "Deshacer lo decidido", pending: count => count === 1 ? "1 cambio por decidir" : `${count} cambios por decidir`, decided: "Todo decidido", removed: "(se quita)", stale: "El texto ha cambiado desde que se propuso." },
  en: { by: agent => `Proposed by ${agent || "your agent"}`, keep: "Accept", discard: "Discard", keepAll: "Accept all", discardAll: "Discard all", undo: "Undo what was decided", pending: count => count === 1 ? "1 change to decide" : `${count} changes to decide`, decided: "Everything decided", removed: "(removed)", stale: "The text has changed since it was proposed." },
});

const value = (change, side) => {
  const item = change[side];
  if (item === undefined || item === null) return "";
  if (/_ms$/.test(change.path)) return clock(item);
  return typeof item === "object" ? item.text ?? JSON.stringify(item) : String(item);
};

export async function showChanges(data, changed) {
  const box = el("changes");
  box.dataset.uri = data.uri;
  const found = await call(`/api/family/proposals?uri=${encodeURIComponent(data.uri)}`).catch(() => null);
  if (box.dataset.uri !== data.uri) return;
  const shown = (found?.proposals ?? []).filter(item => ["ready", "open", "decided"].includes(item.status) && item.counts.total && (item.counts.pending || item.counts.stale || item.counts.kept + item.counts.discarded)).slice(0, 1);
  if (!shown.length) { box.hidden = true; return box.replaceChildren(); }
  const full = await call(`/api/family/proposals/${shown[0].id}`).catch(() => null);
  if (!full || box.dataset.uri !== data.uri) return;
  const act = async (verb, body) => {
    try {
      await call(`/api/family/proposals/${shown[0].id}/${verb}`, "POST", body);
      changed();
    } catch (error) {
      say("review-status", error.message, true);
    }
  };
  const button = (key, run, primary = false) => Object.assign(node("button", { type: "button", textContent: t(key), className: primary ? "primary" : "" }), { onclick: run });
  const waiting = full.changes.filter(change => change.status === "pending");
  const rows = full.changes.filter(change => ["pending", "stale"].includes(change.status)).map(change => node("li", {},
    node("p", { className: "meta", textContent: [change.label, change.reason].filter(Boolean).join(" · ") }),
    node("p", {}, value(change, "before") ? node("del", { textContent: value(change, "before") }) : "", " ",
      node("ins", { textContent: change.op === "delete" ? t("removed") : value(change, "after") })),
    change.status === "stale" ? node("p", { className: "meta", textContent: t("stale") }) : null,
    node("div", { className: "toolbar" }, change.status === "pending" ? button("keep", () => act("decide", { keep: [change.id] })) : null,
      button("discard", () => act("decide", { discard: [change.id] })))));
  const { kept, discarded } = full.counts;
  box.hidden = false;
  box.replaceChildren(
    node("h2", { textContent: t("by")(full.agent) }),
    node("p", { className: "meta", textContent: [full.summary || full.request, rows.length ? t("pending")(rows.length) : t("decided")].filter(Boolean).join(" · ") }),
    node("ul", { className: "items" }, ...rows),
    node("div", { className: "toolbar" },
      waiting.length > 1 ? button("keepAll", () => act("decide", { keep: waiting.map(change => change.id) }), true) : null,
      waiting.length > 1 ? button("discardAll", () => act("decide", { discard: waiting.map(change => change.id) })) : null,
      kept + discarded ? button("undo", () => act("undo", {})) : null));
}

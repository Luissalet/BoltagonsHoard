/** What an agent proposes for the open transcript, shown in its place: in the phrase, the speaker, the time or the title. */
import proposals from "/api/family/proposals.js";
import { clock, el, node, t } from "/core.js";

let store = null;
let off = null;
let repaint = () => {};

export function followProposals(uri, onChange) {
  if (store?.uri === uri) return;
  off?.();
  repaint = onChange;
  store = proposals.store(uri);
  off = store.subscribe(() => { paintStrip(); repaint(); });
  paintStrip();
}

export function leaveProposals() {
  off?.();
  off = store = null;
  el("proposal-strip").hidden = true;
}

const waits = change => change.status === "pending" || change.status === "stale";
const onlyPending = change => change.status === "pending";

function buttons(change) {
  const act = (label, run) => {
    const button = node("button", { type: "button", className: label === "keepChange" ? "h-btn h-btn-s" : "h-btn h-btn-0 h-btn-s", textContent: t(label), disabled: store.busy });
    button.onclick = event => { event.stopPropagation(); run(); };
    return button;
  };
  const box = node("span", { className: "proposed-acts" },
    onlyPending(change) ? act("keepChange", () => store.decide({ keep: [change.id] })) : null,
    act("discardChange", () => store.decide({ discard: [change.id] })));
  if (change.reason) box.title = change.reason;
  return box;
}

/** A short value that changes: the old one struck through, the new one and its buttons. */
function swap(change, show = value => value) {
  const item = node("span", { className: "proposed-swap" },
    change.before ? node("del", { textContent: show(change.before) }) : null, change.after ? node("ins", { textContent: show(change.after) }) : null, buttons(change));
  item.dataset.change = change.id;
  item.toggleAttribute("aria-current", store.current === change.id);
  item.onclick = () => store.select(change.id, { quiet: true });
  return item;
}

const at = path => store?.changes.filter(change => waits(change) && change.path === path) ?? [];

export const proposedText = (path, text) => {
  if (!at(path).some(onlyPending)) return null;
  const item = document.createElement("hoard-proposal-text");
  for (const [name, value] of Object.entries({ uri: store.uri, path, text })) item.setAttribute(name, value);
  return item;
};

/** The changes of one phrase that are not its text. */
export function proposedForPhrase(key) {
  const base = `segments/${encodeURIComponent(key)}`;
  return {
    speaker: at(`${base}/speaker`).map(change => swap(change)),
    times: [...at(`${base}/start_ms`), ...at(`${base}/end_ms`)].map(change => swap(change, clock)),
    removal: at(base).filter(change => change.op === "delete").map(change => swap({ ...change, before: null, after: null })),
  };
}

/** Phrases the proposal adds, each with the key of the one it follows. */
export const proposedPhrases = () => (store?.changes ?? []).filter(change => change.op === "insert" && onlyPending(change) && change.path.startsWith("segments/"))
  .map(change => ({ after: change.position?.after ?? null, item: change.after, controls: buttons(change), id: change.id }));

export const proposedTitle = () => at("title").map(change => swap(change));

function paintStrip() {
  const strip = el("proposal-strip");
  const open = store?.proposals.find(item => item.changes?.length && (item.status === "ready" || item.status === "open" || item.fresh));
  strip.hidden = !open;
  if (!open) return;
  const { pending, total, kept, discarded } = open.counts;
  const ids = open.changes.filter(onlyPending).map(change => change.id);
  const act = (label, run, props = {}) => {
    const button = node("button", { type: "button", className: "h-btn h-btn-s", textContent: t(label), disabled: store.busy, ...props });
    button.onclick = run;
    return button;
  };
  const step = by => () => {
    const change = store.step(by);
    const row = change && document.querySelector(`[data-change="${CSS.escape(change.id)}"], [data-phrase-change~="${CSS.escape(change.id)}"]`);
    row?.scrollIntoView({ block: "center" });
  };
  strip.replaceChildren(
    node("p", { className: "proposal-who" }, node("strong", { textContent: t("proposedBy")(open.agent || t("anAgent")) }), " ", node("span", { textContent: open.summary || open.request || "" })),
    node("span", { className: "proposal-count", textContent: pending ? t("changesLeft")(pending, total) : t("changesDone")(total) }),
    ...(pending ? [
      act("previousChange", step(-1), { className: "h-btn h-btn-0 h-btn-s", textContent: "↑", title: t("previousChange"), ariaLabel: t("previousChange") }), act("nextChange", step(1), { className: "h-btn h-btn-0 h-btn-s", textContent: "↓", title: t("nextChange"), ariaLabel: t("nextChange") }),
      act("keepAll", () => store.decide({ keep: ids })), act("discardAll", () => store.decide({ discard: ids })),
    ] : []),
    ...(kept + discarded ? [act("undo", () => store.act([[`/${open.id}/undo`, {}, open.id]]))] : []),
    ...(store.error ? [node("p", { className: "proposal-error", textContent: store.error === "offline" ? t("serviceDown") : store.error })] : []));
}

/** The changes of a row, so the arrows of the strip can find it. */
export const phraseChanges = key => (store?.changes ?? []).filter(change => waits(change) && change.path.startsWith(`segments/${encodeURIComponent(key)}`)).map(change => change.id).join(" ");

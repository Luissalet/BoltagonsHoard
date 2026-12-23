// Small pieces shared by the screens that live in their own file.
export const lang = () => (document.documentElement.lang.startsWith("es") ? "es" : "en");
export const el = id => document.getElementById(id);
export const words = copy => key => copy[lang()][key] ?? key;

export function node(tag, props = {}, ...children) {
  const item = Object.assign(document.createElement(tag), props);
  item.append(...children.filter(child => child !== null && child !== undefined && child !== false));
  return item;
}

export function say(id, text, error = false) {
  el(id).textContent = text;
  el(id).dataset.error = String(error);
}

export async function call(path, method = "GET", body) {
  const response = await fetch(path, {
    method, headers: body === undefined ? {} : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
  }).catch(() => { throw new Error(lang() === "es" ? "El servicio no responde." : "The service is not responding."); });
  const result = await response.json().catch(() => ({}));
  const detail = result.detail ?? result;
  if (response.ok && result.ok !== false) return result;
  if (response.ok && path.startsWith("/api/family/hub/")) throw new Error(lang() === "es" ? "El Hub no responde." : "The Hub does not answer.");
  if (response.ok) return result;
  const error = new Error((lang() === "es" && (detail.details?.message_es || detail.error_es)) || detail.message || detail.error || (lang() === "es" ? "No se ha podido completar." : "It could not be completed."));
  error.code = detail.code;
  throw error;
}

/** What is being written survives a reload of the page. */
export const draft = {
  keep(key, value) { try { value ? sessionStorage.setItem(`boltagon.draft.${key}`, value) : sessionStorage.removeItem(`boltagon.draft.${key}`); } catch { /* a private window */ } },
  read(key) { try { return sessionStorage.getItem(`boltagon.draft.${key}`) ?? ""; } catch { return ""; } },
};

export function clock(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const [h, m, s] = [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60];
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(s).padStart(2, "0")}`;
}

export function minutes(ms) {
  const total = Math.max(1, Math.round(ms / 60000));
  return total < 60 ? `${total} min` : `${Math.floor(total / 60)} h${total % 60 ? ` ${total % 60} min` : ""}`;
}

/** A button that asks before doing what cannot be taken back: the second press does it. */
export function twice(label, sure, run) {
  const button = node("button", { type: "button", textContent: label });
  button.onclick = () => {
    if (button.dataset.sure) return run();
    button.dataset.sure = "1";
    button.textContent = sure;
    setTimeout(() => { delete button.dataset.sure; button.textContent = label; }, 5000);
  };
  return button;
}

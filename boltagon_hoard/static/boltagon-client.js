/** Browser and Node client for the versioned dictation API. */
export const VERSION = "cyrano.dictation/v0";
const MAX_AUDIO_BYTES = 12 * 1024 * 1024;

export class DictationError extends Error {
  constructor(code, message, status = null, options) {
    super(message, options);
    this.name = "DictationError";
    this.code = code;
    this.status = status;
  }
}

function sessionPath(id) {
  return "/api/dictation/sessions/" + encodeURIComponent(id);
}

async function encodeAudio(blob, mimeType = blob?.type) {
  if (!mimeType || !blob || blob.size < 1 || blob.size > MAX_AUDIO_BYTES) {
    throw new DictationError("invalid_audio", "Choose supported audio between 1 byte and 12 MiB.");
  }
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return { mime_type: mimeType, data_base64: btoa(binary) };
}

export class DictationClient {
  constructor({ baseUrl = "", fetchImpl = globalThis.fetch?.bind(globalThis) } = {}) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.fetch = fetchImpl;
  }

  async request(path, method, body, signal) {
    let response;
    try {
      response = await this.fetch(this.baseUrl + path, {
        method,
        headers: body === undefined ? undefined : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
        redirect: "error",
        signal,
      });
    } catch (cause) {
      if (signal?.aborted) throw cause;
      throw new DictationError("service_unavailable", "The dictation service is unavailable.", null, { cause });
    }
    let result;
    try {
      result = await response.json();
    } catch (cause) {
      throw new DictationError("invalid_response", "The dictation service returned invalid JSON.", response.status, { cause });
    }
    if (result === null || typeof result !== "object" || Array.isArray(result)) {
      throw new DictationError("invalid_response", "The dictation service returned an invalid object.", response.status);
    }
    if (!response.ok) {
      const detail = result.detail && typeof result.detail === "object" ? result.detail : result;
      throw new DictationError(
        detail.code || "request_failed",
        detail.message || detail.error || `Dictation HTTP ${response.status}.`,
        response.status,
      );
    }
    return result;
  }

  async health({ signal } = {}) {
    const result = await this.request("/api/health", "GET", undefined, signal);
    const appId = result.id === undefined ? "cyrano" : result.id;
    if (!["boltagon", "cyrano"].includes(appId)
        || result.service !== "cyrano-hoard" || result.dictation_version !== VERSION) {
      throw new DictationError("incompatible_service", "The configured service does not support dictation v0.");
    }
    if (appId === "cyrano") {
      console.warn("The dictation endpoint still identifies as cyrano; use boltagon.");
    }
    return result;
  }

  understandText(text, { signal, ...options } = {}) {
    return this.request("/api/dictation/understand", "POST", { ...options, version: VERSION, text }, signal);
  }

  async understandAudio(blob, { signal, mimeType, ...options } = {}) {
    const audio = await encodeAudio(blob, mimeType);
    return this.request("/api/dictation/understand", "POST", { ...options, version: VERSION, audio }, signal);
  }

  async transcribeAudio(blob, { signal, mimeType, ...options } = {}) {
    const audio = await encodeAudio(blob, mimeType);
    return this.request("/api/speech/transcribe", "POST", { ...options, audio }, signal);
  }

  openSession({ signal, ...options } = {}) {
    return this.request("/api/dictation/sessions", "POST", { ...options, version: VERSION }, signal);
  }

  readSession(id, { signal } = {}) {
    return this.request(sessionPath(id), "GET", undefined, signal);
  }

  sessionText(id, text, { signal, ...options } = {}) {
    return this.request(sessionPath(id) + "/turn", "POST", { ...options, version: VERSION, text }, signal);
  }

  async sessionAudio(id, blob, { signal, mimeType, ...options } = {}) {
    const audio = await encodeAudio(blob, mimeType);
    return this.request(sessionPath(id) + "/turn", "POST", { ...options, version: VERSION, audio }, signal);
  }

  fixFields(id, { signal, ...options } = {}) {
    return this.request(sessionPath(id) + "/fields", "PATCH", options, signal);
  }

  cancelSession(id, { signal } = {}) {
    return this.request(sessionPath(id), "DELETE", undefined, signal);
  }

  undoSession(id, undoToken, { signal } = {}) {
    return this.request(sessionPath(id) + "/undo", "POST", { undo_token: undoToken }, signal);
  }
}

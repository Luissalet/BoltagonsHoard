/** Play PCM from a versioned voice stream using the caller's active AudioContext. */
const VERSION = "cyrano.voice/v0";
const LEAD_S = 0.025;
const DEFAULT_STARTUP_BUFFER_MS = 550;

export class VoicePlaybackError extends Error {
  constructor(code, message, messageEs) {
    super(message);
    this.name = "VoicePlaybackError";
    this.code = code;
    this.messageEs = messageEs;
  }
}

function invalidStream() {
  return new VoicePlaybackError(
    "invalid_voice_stream", "The voice stream is incomplete or invalid.", "El flujo de voz está incompleto o no es válido.",
  );
}

async function* readEvents(body) {
  const reader = body.pipeThrough(new TextDecoderStream()).getReader();
  let partial = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (partial + value).split("\n");
      partial = lines.pop();
      for (const line of lines) {
        if (line) yield JSON.parse(line);
      }
    }
    if (partial) throw invalidStream();
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function playVoiceStream(url, { context, signal, headers, onUnderrun, startupBufferMs } = {}) {
  if (startupBufferMs !== undefined && (typeof startupBufferMs !== "number" || !(startupBufferMs >= 0))) {
    throw new RangeError("startupBufferMs must be non-negative");
  }
  if (context?.state !== "running") {
    throw new VoicePlaybackError(
      "audio_context_inactive", "Start the AudioContext before playing speech.", "Activa AudioContext antes de reproducir la voz.",
    );
  }
  const response = await fetch(url, { signal, headers, redirect: "error" });
  if (!response.ok) {
    const result = await response.json();
    const error = result.detail || result;
    throw new VoicePlaybackError(error.code, error.message || error.error, error.details?.message_es);
  }
  if (!response.body) throw invalidStream();

  let format;
  let received = 0;
  let playbackThreshold;
  let nextAt;
  let end;
  let resolvePlayback;
  const pending = [];
  const playing = new Set();

  function schedule(buffer) {
    const now = context.currentTime;
    if (nextAt === undefined) {
      nextAt = now + LEAD_S;
    } else if (nextAt < now) {
      onUnderrun?.({ gap_ms: (now - nextAt) * 1000 });
      nextAt = now + LEAD_S;
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    source.onended = () => {
      playing.delete(source);
      source.disconnect();
      if (!playing.size) resolvePlayback?.();
    };
    source.start(nextAt);
    playing.add(source);
    nextAt += buffer.duration;
  }

  function stop() {
    for (const source of playing) source.stop();
    resolvePlayback?.();
  }

  signal?.addEventListener("abort", stop, { once: true });
  try {
    signal?.throwIfAborted();
    for await (const event of readEvents(response.body)) {
      if (event.type === "end") {
        end = event;
        break;
      }
      if (event.type === "start" && !format && event.version === VERSION &&
          event.encoding === "pcm_s16le" && event.channels === 1 &&
          Number.isInteger(event.sample_rate) && event.sample_rate > 0 &&
          Number.isInteger(event.buffer_frames) && event.buffer_frames > 0) {
        format = event;
        const advisedMs = event.buffer_target_ms > 0 ? event.buffer_target_ms
          : event.buffer_rtf > 1 ? Infinity : DEFAULT_STARTUP_BUFFER_MS;
        playbackThreshold = startupBufferMs === undefined && event.buffer_target_ms === undefined
          ? event.buffer_frames : Math.ceil((startupBufferMs ?? advisedMs) * event.sample_rate / 1000);
        continue;
      }
      if (event.type !== "audio" || !format || event.offset_frames !== received ||
          !Number.isInteger(event.frames) || event.frames < 1) throw invalidStream();
      const raw = atob(event.data_base64);
      if (raw.length !== event.frames * 2) throw invalidStream();
      const buffer = context.createBuffer(1, event.frames, format.sample_rate);
      const pcm = buffer.getChannelData(0);
      for (let i = 0; i < pcm.length; i++) {
        const sample = raw.charCodeAt(i * 2) | (raw.charCodeAt(i * 2 + 1) << 8);
        pcm[i] = (sample >= 32768 ? sample - 65536 : sample) / 32768;
      }
      received += event.frames;
      if (nextAt === undefined) {
        pending.push(buffer);
        if (received >= playbackThreshold) {
          for (const part of pending) schedule(part);
          pending.length = 0;
        }
      } else {
        schedule(buffer);
      }
    }
    if (end?.version !== VERSION) throw invalidStream();
    if (end.state !== "succeeded") {
      throw new VoicePlaybackError(end.error?.code, end.error?.message, end.error?.message_es);
    }
    if (!format || !received || received !== Math.round(end.duration_s * format.sample_rate)) {
      throw invalidStream();
    }
    for (const part of pending) schedule(part);
    if (playing.size) await new Promise(resolve => { resolvePlayback = resolve; });
    signal?.throwIfAborted();
    return end;
  } catch (error) {
    stop();
    throw error;
  } finally {
    signal?.removeEventListener("abort", stop);
  }
}

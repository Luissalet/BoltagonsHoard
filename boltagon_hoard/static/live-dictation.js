/** Continuous dictation over /api/speech/stream: finds the pauses, sends each phrase and keeps the whole recording. */
const STREAM = "cyrano.speech.stream/v0";
const RATE = 16000;
const BLOCK_MS = 50;
const PRE_ROLL = 8;
const SOFT_LIMIT_MS = 22000;
const HARD_LIMIT_MS = 28000;
const SESSION_PHRASES = 90;

export class LiveDictation extends EventTarget {
  constructor({ language, vocabulary = [], pauseMs = 900, baseUrl = location.origin } = {}) {
    super();
    Object.assign(this, { language, vocabulary, pauseMs });
    this.url = baseUrl.replace(/^http/, "ws") + "/api/speech/stream";
    this.blocks = [];
    this.recording = false;
    this.phrase = null;
    this.queue = [];
    this.waiting = [];
    this.sent = 0;
    this.noise = 0.004;
  }

  emit(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail })); }

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    this.context = new AudioContext();
    await this.context.audioWorklet.addModule("/mic-capture.js");
    const source = this.context.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.context, "mic-capture", { numberOfOutputs: 1 });
    this.node.port.onmessage = ({ data }) => this.block(new Int16Array(data.pcm), data.level);
    source.connect(this.node).connect(this.context.destination);
    this.stream.getAudioTracks()[0].addEventListener("ended", () => this.emit("lost"));
    this.recording = true;
    this.connect();
  }

  /** Positions are measured on the recording that is kept, pauses included. */
  block(pcm, level) {
    if (!this.recording) return;
    this.blocks.push(pcm);
    const at = this.blocks.length * BLOCK_MS;
    const speaking = level > Math.max(0.0085, this.noise * 3.2);
    if (!speaking) this.noise = this.noise * 0.96 + Math.min(level, 0.03) * 0.04;
    this.emit("level", { level, speaking, at });
    const phrase = this.phrase;
    if (!phrase) {
      this.voiced = speaking ? (this.voiced || 0) + 1 : 0;
      if (this.voiced < 2) return;
      const first = Math.max(0, this.blocks.length - PRE_ROLL);
      this.phrase = { start: first * BLOCK_MS, heard: at, blocks: this.blocks.slice(first), taken: 0 };
      this.queue.push(this.phrase);
      this.pump();
      return;
    }
    phrase.blocks.push(pcm);
    if (speaking) phrase.heard = at;
    const length = at - phrase.start;
    const quiet = at - phrase.heard;
    // A long phrase is closed at its next short pause so nothing said is cut.
    if (quiet >= this.pauseMs || (length > SOFT_LIMIT_MS && quiet >= 250) || length >= HARD_LIMIT_MS) this.close(at);
    this.pump();
  }

  close(at) {
    if (!this.phrase) return;
    this.phrase.end = Math.min(at, this.phrase.heard + 200);
    this.phrase.closed = true;
    this.phrase = null;
    this.voiced = 0;
  }

  connect() {
    if (this.socket) return;
    const socket = this.socket = new WebSocket(this.url);
    socket.binaryType = "arraybuffer";
    this.ready = false;
    this.sent = 0;
    socket.onopen = () => socket.send(JSON.stringify({
      type: "start", version: STREAM, encoding: "pcm_s16le", language: this.language, vocabulary: this.vocabulary.slice(0, 128),
    }));
    socket.onmessage = ({ data }) => this.message(JSON.parse(data));
    socket.onclose = () => this.dropped(socket);
  }

  dropped(socket) {
    if (this.socket !== socket) return;
    this.socket = null;
    this.ready = false;
    const phrase = this.queue[0];
    if (!phrase) return this.settle();
    // The server lost this phrase: send it again from the beginning, at most twice.
    phrase.taken = 0;
    phrase.asked = false;
    phrase.tries = (phrase.tries || 0) + 1;
    if (phrase.tries > 2) {
      this.queue.shift();
      this.emit("missed", { start_ms: phrase.start, end_ms: phrase.end ?? phrase.heard, reason: this.reason });
    }
    if (this.queue.length) setTimeout(() => this.connect(), 400);
    else this.settle();
  }

  message(message) {
    if (message.type === "ready") {
      this.ready = true;
      return this.pump();
    }
    if (message.type === "error") {
      this.reason = message.code;
      return;
    }
    const phrase = this.queue[0];
    if (!phrase || message.scope !== "utterance") return;
    if (message.type === "partial") return this.emit("partial", { text: message.text });
    if (message.type !== "final") return;
    this.queue.shift();
    this.emit("phrase", { text: message.text, language: message.language, start_ms: phrase.start, end_ms: phrase.end });
    this.emit("partial", { text: "" });
    if (++this.sent >= SESSION_PHRASES) {
      const socket = this.socket;
      this.socket = null;
      this.ready = false;
      socket.close();
    }
    this.pump();
    this.settle();
  }

  pump() {
    const phrase = this.queue[0];
    if (!phrase) return;
    if (!this.socket) return this.connect();
    if (!this.ready || phrase.asked) return;
    while (phrase.taken < phrase.blocks.length) {
      // Group what is pending to send fewer, larger messages.
      const some = phrase.blocks.slice(phrase.taken, phrase.taken + 40);
      phrase.taken += some.length;
      this.socket.send(join(some));
    }
    if (phrase.closed) {
      phrase.asked = true;
      this.socket.send(JSON.stringify({ type: "end_utterance" }));
    }
  }

  settle() {
    if (!this.queue.length) for (const done of this.waiting.splice(0)) done();
  }

  /** Stop listening and resolve when every phrase has its text. */
  async stop() {
    if (!this.recording) return;
    this.recording = false;
    this.close(this.blocks.length * BLOCK_MS);
    this.pump();
    this.node.port.postMessage("stop");
    for (const track of this.stream.getTracks()) track.stop();
    this.context.close();
    if (this.queue.length) {
      await Promise.race([
        new Promise(resolve => this.waiting.push(resolve)),
        new Promise(resolve => setTimeout(resolve, 30000)),
      ]);
    }
    const socket = this.socket;
    this.socket = null;
    socket?.close();
    this.emit("partial", { text: "" });
  }
}

function join(blocks) {
  const result = new Int16Array(blocks.reduce((size, block) => size + block.length, 0));
  let offset = 0;
  for (const block of blocks) {
    result.set(block, offset);
    offset += block.length;
  }
  return result;
}

export function wavBlob(blocks) {
  const pcm = join(blocks);
  const header = new DataView(new ArrayBuffer(44));
  const text = (at, value) => [...value].forEach((char, i) => header.setUint8(at + i, char.charCodeAt(0)));
  text(0, "RIFF"); header.setUint32(4, 36 + pcm.byteLength, true); text(8, "WAVEfmt ");
  header.setUint32(16, 16, true); header.setUint16(20, 1, true); header.setUint16(22, 1, true);
  header.setUint32(24, RATE, true); header.setUint32(28, RATE * 2, true);
  header.setUint16(32, 2, true); header.setUint16(34, 16, true);
  text(36, "data"); header.setUint32(40, pcm.byteLength, true);
  return new Blob([header, pcm], { type: "audio/wav" });
}

export const BLOCK_MILLISECONDS = BLOCK_MS;

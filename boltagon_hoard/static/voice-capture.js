class VoiceTake extends AudioWorkletProcessor {
  constructor() {
    super();
    this.limit = 25 * sampleRate;
    this.chunk = new Float32Array(Math.round(sampleRate / 10));
    this.used = 0;
    this.total = 0;
    this.done = false;
    this.port.onmessage = () => this.finish();
  }

  flush() {
    if (!this.used) return;
    const block = this.chunk.slice(0, this.used);
    this.port.postMessage(block, [block.buffer]);
    this.used = 0;
  }

  finish() {
    if (this.done) return;
    this.done = true;
    this.flush();
    this.port.postMessage(null);
  }

  process(inputs) {
    if (this.done) return false;
    const source = inputs[0]?.[0];
    if (!source) return true;
    for (const sample of source) {
      this.chunk[this.used++] = sample;
      if (this.used === this.chunk.length) this.flush();
      if (++this.total === this.limit) {
        this.finish();
        return false;
      }
    }
    // Leave the output silent. The input is only sent to the recording port.
    return true;
  }
}

registerProcessor("voice-take", VoiceTake);

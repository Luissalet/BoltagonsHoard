// Sends the microphone as mono 16 kHz PCM16 blocks of 50 ms with their level.
const RATE = 16000;
const BLOCK = RATE / 20;

class MicCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.block = new Int16Array(BLOCK);
    this.used = 0;
    this.power = 0;
    this.step = sampleRate / RATE;
    this.phase = 0;
    this.sum = 0;
    this.count = 0;
    this.stopped = false;
    this.port.onmessage = () => { this.stopped = true; };
  }

  push(value) {
    const sample = Math.max(-1, Math.min(1, value));
    this.power += sample * sample;
    this.block[this.used++] = sample < 0 ? sample * 32768 : sample * 32767;
    if (this.used < BLOCK) return;
    const level = Math.sqrt(this.power / BLOCK);
    this.port.postMessage({ pcm: this.block.buffer, level }, [this.block.buffer]);
    this.block = new Int16Array(BLOCK);
    this.used = 0;
    this.power = 0;
  }

  process(inputs) {
    if (this.stopped) return false;
    const channels = inputs[0];
    if (!channels?.length) return true;
    for (let i = 0; i < channels[0].length; i++) {
      let value = 0;
      for (const channel of channels) value += channel[i];
      // Average every source sample that falls in one output sample.
      this.sum += value / channels.length;
      this.count++;
      this.phase++;
      if (this.phase >= this.step) {
        this.push(this.sum / this.count);
        this.phase -= this.step;
        this.sum = 0;
        this.count = 0;
      }
    }
    return true;
  }
}

registerProcessor("mic-capture", MicCapture);

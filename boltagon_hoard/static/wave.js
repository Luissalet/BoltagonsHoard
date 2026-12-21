/** The sound of a recording with one track for each voice. What has been heard is lit. */
import { clock, t } from "/core.js";

const TRACKS = 6;
const STEPS = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];

export class Wave {
  constructor(canvas, seek) {
    Object.assign(this, { canvas, seek, sound: null, segments: [], voices: [], seconds: 0, at: 0 });
    new ResizeObserver(() => this.draw()).observe(canvas);
    canvas.onpointerdown = event => {
      canvas.setPointerCapture(event.pointerId);
      this.go(event);
      canvas.onpointermove = move => this.go(move);
    };
    canvas.onpointerup = canvas.onpointercancel = () => { canvas.onpointermove = null; };
    canvas.addEventListener("keydown", event => {
      const step = { ArrowLeft: -5, ArrowRight: 5, PageUp: -30, PageDown: 30, Home: -Infinity, End: Infinity }[event.key];
      if (step === undefined) return;
      event.preventDefault();
      this.seek(Math.min(this.seconds, Math.max(0, this.at + step)));
    });
  }

  go(event) {
    const box = this.canvas.getBoundingClientRect();
    const share = (event.clientX - box.x - this.left) / (box.width - this.left);
    this.seek(Math.min(1, Math.max(0, share)) * this.seconds);
  }

  show(sound, segments, seconds) {
    const heard = new Map();
    for (const item of segments) heard.set(item.speaker || "", (heard.get(item.speaker || "") ?? 0) + item.end_ms - item.start_ms);
    this.voices = [...heard.keys()].slice(0, TRACKS);
    Object.assign(this, { sound, segments, seconds: sound?.seconds || seconds || (segments.at(-1)?.end_ms ?? 0) / 1000 });
    this.canvas.setAttribute("aria-valuemin", "0");
    this.canvas.setAttribute("aria-valuemax", String(Math.round(this.seconds)));
    this.draw();
  }

  get left() { return this.voices.length > 1 || this.voices[0] ? (this.canvas.clientWidth < 600 ? 62 : 86) : 0; }

  move(seconds) {
    this.at = seconds;
    this.canvas.setAttribute("aria-valuenow", String(Math.round(seconds)));
    this.canvas.setAttribute("aria-valuetext", clock(seconds * 1000));
    cancelAnimationFrame(this.frame);
    this.frame = requestAnimationFrame(() => this.draw());
  }

  draw() {
    const { canvas, seconds, left } = this;
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width || !height || !seconds) return;
    const scale = Math.min(2, devicePixelRatio || 1);
    if (canvas.width !== width * scale || canvas.height !== height * scale) Object.assign(canvas, { width: width * scale, height: height * scale });
    const g = canvas.getContext("2d");
    g.setTransform(scale, 0, 0, scale, 0, 0);
    const style = getComputedStyle(canvas), color = name => style.getPropertyValue(name).trim();
    const [pit, soft, dim, ink, lit] = ["--hoard-pozo", "--hoard-linea-suave", "--hoard-tinta-3", "--hoard-tinta-2", "--hoard-acento"].map(color);
    g.fillStyle = pit;
    g.fillRect(0, 0, width, height);
    g.font = `12px ${style.fontFamily}`;
    g.textBaseline = "middle";
    const room = width - left, x = value => left + value / seconds * room, ruler = 24, tracks = Math.max(1, this.voices.length), tall = (height - ruler) / tracks;
    const step = STEPS.find(value => value / seconds * room > 64) ?? 3600;
    for (let time = 0; time < seconds; time += step) {
      const at = Math.round(x(time));
      g.fillStyle = soft;
      g.fillRect(at, ruler, 1, height);
      g.fillStyle = dim;
      g.fillRect(at, ruler - 5, 1, 5);
      if (at < width - 34) g.fillText(clock(time * 1000), at + 5, ruler / 2);
    }
    for (let index = 0; index < tracks; index += 1) {
      g.fillStyle = soft;
      g.fillRect(0, Math.round(ruler + tall * index), width, 1);
      if (!left) continue;
      g.fillStyle = ink;
      g.save();
      g.beginPath();
      g.rect(0, 0, left - 6, height);
      g.clip();
      g.fillText(this.voices[index] || t("unnamed"), 12, ruler + tall * (index + 0.5));
      g.restore();
    }
    const bar = 3, peaks = this.sound?.peaks, per = (this.sound?.step_ms ?? 40) / 1000;
    let phrase = 0;
    for (let at = left; at < width; at += bar) {
      const from = (at - left) / room * seconds, to = (at + bar - left) / room * seconds;
      while (phrase < this.segments.length - 1 && this.segments[phrase].end_ms / 1000 <= from) phrase += 1;
      const item = this.segments[phrase];
      const said = item && item.start_ms / 1000 < to && item.end_ms / 1000 > from;
      let peak = said ? 45 : 0;
      if (peaks) {
        peak = 0;
        for (let i = Math.floor(from / per), end = Math.max(i + 1, Math.ceil(to / per)); i < end; i += 1) peak = Math.max(peak, peaks[i] ?? 0);
      }
      const track = said ? Math.max(0, this.voices.indexOf(item.speaker || "")) : -1;
      if (track < 0 && tracks > 1) continue;
      const size = Math.max(1, peak / 100 * tall * 0.42), middle = ruler + tall * (Math.max(0, track) + 0.5);
      g.fillStyle = from <= this.at && this.at > 0 ? lit : said ? ink : dim;
      g.fillRect(at, middle - size, bar - 1, size * 2);
    }
    if (this.at > 0) {
      g.fillStyle = lit;
      g.fillRect(Math.round(x(this.at)), 0, 1.5, height);
    }
  }
}

/** The level of the microphone while somebody dictates. */
export class Meter {
  constructor(canvas) {
    this.canvas = canvas;
    this.levels = [];
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  push(level, speaking) {
    this.levels.push([Math.min(1, Math.sqrt(level * 7)), speaking]);
    if (this.levels.length > 900) this.levels.splice(0, 300);
    this.draw();
  }

  clear() { this.levels = []; this.draw(); }

  draw() {
    const { canvas } = this, width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width) return;
    const scale = Math.min(2, devicePixelRatio || 1);
    Object.assign(canvas, { width: width * scale, height: height * scale });
    const g = canvas.getContext("2d");
    g.scale(scale, scale);
    const style = getComputedStyle(canvas), [lit, dim] = ["--hoard-acento", "--hoard-tinta-off"].map(name => style.getPropertyValue(name).trim());
    const bars = Math.floor(width / 4), last = this.levels.slice(-bars);
    for (let index = 0; index < bars; index += 1) {
      const [level, speaking] = last[index - (bars - last.length)] ?? [0, false];
      const size = Math.max(1, level * (height - 12) / 2);
      g.fillStyle = speaking ? lit : dim;
      g.fillRect(index * 4 + 1, height / 2 - size, 3, size * 2);
    }
  }
}

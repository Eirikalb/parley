// Small sounds instead of spoken filler. Synthesised, so there are no assets to load.
// People asked for a "done / needs you" signal and hated "I'm still listening".

let ctx: AudioContext | null = null;
let enabled = localStorage.getItem("parley.earcons") !== "off";
// Browsers only allow audio after a gesture; stay silent until the first click or key.
let unlocked = false;
const unlock = () => (unlocked = true);
window.addEventListener("pointerdown", unlock, { once: true });
window.addEventListener("keydown", unlock, { once: true });

function audio(): AudioContext | null {
  if (!enabled || !unlocked) return null;
  ctx = ctx ?? new AudioContext();
  if (ctx.state === "suspended") void ctx.resume();
  return ctx;
}

function tone(freq: number, start: number, dur: number, gain = 0.06, type: OscillatorType = "sine") {
  const a = audio();
  if (!a) return;
  const t0 = a.currentTime + start;
  const osc = a.createOscillator();
  const g = a.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, t0);
  g.gain.setValueAtTime(0, t0);
  g.gain.linearRampToValueAtTime(gain, t0 + 0.008);
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  osc.connect(g).connect(a.destination);
  osc.start(t0);
  osc.stop(t0 + dur + 0.02);
}

export const earcons = {
  /** Call from inside a tap: iOS only starts an AudioContext there. */
  unlock: () => {
    unlocked = true;
    const a = audio();
    if (a?.state === "suspended") void a.resume();
  },
  /** A soft click: a coding agent picked up work. */
  click: () => tone(2200, 0, 0.025, 0.035, "triangle"),
  /** Rising two notes: something finished. */
  done: () => {
    tone(660, 0, 0.18);
    tone(990, 0.1, 0.26);
  },
  /** Two even pings: something needs you. */
  needsYou: () => {
    tone(880, 0, 0.14, 0.07);
    tone(880, 0.2, 0.14, 0.07);
  },
  /** Falling: blocked or failed. */
  error: () => {
    tone(520, 0, 0.18, 0.06, "triangle");
    tone(390, 0.12, 0.3, 0.06, "triangle");
  },
  /** You joined the call. */
  join: () => {
    tone(523, 0, 0.12, 0.05);
    tone(784, 0.08, 0.2, 0.05);
  },
  get enabled() {
    return enabled;
  },
  set enabled(v: boolean) {
    enabled = v;
    localStorage.setItem("parley.earcons", v ? "on" : "off");
  },
};

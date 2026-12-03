/**
 * Keep the call running with the screen off (a walk, a run, the phone in a pocket).
 *
 * Android Chrome freezes a page soon after the screen goes off or it goes to the
 * background, even with the microphone live, and the call drops. A page that is
 * playing media is kept running: Chrome shows its media notification, which keeps
 * the browser in the foreground as far as Android is concerned. A WebRTC stream
 * doesn't count, so we play a silent, looping recording alongside the call.
 *
 * It must start inside a tap (autoplay rules): `start()` is called from Start call.
 */

let el: HTMLAudioElement | null = null;
let url: string | null = null;

/** Ten seconds of silence as a WAV file. Chrome ignores media shorter than five seconds. */
function silence(): string {
  if (url) return url;
  const rate = 8000;
  const samples = rate * 10;
  const buf = new ArrayBuffer(44 + samples * 2);
  const v = new DataView(buf);
  const str = (o: number, s: string) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF");
  v.setUint32(4, 36 + samples * 2, true);
  str(8, "WAVE");
  str(12, "fmt ");
  v.setUint32(16, 16, true); // PCM header size
  v.setUint16(20, 1, true); // PCM
  v.setUint16(22, 1, true); // mono
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true); // bytes per second
  v.setUint16(32, 2, true); // block align
  v.setUint16(34, 16, true); // bits per sample
  str(36, "data");
  v.setUint32(40, samples * 2, true);
  url = URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
  return url;
}

export const keepAlive = {
  start() {
    if (!el) {
      el = new Audio(silence());
      el.loop = true;
      el.setAttribute("playsinline", "");
    }
    void el.play().catch(() => {});
  },
  /** After coming back to the page: if Android paused it, play again (we're in the foreground now). */
  resume() {
    if (el && el.paused) void el.play().catch(() => {});
  },
  stop() {
    el?.pause();
  },
  get running() {
    return !!el && !el.paused;
  },
};

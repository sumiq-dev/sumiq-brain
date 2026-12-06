// Text "decode" from the Mark-1 design kit: a word scrambles through a small glyph set and settles
// left to right. Twelve frames at 30 fps, like the kit.

export const GLYPHS = "▪▫/\\_<>01#";
const DURATION = Math.round((12 * 1000) / 30);

export function scramble(el: HTMLElement, text: string, duration = DURATION) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
    el.textContent = text;
    return () => {};
  }
  const length = text.length;
  const settleAt = Array.from({ length }, (_, i) => (i / length) * 0.6 + 0.4 * Math.random());
  const start = performance.now();
  let frame = 0;
  const tick = (now: number) => {
    const t = Math.min(1, (now - start) / duration);
    let out = "";
    for (let i = 0; i < length; i++) {
      out += t >= settleAt[i] || text[i] === " " ? text[i] : GLYPHS[Math.floor(Math.random() * GLYPHS.length)];
    }
    el.textContent = out;
    if (t < 1) frame = requestAnimationFrame(tick);
  };
  frame = requestAnimationFrame(tick);
  return () => cancelAnimationFrame(frame);
}

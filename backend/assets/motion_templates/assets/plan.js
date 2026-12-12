// Starter plan: two posters. Times are seconds of the finished video; the voice starts at `vo`.
// The full worked example (8 posters, every part) is examples/ai-cant-copy/plan.js in the skill.
const vo = 0.2, T = (x) => +(x + vo).toFixed(3);
export const PLAN = {
  dur: 3.6, vo, red: '#d30d0f', name: 'Eclipse', cutSound: 3.4,
  cues: [[T(0.5), 'bulb', {}], [1.9, 'switch', {}]],
  scenes: [
    { id: 'one', t0: 0, t1: 1.8, world: 'light', cam: { y: [[0, 500], [0.8, 0, 'io5']], vz: 0.015 }, out: { dir: 'right', amt: 290, dur: 0.32 },
      layers: [
        { k: 'micro', style: 'head', text: 'SAME\nTOOLS', x: 112, y: 208, d: 0, z: 4 }, { k: 'roundel', x: 890, y: 118, mid: '1', d: 0, z: 4 },
        { k: 'disc', x: 470, y: 780, r: 330, d: 0.82, z: 8 }, { k: 'dots', x: 560, y: 1080, r: 430, spin: 9, d: 0.7, z: 7 },
        { k: 'img', src: 'bulb.webp', x: 540, y: 900, w: 420, d: 1, z: 20 },
        { k: 'barcode', x: 610, y: 1666, w: 420, h: 62, text: 'eclipse', d: 0.9, z: 9 } ],
      type: [{ x: 130, y: 1130, d: 1.04, color: '#0a0909', lines: [ { size: 108, x: 40, y: 0, words: [['one', T(0)], ['idea', T(0.3)]] }, { size: 170, x: 0, y: 74, weight: 500, words: [['one', T(0.7)], ['poster', T(0.95)]] } ] }] },
    { id: 'two', t0: 1.8, t1: 3.6, world: 'dark', in: { dir: 'right', amt: 660, dur: 0.8 }, cam: { vz: 0.04 }, layers: [
        { k: 'marquee', text: 'deeper', x: -160, y: 1080, size: 430, color: '#585858', weight: 700, v: -70, d: 0.55, z: 10 },
        { k: 'img', src: 'helmet.webp', x: 610, y: 1330, w: 760, shadow: false, d: 1, z: 20, bright: 0.86 } ],
      type: [{ x: 270, y: 430, d: 0.95, lines: [ { size: 78, x: 34, y: 0, words: [['and', T(1.8)], ['go', T(2.0)]] }, { size: 170, x: 0, y: 46, weight: 700, words: [['deep', T(2.2)]] } ] }] },
  ],
};

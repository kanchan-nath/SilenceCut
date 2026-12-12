// Eclipse runtime: a plan of moving posters. Everything is a function of time (seek-safe), nothing is random at run time.
import { PLAN } from './plan.js';
const W = PLAN.width || 1080, H = PLAN.height || 1920, CX = W / 2, CY = H / 2, FPS = PLAN.fps || 30;
const RED = PLAN.red || '#d30d0f';
document.documentElement.style.setProperty('--red', RED);
const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
export const E = {
  lin: (x) => x,
  outExpo: (x) => (x >= 1 ? 1 : 1 - Math.pow(2, -10 * x)), inExpo: (x) => (x <= 0 ? 0 : Math.pow(2, 10 * x - 10)),
  out3: (x) => 1 - Math.pow(1 - x, 3), in3: (x) => x * x * x, io3: (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2),
  out5: (x) => 1 - Math.pow(1 - x, 5), in5: (x) => x ** 5, io5: (x) => (x < 0.5 ? 16 * x ** 5 : 1 - Math.pow(-2 * x + 2, 5) / 2),
  back: (x) => 1 + 2.70158 * Math.pow(x - 1, 3) + 1.70158 * Math.pow(x - 1, 2),
};
const pr = (t, a, d, e = 'lin') => E[e](clamp((t - a) / d));
const mix = (a, b, k) => a + (b - a) * k;
const rnd = (n) => { const x = Math.sin(n * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); };
const el = (tag, cls, parent, css) => { const e = document.createElement(tag); if (cls) e.className = cls; if (css) Object.assign(e.style, css); if (parent) parent.appendChild(e); return e; };
const PRE = [];                    // frames to decode before the first paint
const svgNS = 'http://www.w3.org/2000/svg';
const svg = (w, h, inner, parent) => { const s = document.createElementNS(svgNS, 'svg'); s.setAttribute('width', w); s.setAttribute('height', h); s.setAttribute('viewBox', `0 0 ${w} ${h}`); s.style.display = 'block'; s.style.overflow = 'visible'; s.innerHTML = inner; parent.appendChild(s); return s; };
const px = (n) => n.toFixed(2) + 'px';
// keyframed number: 5  or  [[t, v, ease], [t, v, ease], ...] (ease belongs to the segment that ENDS on that key)
function kf(v, t) {
  if (typeof v === 'number') return v;
  if (t <= v[0][0]) return v[0][1];
  for (let i = 1; i < v.length; i++) if (t <= v[i][0]) return mix(v[i - 1][1], v[i][1], E[v[i][2] || 'io3']((t - v[i - 1][0]) / (v[i][0] - v[i - 1][0])));
  return v[v.length - 1][1];
}

// ---------------------------------------------------------------- the parts a poster is made of
// each maker fills `c` (a box centred on the layer's x,y) and may return fn(t, scene) called every frame
const MAKE = {
  img(L, c) {
    const i = el('img', '', c); i.src = `assets/img/${L.src}`; i.style.width = px(L.w);
    const f = [];
    if (L.shadow !== false) f.push(`drop-shadow(${L.sx ?? -18}px ${L.sy ?? 16}px ${L.sb ?? 17}px rgba(0,0,0,${L.so ?? 0.42}))`);
    if (L.bright) f.unshift(`brightness(${L.bright})`);
    if (L.rim) f.push(L.rim);
    if (L.flip) i.style.transform = 'scaleX(-1)';
    if (f.length) i.style.filter = f.join(' ');
    return L.brightKf ? (t) => { i.style.filter = `brightness(${kf(L.brightKf, t).toFixed(3)}) ${f.join(' ')}`; } : null;
  },
  disc(L, c) { const d = el('div', 'disc', c, { width: px(L.r * 2), height: px(L.r * 2) }); if (L.color) d.style.background = L.color; if (L.blur) d.style.filter = `blur(${L.blur}px)`; },
  // a red pie timer that drains: from/to = share left
  pie(L, c) {
    const d = el('div', 'disc', c, { width: px(L.r * 2), height: px(L.r * 2) });
    return (t) => { const p = kf(L.share, t) * 360; d.style.background = `conic-gradient(var(--red) ${p.toFixed(2)}deg, rgba(0,0,0,0) ${p.toFixed(2)}deg)`; };
  },
  rect(L, c) { el('div', '', c, { width: px(L.w), height: px(L.h), background: L.fill === undefined ? 'var(--red)' : L.fill, border: L.line ? `${L.line}px solid ${L.stroke || 'var(--red)'}` : 'none', borderRadius: px(L.round || 0) }); },
  dots(L, c) { const n = L.n || 64; let s = ''; for (let i = 0; i < n; i++) { const a = i / n * Math.PI * 2; s += `<circle cx="${L.r + 6 + Math.cos(a) * L.r}" cy="${L.r + 6 + Math.sin(a) * L.r}" r="${L.dot || 3.4}" fill="${L.color || RED}"/>`; } svg(L.r * 2 + 12, L.r * 2 + 12, s, c); },
  circle(L, c) { svg(L.r * 2 + 4, L.r * 2 + 4, `<circle cx="${L.r + 2}" cy="${L.r + 2}" r="${L.r}" fill="none" stroke="${L.color || 'currentColor'}" stroke-width="${L.line || 1.4}"/>`, c); },
  hair(L, c) { el('div', '', c, { width: px(L.w || 1.6), height: px(L.h || 1.6), background: 'currentColor', opacity: L.o ?? 0.75 }); },
  micro(L, c) { const d = el('div', 'micro ' + (L.style || ''), c); d.textContent = L.text; if (L.size) d.style.fontSize = px(L.size); if (L.color) d.style.color = L.color; d.style.textAlign = L.align || 'left'; c.style.transform = L.align === 'right' ? 'translate(-100%,-50%)' : L.align === 'center' ? 'translate(-50%,-50%)' : 'translate(0,-50%)'; },
  pill(L, c) { el('div', 'pill', c).textContent = L.text; },
  roundel(L, c) {
    const r = L.r || 44, t = L.text || 'one poster per line  ·  ', id = 'rp' + Math.round(L.x) + Math.round(L.y);
    svg(r * 2 + 40, r * 2 + 40, `<defs><path id="${id}" d="M ${r + 20} ${20} a ${r} ${r} 0 1 1 -0.1 0"/></defs><g class="sp"><text font-family="IT" font-size="13" font-weight="600" letter-spacing="2.4" fill="currentColor"><textPath href="#${id}" textLength="${(2 * Math.PI * r * 0.985).toFixed(0)}">${t}</textPath></text></g><text x="${r + 20}" y="${r + 28}" text-anchor="middle" font-family="IT" font-size="26" font-weight="800" fill="currentColor">${L.mid || '1'}</text>`, c);
    const g = c.querySelector('.sp'); return (t) => g.setAttribute('transform', `rotate(${(t * 28).toFixed(2)} ${r + 20} ${r + 20})`);
  },
  barcode(L, c) {
    let s = '', x = 0, i = 0; while (x < L.w) { const b = 1 + Math.floor(rnd(i + (L.seed || 3)) * 4), g = 2 + Math.floor(rnd(i * 3.7 + 9) * 9); s += `<rect x="${x}" y="0" width="${b}" height="${L.h - (rnd(i * 5.1) > 0.7 ? 14 : 0)}" fill="currentColor"/>`; x += b + g; i++; }
    svg(L.w, L.h + 26, s + `<text x="0" y="${L.h + 20}" font-family="IT" font-size="15" font-weight="500" fill="currentColor" textLength="${L.w}">${(L.text || '').toUpperCase()}</text>`, c);
  },
  matrix(L, c) { const n = L.n || 17, k = L.size / n; let s = ''; for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (rnd(x * 13.7 + y * 71.3 + (L.seed || 1)) > 0.52 || x === 0 || y === n - 1) s += `<rect x="${x * k}" y="${y * k}" width="${k + 0.3}" height="${k + 0.3}" fill="currentColor"/>`; svg(L.size, L.size, s, c); },
  cross(L, c) { const a = L.size, b = a * 0.3, k = (a - b) / 2; const p = (o) => `M ${k + o} ${o} H ${k + b - o} V ${k + o} H ${a - o} V ${k + b - o} H ${k + b - o} V ${a - o} H ${k + b - o} H ${k + o} V ${k + b - o} H ${o} V ${k + o} H ${k + o} Z`; svg(a, a, `<g fill="none" stroke="${L.color || RED}" stroke-width="1.6"><path d="${p(0)}"/><path d="${p(6)}"/><path d="${p(12)}" opacity="0.6"/></g>`, c); },
  aster(L, c) { const n = 8, r = L.r || 46; let s = ''; for (let i = 0; i < n; i++) s += `<rect x="${r - r * 0.13}" y="0" width="${r * 0.26}" height="${r * 0.98}" rx="3" fill="currentColor" transform="rotate(${i * 360 / n} ${r} ${r})"/>`; svg(r * 2, r * 2, s, c); },
  // a white square that jumps from corner to corner of a box and holds
  steps(L, c) {
    el('div', '', c, { width: px(L.size), height: px(L.size), background: L.color || '#fff', boxShadow: L.color ? 'none' : '0 4px 18px rgba(0,0,0,.18)' });
    return (t, s, st) => { const P = L.path, k = (t - s.t0) / (L.hold || 0.2), i = Math.floor(k), f = E.out5(clamp((k - i) * 2.2)); const a = P[((i - 1) % P.length + P.length) % P.length], b = P[i % P.length]; st.dx = mix(a[0], b[0], f); st.dy = mix(a[1], b[1], f); };
  },
  // a giant word that scrolls: foreground (blurred, over everything) or behind the subject (grey)
  marquee(L, c) {
    c.style.transform = 'translate(0,-50%)'; const d = el('div', 'big', c, { fontSize: px(L.size), color: L.color || '#000', filter: L.blur ? `blur(${L.blur}px)` : 'none', position: 'static' });
    d.textContent = Array(L.n || 4).fill(L.text).join(L.gap ?? ' '); if (L.weight) d.style.fontWeight = L.weight;
    return (t, s, st) => { st.dx = (L.from || 0) + (L.v || -120) * (t - s.t0); if (L.pulse) { const q = Math.exp(-Math.max(0, t - L.pulse) * 5) * (t >= L.pulse ? 1 : 0); st.k = 1 + 0.16 * q; } };
  },
  // circles that leave a point (sound, sonar)
  rings(L, c) {
    const R = []; for (let i = 0; i < (L.n || 7); i++) R.push(el('div', '', c, { position: 'absolute', left: 0, top: 0, width: px(200), height: px(200), borderRadius: '50%', border: `${L.line || 3}px solid ${L.color || RED}`, transform: 'translate(-50%,-50%)' }));
    return (t) => R.forEach((r, i) => { const n = L.n || 7, k = (((t - L.t) * (L.speed || 0.9) + i / n) % 1 + 1) % 1, on = t >= L.t ? clamp((t - L.t) * 5) : 0, loud = L.loud ? 1 + 0.9 * pr(t, L.loud, 0.3, 'out3') : 1; r.style.transform = `translate(-50%,-50%) scale(${(mix(0.5, L.max || 5, E.out3(k)) * loud).toFixed(3)})`; r.style.opacity = (on * Math.pow(1 - k, 1.4) * (L.o ?? 0.9)).toFixed(3); });
  },
  // light bulb filament + glow, flickers on at t
  filament(L, c) {
    const g = el('div', '', c, { position: 'absolute', left: 0, top: 0, width: px(L.r * 2), height: px(L.r * 2), transform: 'translate(-50%,-50%)', borderRadius: '50%', background: 'radial-gradient(circle, rgba(255,255,255,1) 0%, rgba(255,246,236,.82) 18%, rgba(255,210,190,.32) 44%, rgba(255,120,100,0) 70%)' });
    const f = el('div', '', c, { position: 'absolute', left: 0, top: 0, transform: 'translate(-50%,-50%)' });
    const k = (L.fh || L.r) / 272; svg(150 * k, 300 * k, `<g fill="none" stroke="#fff" stroke-width="${5 * k}" stroke-linecap="round" style="filter:drop-shadow(0 0 ${10 * k}px #fff)"><path d="M ${14 * k} ${8 * k} L ${22 * k} ${250 * k} L ${48 * k} ${18 * k} L ${60 * k} ${262 * k} M ${136 * k} ${8 * k} L ${128 * k} ${250 * k} L ${102 * k} ${18 * k} L ${90 * k} ${262 * k}"/></g>`, f);
    return (t) => { const a = t - L.t; let v = 0; if (a > 0) v = a < 0.05 ? 0.9 : a < 0.1 ? 0.12 : a < 0.15 ? 0.75 : a < 0.2 ? 0.2 : 0.9 + 0.1 * Math.sin(a * 19); g.style.opacity = v.toFixed(3); f.style.opacity = clamp(v * 1.2).toFixed(3); };
  },
  // a picture inside a TV tube: an eye that looks around, scan lines, flicker
  eye(L, c) {
    const b = el('div', '', c, { width: px(L.w), height: px(L.h), borderRadius: '47% 47% 47% 47% / 42% 42% 46% 46%', overflow: 'hidden', background: '#111', position: 'relative', boxShadow: 'inset 0 0 40px #000' });
    const i = el('img', '', b, { position: 'absolute' }); i.src = `assets/img/${L.src}`; const z = L.zoom || 1.35; i.style.width = px(L.w * z); const asp = L.asp || 0.765; const ih = L.w * z * asp;
    let iris; if (L.iris) { iris = el('div', '', b, { position: 'absolute', borderRadius: '50%', background: 'radial-gradient(circle, rgba(0,0,0,0) 0 24%, var(--red) 30% 78%, rgba(120,0,0,.9) 100%)', mixBlendMode: 'multiply' }); const r = L.iris[2] * L.w * z; iris.style.width = iris.style.height = px(r * 2); }
    el('div', '', b, { position: 'absolute', inset: 0, background: 'repeating-linear-gradient(0deg, rgba(0,0,0,.34) 0 2px, rgba(0,0,0,0) 2px 5px)' });
    el('div', '', b, { position: 'absolute', inset: 0, background: 'radial-gradient(ellipse at 34% 22%, rgba(255,255,255,.34), rgba(255,255,255,0) 42%), radial-gradient(ellipse at 50% 50%, rgba(0,0,0,0) 55%, rgba(0,0,0,.75) 100%)' });
    const bar = el('div', '', b, { position: 'absolute', left: 0, right: 0, height: '18%', background: 'linear-gradient(rgba(255,255,255,0), rgba(255,255,255,.16), rgba(255,255,255,0))' });
    const bl = [0, 1].map((n) => el('div', '', b, { position: 'absolute', left: 0, right: 0, height: '52%', background: '#0a0a0a', [n ? 'bottom' : 'top']: 0, transformOrigin: n ? '50% 100%' : '50% 0' }));
    return (t) => {
      const sd = L.seed || 1, k = Math.floor(t * 2.2 + sd * 0.37), f = E.out5(clamp(((t * 2.2 + sd * 0.37) - k) * 4));
      const lk = (n) => (L.stare && t > L.stare ? [0, 0] : [(rnd(n * 3.1 + sd) - 0.5) * L.w * 0.16, (rnd(n * 7.7 + sd) - 0.5) * L.h * 0.08]);
      const A = lk(k - 1), B = lk(k), x = mix(A[0], B[0], f), y = mix(A[1], B[1], f);
      const bx = (L.w - L.w * z) * (L.ax ?? 0.5), by = (L.h - ih) * (L.ay ?? 0.5); i.style.left = px(bx + x); i.style.top = px(by + y);
      if (iris) { iris.style.left = px(bx + x + L.iris[0] * L.w * z - L.iris[2] * L.w * z); iris.style.top = px(by + y + L.iris[1] * ih - L.iris[2] * L.w * z); iris.style.opacity = L.irisOn ? pr(t, L.irisOn, 0.16).toFixed(3) : 1; }
      const on = L.on2 ? clamp((t - L.on2) * 9) : 1, fl = 0.9 + 0.1 * rnd(Math.floor(t * 30) + sd); b.style.opacity = (on * fl).toFixed(3); bar.style.top = (((t * 0.7 + sd * 0.3) % 1.3) * 100 - 20).toFixed(1) + '%';
      const bt = ((t + sd * 0.61) % 2.3), q = L.blink === false ? 0 : bt < 0.12 ? Math.sin(bt / 0.12 * Math.PI) : 0; bl.forEach((e) => { e.style.transform = `scaleY(${q.toFixed(3)})`; });
    };
  },
  // watch hands; spin = turns of the minute hand over [a, b]
  hands(L, c) {
    const r = L.r; const mk = (d) => { const g = el('div', '', c, { position: 'absolute', left: 0, top: 0 }); svg(r * 2, r * 2, d, g); g.style.transformOrigin = `${r}px ${r}px`; g.style.left = g.style.top = px(-r); g.style.filter = 'drop-shadow(-3px 4px 3px rgba(0,0,0,.35))'; return g; };
    const h = mk(`<path d="M ${r - 3} ${r} L ${r - 4} ${r * 0.62} C ${r - 24} ${r * 0.55}, ${r - 14} ${r * 0.46}, ${r} ${r * 0.36} C ${r + 14} ${r * 0.46}, ${r + 24} ${r * 0.55}, ${r + 4} ${r * 0.62} L ${r + 3} ${r} Z" fill="#0a0a0a"/>`);
    const m = mk(`<path d="M ${r - 5} ${r + r * 0.12} L ${r - 2.4} ${r * 0.5} L ${r - 8} ${r * 0.34} L ${r} ${r * 0.08} L ${r + 8} ${r * 0.34} L ${r + 2.4} ${r * 0.5} L ${r + 5} ${r + r * 0.12} Z" fill="#0a0a0a"/><circle cx="${r}" cy="${r}" r="${r * 0.075}" fill="#0a0a0a"/>`);
    return (t) => { const a = kf(L.turns, t) * 360; m.style.transform = `rotate(${(a + (L.base || 0)).toFixed(2)}deg)`; h.style.transform = `rotate(${(a / 12 + (L.hbase || 0)).toFixed(2)}deg)`; };
  },
  bubbles(L, c) {
    const n = L.n || 16, B = []; for (let i = 0; i < n; i++) { const s = 8 + rnd(i * 3.3) * (L.max || 34); B.push(el('div', '', c, { position: 'absolute', width: px(s), height: px(s), borderRadius: '50%', border: '1.5px solid rgba(255,255,255,.55)', background: 'radial-gradient(circle at 32% 30%, rgba(255,255,255,.55), rgba(255,255,255,.04) 45%)' })); }
    return (t) => B.forEach((b, i) => { const sp = 0.22 + rnd(i * 9.1) * 0.35, k = (t * sp + rnd(i * 5.7)) % 1; b.style.left = px((rnd(i * 2.9) - 0.5) * L.w + Math.sin(t * 2.4 + i) * 10); b.style.top = px((0.5 - k) * L.h); b.style.opacity = (Math.sin(k * Math.PI) * 0.9).toFixed(3); });
  },
  // total eclipse: a black disc slides over the red one; the corona lights as it closes
  eclipse(L, c) {
    const R = L.r; const cor = el('div', '', c, { position: 'absolute', left: 0, top: 0, width: px(R * 2), height: px(R * 2), borderRadius: '50%', transform: 'translate(-50%,-50%)', boxShadow: `0 0 ${R * 0.05}px ${R * 0.012}px #fff, 0 0 ${R * 0.16}px ${R * 0.05}px rgba(255,120,100,.95), 0 0 ${R * 0.5}px ${R * 0.14}px rgba(211,13,15,.75), 0 0 ${R * 1.3}px ${R * 0.3}px rgba(211,13,15,.35)` });
    const moon = el('div', '', c, { position: 'absolute', left: 0, top: 0, width: px(R * 2 * 1.004), height: px(R * 2 * 1.004), borderRadius: '50%', background: 'radial-gradient(circle at 60% 60%, #0b0909 0%, #030202 70%)' });
    const dia = el('div', '', c, { position: 'absolute', left: px(R * 0.70), top: px(-R * 0.70), width: px(R * 0.9), height: px(R * 0.9), transform: 'translate(-50%,-50%)', background: 'radial-gradient(circle, #fff 0 6%, rgba(255,240,235,.8) 10%, rgba(255,90,70,.35) 28%, rgba(255,0,0,0) 62%)' });
    return (t) => { const k = pr(t, L.a, L.b - L.a, 'io3'); const x = mix(L.fromX ?? R * 2.6, 0, k), y = mix(L.fromY ?? -R * 0.9, 0, k); moon.style.transform = `translate(calc(-50% + ${px(x)}), calc(-50% + ${px(y)}))`; moon.style.opacity = clamp((t - L.a) * 12); const o = pr(t, L.b - 0.1, 0.22, 'out3'); cor.style.opacity = (o * (0.92 + 0.08 * Math.sin(t * 7))).toFixed(3); cor.style.transform = `translate(-50%,-50%) scale(${(1 + 0.02 * pr(t, L.b, 2)).toFixed(4)})`; const d = t - (L.b - 0.1); dia.style.opacity = d > 0 ? Math.max(0.0, (d < 0.1 ? d / 0.1 : Math.exp(-(d - 0.1) * 2.4))).toFixed(3) : 0; };
  },

  // the user, moving: cut-out frames made by live.py (15 a second). tube: 1 = inside a television screen
  live(L, c) {
    const k = L.w / (L.fw || L.w), cv = el('canvas', '', null, { display: 'block', width: px(L.w), height: px((L.fh || L.h) * k) }); cv.width = L.fw || L.w; cv.height = L.fh || L.h; const g = cv.getContext('2d');
    const F = []; for (let i = 0; i < L.n; i++) { const im = new Image(); im.src = `assets/live/${L.dir}/${String(i).padStart(4, '0')}.webp`; F.push(im); PRE.push(im.decode().catch(() => {})); }
    if (L.tube) {
      const b = el('div', '', c, { width: px(L.w), height: px(L.th || L.w * 0.725), borderRadius: '47% 47% 47% 47% / 42% 42% 46% 46%', overflow: 'hidden', background: '#111', position: 'relative' }); cv.style.position = 'absolute'; cv.style.left = 0; cv.style.top = px(((L.th || L.w * 0.725) - (L.fh * k)) / 2); b.appendChild(cv);
      el('div', '', b, { position: 'absolute', inset: 0, background: 'repeating-linear-gradient(0deg, rgba(0,0,0,.3) 0 2px, rgba(0,0,0,0) 2px 5px)' }); el('div', '', b, { position: 'absolute', inset: 0, background: 'radial-gradient(ellipse at 34% 22%, rgba(255,255,255,.28), rgba(255,255,255,0) 42%), radial-gradient(ellipse at 50% 50%, rgba(0,0,0,0) 55%, rgba(0,0,0,.75) 100%)' });
      if (L.on2) b.dataset.x = 1; L._b = b;
    } else { c.appendChild(cv); const f = []; if (L.shadow !== false) f.push(`drop-shadow(${L.sx ?? -20}px ${L.sy ?? 14}px ${L.sb ?? 22}px rgba(0,0,0,${L.so ?? 0.45}))`); if (L.rim) f.push(L.rim); cv.style.filter = f.join(' '); L._f = f.join(' '); L._cv = cv; }
    let last = -1;
    return (t) => { const i = Math.max(0, Math.min(L.n - 1, Math.floor((t - L.t) * L.fps + 1e-3))); if (i !== last || L._dirty) { if (F[i].complete && F[i].naturalWidth) { g.clearRect(0, 0, cv.width, cv.height); g.drawImage(F[i], 0, 0, cv.width, cv.height); last = i; } } if (L.brightKf && L._cv) L._cv.style.filter = `brightness(${kf(L.brightKf, t).toFixed(3)}) ${L._f}`; if (L.on2 && L._b) L._b.style.opacity = clamp((t - L.on2) * 9).toFixed(3); };
  },
  // pictures that change in a screen (or a frame) every `hold` seconds
  swap(L, c) {
    const b = el('div', '', c, { width: px(L.w), height: px(L.h), overflow: 'hidden', position: 'relative', background: L.ground || '#e9e6e6', borderRadius: L.round || (L.tube ? '47% 47% 47% 47% / 42% 42% 46% 46%' : '0'), boxShadow: L.frame ? '0 10px 30px rgba(0,0,0,.35)' : 'none' });
    const I = L.srcs.map((q) => { const o = typeof q === 'string' ? { src: q } : q; const d = el('div', '', b, { position: 'absolute', inset: 0, background: o.bg || 'transparent' }); if (o.disc) el('div', 'disc', d, { position: 'absolute', left: '50%', top: '50%', width: '62%', aspectRatio: '1', transform: 'translate(-50%,-50%)' }); const i = el('img', '', d, { position: 'absolute', left: '50%', top: '50%', width: (o.w || 100) + '%', transform: `translate(-50%,-50%) translateY(${o.y || 0}%) rotate(${o.r || 0}deg)` }); i.src = 'assets/img/' + o.src; return d; });
    if (L.tube) { el('div', '', b, { position: 'absolute', inset: 0, background: 'repeating-linear-gradient(0deg, rgba(0,0,0,.28) 0 2px, rgba(0,0,0,0) 2px 5px)' }); el('div', '', b, { position: 'absolute', inset: 0, background: 'radial-gradient(ellipse at 34% 22%, rgba(255,255,255,.3), rgba(255,255,255,0) 42%), radial-gradient(ellipse at 50% 50%, rgba(0,0,0,0) 55%, rgba(0,0,0,.7) 100%)' }); }
    return (t) => { const k = L.at ? L.at.filter((x) => t >= x).length - 1 : Math.floor((t - L.t) / L.hold), i = ((Math.max(0, k) % I.length) + I.length) % I.length; I.forEach((d, n) => { d.style.visibility = n === i ? 'visible' : 'hidden'; }); const a = L.at ? t - L.at[Math.max(0, k)] : (t - L.t) - k * L.hold; I[i].style.transform = `scale(${(1 + 0.16 * Math.exp(-a * 14)).toFixed(4)})`; };
  },
  // copies of one cut-out around a hub (many hands)
  wheel(L, c) {
    const A = []; for (let i = 0; i < L.n; i++) { const i2 = el('img', '', c, { position: 'absolute', left: 0, top: 0, width: px(L.w), transformOrigin: '0 0', filter: 'drop-shadow(-10px 12px 12px rgba(0,0,0,.45))' }); i2.src = 'assets/img/' + L.src; A.push(i2); }
    return (t, s) => A.forEach((e, i) => { const p = pr(t, (L.t ?? s.t0) + i * (L.lag ?? 0.07), 0.4, 'out5'); const a = i * 360 / L.n + (L.spin2 || 14) * (t - s.t0) + (1 - p) * -60; e.style.transform = `rotate(${a.toFixed(2)}deg) translate(${px(L.r * p)}, 0) rotate(${L.rot0 || 0}deg) translate(0,-50%) ${L.flip ? `translate(${L.w}px,0) scaleX(-1)` : ''}`; e.style.opacity = clamp(p * 3); });
  },
  // a cut-out that is built out of slabs
  slabs(L, c) {
    const n = L.n || 8, w = L.w, h = L.w * L.asp, A = []; const b = el('div', '', c, { width: px(w), height: px(h), position: 'relative', filter: `drop-shadow(-18px 16px 16px rgba(0,0,0,.4)) brightness(${L.bright || 1})` });
    for (let i = 0; i < n; i++) A.push(el('div', '', b, { position: 'absolute', left: 0, top: px(i * h / n), width: px(w), height: px(h / n + 1), background: `url(assets/img/${L.src}) 0 ${-(i * h / n)}px / ${w}px ${h}px no-repeat` }));
    return (t) => A.forEach((e, i) => { const o = n - 1 - i, p = pr(t, L.t + o * (L.lag || 0.11), L.dur2 || 0.36, 'out5'), sd = o % 2 ? 1 : -1; e.style.transform = `translate(${px(sd * 900 * (1 - p))}, ${px(-120 * (1 - p))}) rotate(${(sd * 8 * (1 - p)).toFixed(2)}deg)`; e.style.opacity = p > 0 ? 1 : 0; });
  },
  // a real 3D solid, flat-shaded in grey (ico, cube, octa)
  solid(L, c) {
    const R = L.r, cv = el('canvas', '', c, { display: 'block', width: px(R * 2.4), height: px(R * 2.4), filter: 'drop-shadow(-20px 22px 18px rgba(0,0,0,.5))' }); cv.width = cv.height = R * 2.4; const g = cv.getContext('2d'); const f = (1 + Math.sqrt(5)) / 2; let V, F;
    if (L.shape === 'cube') { V = []; for (const x of [-1, 1]) for (const y of [-1, 1]) for (const z of [-1, 1]) V.push([x * .62, y * .62, z * .62]); F = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]; }
    else if (L.shape === 'octa') { V = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]; F = [[0, 2, 4], [2, 1, 4], [1, 3, 4], [3, 0, 4], [2, 0, 5], [1, 2, 5], [3, 1, 5], [0, 3, 5]]; }
    else { V = [[-1, f, 0], [1, f, 0], [-1, -f, 0], [1, -f, 0], [0, -1, f], [0, 1, f], [0, -1, -f], [0, 1, -f], [f, 0, -1], [f, 0, 1], [-f, 0, -1], [-f, 0, 1]].map((v) => v.map((q) => q / 1.902)); F = [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]]; }
    return (t, s) => { const a = (t - s.t0) * (L.speed || 1.6) + (L.ph || 0), b = a * 0.7 + 0.5, ca = Math.cos(a), sa = Math.sin(a), cb = Math.cos(b), sb = Math.sin(b); const P = V.map(([x, y, z]) => { const x1 = x * ca + z * sa, z1 = -x * sa + z * ca, y1 = y * cb - z1 * sb, z2 = y * sb + z1 * cb; return [x1, y1, z2]; }); g.clearRect(0, 0, cv.width, cv.height); const o = R * 1.2;
      F.map((q) => { const A = P[q[0]], B = P[q[1]], C = P[q[2]]; const u = [B[0] - A[0], B[1] - A[1], B[2] - A[2]], v = [C[0] - A[0], C[1] - A[1], C[2] - A[2]]; let nx = u[1] * v[2] - u[2] * v[1], ny = u[2] * v[0] - u[0] * v[2], nz = u[0] * v[1] - u[1] * v[0]; const l = Math.hypot(nx, ny, nz); const cx = q.reduce((m, i) => m + P[i][0], 0) / q.length, cy = q.reduce((m, i) => m + P[i][1], 0) / q.length, cz = q.reduce((m, i) => m + P[i][2], 0) / q.length; if (nx * cx + ny * cy + nz * cz < 0) { nx = -nx; ny = -ny; nz = -nz; } return { q, z: cz, nx: nx / l, ny: ny / l, nz: nz / l }; }).filter((m) => m.nz > 0).sort((m, n) => m.z - n.z).forEach((m) => { const li = clamp(m.nx * -0.5 + m.ny * -0.62 + m.nz * 0.6), v = Math.round(16 + 222 * Math.pow(li, 1.15)); g.beginPath(); m.q.forEach((i, j) => g[j ? 'lineTo' : 'moveTo'](o + P[i][0] * R, o + P[i][1] * R)); g.closePath(); g.fillStyle = `rgb(${v},${v},${v})`; g.fill(); g.strokeStyle = `rgb(${v},${v},${v})`; g.lineWidth = 1; g.stroke(); }); };
  },
  // a box of the poster that only exists to be moved by custom code in the plan
  html(L, c) { c.innerHTML = L.html; c.style.whiteSpace = 'nowrap'; return L.fn ? (t, s, st) => L.fn(c, t, s, st, { kf, pr, mix, E }) : null; },
};

// ---------------------------------------------------------------- type: words rise and fade in on their own onset
function makeType(B, sc) {
  const b = el('div', 'blk' + (B.shadow ? ' sh' : ''), sc.el); b.style.zIndex = B.z ?? 60; const words = [];
  for (const ln of B.lines) {
    const d = el('div', 'ln', b, { fontSize: px(ln.size), fontWeight: ln.weight || 400, left: px(ln.x || 0), top: px(ln.y || 0), color: ln.color || B.color || (sc.world === 'dark' ? '#fff' : '#0a0909') });
    if (ln.ls !== undefined) d.style.letterSpacing = ln.ls + 'em';
    ln.words.forEach(([tx, t], i) => { const w = el('span', 'w', d); w.textContent = tx + (i < ln.words.length - 1 ? ' ' : ''); words.push({ w, t, size: ln.size }); });
  }
  return { B, b, words };
}
function drawType(T, t, cam) {
  const { B, b, words } = T; const on = t >= (B.on ?? -1) && t < (B.off ?? 1e9); b.style.display = on ? 'block' : 'none'; if (!on) return;
  const d = B.d ?? 1, k = Math.pow(cam.z, B.dz ?? d); const x = CX + (B.x - CX) * k + cam.x * d + (B.vx || 0) * (t - T.t0), y = CY + (B.y - CY) * k + cam.y * d + (B.vy || 0) * (t - T.t0);
  b.style.transform = `translate(${px(x)}, ${px(y)}) scale(${k.toFixed(4)}) rotate(${(B.rot || 0) + cam.r * d}deg)`;
  if (B.colorKf) b.querySelectorAll('.ln').forEach((l) => { const v = Math.round(kf(B.colorKf, t) * 255); l.style.color = `rgb(${v},${v},${v})`; });
  for (const q of words) { const a = clamp((t - (q.t - 0.07)) / 0.26); const o = E.out3(a); q.w.style.opacity = (a <= 0 ? 0 : Math.pow(a, 0.8)).toFixed(3); q.w.style.transform = `translateY(${px((1 - o) * q.size * 0.24)})`; }
}

// ---------------------------------------------------------------- scenes
const stage = document.getElementById('stage');
// face scenes: #faceBase (the room, real colour) < #back (layers behind the head) < #faceCut (the colour cut-out) < #stage (type, margins, front layers)
const back = document.getElementById('back'), fBase = document.getElementById('faceBase'), fCut = document.getElementById('faceCut');
const scenes = PLAN.scenes.map((S) => {
  const s = { ...S }; s.el = el('div', `scene ${S.world}`, stage); if (S.face) { s.bk = el('div', `scene ${S.world}`, back); if (!S.face.base) el('div', 'ground', s.bk); } else el('div', 'ground', s.el);
  if (S.groundKf) s.black = el('div', '', s.bk || s.el, { position: 'absolute', inset: 0, background: '#000' });
  s.L = S.layers.map((L, n) => { const l = el('div', 'l', S.face && (L.z ?? 10 + n) < 20 ? s.bk : s.el); l.style.zIndex = L.z ?? 10 + n; if (L.blend) l.style.mixBlendMode = L.blend; if (L.o !== undefined && L.k !== 'hair' && L.k !== 'rings') l.style.opacity = L.o; if (L.clip) l.style.clipPath = L.clip; const c = el('div', 'c', l); const fn = MAKE[L.k](L, c); return { L, l, c, fn }; });
  s.T = (S.type || []).map((B) => Object.assign(makeType(B, s), { t0: S.t0 }));
  if (S.lamp) { s.lampEl = el('div', 'lamp', s.el); s.lampEl.style.zIndex = S.lamp.z ?? 55; s.lampEl.style.background = S.lamp.side === 'right' ? 'linear-gradient(258deg, rgba(8,3,3,.9), rgba(8,4,4,.55) 45%, rgba(8,5,5,.3))' : 'linear-gradient(102deg, rgba(8,3,3,.9), rgba(8,4,4,.55) 45%, rgba(8,5,5,.3))'; }
  return s;
});
const DIR = { right: [1, 0], left: [-1, 0], up: [0, -1], down: [0, 1] };
function camera(s, t) {
  const cam = { x: 0, y: 0, z: 1, r: 0 }; const a = t - s.t0, left = s.t1 - t; const C = s.cam || {};
  cam.x = kf(C.x ?? 0, t) + (C.vx || 0) * a; cam.y = kf(C.y ?? 0, t) + (C.vy || 0) * a; cam.z = kf(C.z ?? 1, t) * (1 + (C.vz || 0) * a); cam.r = kf(C.r ?? 0, t) + (C.vr || 0) * a;
  if (s.in) { const d = s.in.dur || 0.55, k = 1 - E[s.in.ease || 'outExpo'](clamp(a / d)); if (s.in.dir === 'zoom') cam.z *= mix(1, s.in.amt || 0.8, k); else { const v = DIR[s.in.dir], m = s.in.amt || (v[0] ? 620 : 800); cam.x -= v[0] * m * k; cam.y -= v[1] * m * k; } if (s.in.r) cam.r += s.in.r * k; }
  if (s.out) { const d = s.out.dur || 0.3, k = E[s.out.ease || 'in5'](clamp(1 - left / d)); if (s.out.dir === 'zoom') cam.z *= mix(1, s.out.amt || 3.4, k); else { const v = DIR[s.out.dir], m = s.out.amt || (v[0] ? 240 : 620); cam.x += v[0] * m * k; cam.y += v[1] * m * k; } if (s.out.r) cam.r += s.out.r * k; }
  return cam;
}
let cur = null;
export function renderAt(tt) {
  const t = Math.min(Math.round(tt * FPS) / FPS + 1e-6, PLAN.dur);
  const s = scenes.find((q) => t >= q.t0 - 1e-4 && t < q.t1 - 1e-4) || scenes[scenes.length - 1];
  if (cur !== s) { scenes.forEach((q) => { q.el.style.display = q === s ? 'block' : 'none'; if (q.bk) q.bk.style.display = q === s ? 'block' : 'none'; }); cur = s;
    if (fBase) { const f = s.face; fBase.style.visibility = f && f.base ? 'visible' : 'hidden'; fCut.style.visibility = f && f.cut !== false ? 'visible' : 'hidden'; fCut.style.webkitMaskImage = fCut.style.maskImage = f && !f.base ? (f.mask || PLAN.faceMask || 'none') : 'none'; } }
  const cam = camera(s, t);
  if (s.face && fBase) { const f = s.face, k = cam.z * kf(f.s ?? 1, t), tr = `translate(${px(cam.x + kf(f.x ?? 0, t))}, ${px(cam.y + kf(f.y ?? 0, t))}) scale(${k.toFixed(4)})`; fBase.style.transform = fCut.style.transform = tr;
    if (f.glow) { const g = kf(f.glow, t); fCut.style.filter = g > 0.01 ? `drop-shadow(0 0 ${(7 * g).toFixed(1)}px rgba(255,190,175,${(0.9 * g).toFixed(2)})) drop-shadow(0 0 ${(26 * g).toFixed(1)}px rgba(230,30,22,${(0.85 * g).toFixed(2)}))` : 'none'; } else fCut.style.filter = 'none'; }
  for (const { L, l, c, fn } of s.L) {
    const st = { dx: 0, dy: 0, k: 1, r: 0, o: null }; if (fn) fn(t, s, st);
    let vis = t >= (L.on ?? -1) && t < (L.off ?? 1e9); l.style.display = vis ? 'block' : 'none'; if (!vis) continue;
    let ex = 0, ey = 0, ek = 1, eo = 1;
    if (L.enter) { const p = pr(t, L.on ?? s.t0, L.enter.dur || 0.42, L.enter.ease || 'out5'); ex = (L.enter.x || 0) * (1 - p); ey = (L.enter.y || 0) * (1 - p); ek = mix(L.enter.k ?? 1, 1, p); if (L.enter.fade) eo = clamp(p * 2); }
    const a = t - s.t0, d = L.d ?? 1, k = Math.pow(cam.z, L.dz ?? d);
    const lx = kf(L.x, t) + (L.vx || 0) * a + st.dx + ex + (L.sway ? Math.sin(a * (L.sway[2] || 1.4)) * L.sway[0] : 0), ly = kf(L.y, t) + (L.vy || 0) * a + st.dy + ey + (L.sway ? Math.cos(a * (L.sway[2] || 1.4) * 0.9) * L.sway[1] : 0);
    const x = CX + (lx - CX) * k + cam.x * d, y = CY + (ly - CY) * k + cam.y * d;
    const r = (L.rot ? kf(L.rot, t) : 0) + (L.spin || 0) * a + st.r + cam.r * d;
    l.style.transform = `translate(${px(x)}, ${px(y)}) scale(${(k * ek * st.k * kf(L.scale ?? 1, t)).toFixed(4)}) rotate(${r.toFixed(3)}deg)`;
    if (L.enter || L.oKf) l.style.opacity = (eo * (L.oKf ? kf(L.oKf, t) : L.o ?? 1)).toFixed(3);
  }
  for (const T of s.T) drawType(T, t, cam);
  if (s.lampEl) s.lampEl.style.opacity = (1 - pr(t, s.lamp.t, s.lamp.dur || 1, s.lamp.ease || 'io3')).toFixed(3);
  if (s.black) { const v = kf(s.groundKf, t); s.black.style.opacity = v.toFixed(3); s.el.style.color = v > 0.5 ? '#f2f2f2' : ''; }
}
const DUR = PLAN.dur; const proxy = { t: 0 };
window.__timelines = window.__timelines || {};
window.__eclipse = { renderAt, PLAN };
const boot = () => { const tl = gsap.timeline({ paused: true }); tl.to(proxy, { t: DUR, duration: DUR, ease: 'none', onUpdate: () => renderAt(proxy.t) }, 0); window.__timelines['main'] = tl; renderAt(0); };
await Promise.all(PRE); document.querySelectorAll('img').forEach((i) => PRE.push(i.decode().catch(() => {}))); await Promise.all(PRE);
boot();

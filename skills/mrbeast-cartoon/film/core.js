// Shared drawing helpers for the MrBeast-style lemo-opuscar film project.
import { clamp, lerp, seg, eio, eo, back, mulberry, hash, TAU } from '/core/lib.js';

export { clamp, lerp, seg, eio, eo, back, mulberry, hash, TAU };

export const W = 1280, H = 720, DW = 1920, DH = 1080, S = W / DW;
export const canvas = document.getElementById('c');
canvas.width = W;
canvas.height = H;
export const ctx = canvas.getContext('2d', { alpha: false });
export const FONT = 'LilitaOne';
export const INK = '#08090d';
export const INK_SOFT = 'rgba(8,9,13,0.9)';

export function hexRgb(hex) {
  let h = hex.replace('#', '');
  if (h.length === 3) h = h.split('').map(c => c + c).join('');
  const n = parseInt(h, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
export function shade(hex, f) {
  if (hex.startsWith('rgb')) return hex;
  const [r, g, b] = hexRgb(hex);
  if (f <= 1) return `rgb(${Math.round(r * f)},${Math.round(g * f)},${Math.round(b * f)})`;
  const k = Math.min(1, f - 1);
  return `rgb(${Math.round(r + (255 - r) * k)},${Math.round(g + (255 - g) * k)},${Math.round(b + (255 - b) * k)})`;
}
export function rgba(hex, a) {
  const [r, g, b] = hexRgb(hex);
  return `rgba(${r},${g},${b},${a})`;
}
export function rng(seed) {
  return mulberry((Math.abs(seed) * 2654435761) >>> 0);
}
export function path(pts, close = true) {
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
  if (close) ctx.closePath();
}
export function fillPoly(pts, fill, stroke = null, lw = 2) {
  path(pts);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.lineJoin = 'round'; ctx.stroke(); }
}
export function circle(x, y, r, fill, stroke = null, lw = 2) {
  ctx.beginPath();
  ctx.arc(x, y, Math.max(0.1, r), 0, TAU);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke(); }
}
export function ellipse(x, y, rx, ry, fill, stroke = null, lw = 2, rot = 0) {
  ctx.beginPath();
  ctx.ellipse(x, y, Math.max(0.1, rx), Math.max(0.1, ry), rot, 0, TAU);
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke(); }
}
export function capsule(x1, y1, x2, y2, w, color, outline = null, lw = 3) {
  ctx.lineCap = 'round';
  if (outline) {
    ctx.strokeStyle = outline;
    ctx.lineWidth = w + lw * 2;
    ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  }
  ctx.strokeStyle = color;
  ctx.lineWidth = w;
  ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
}

export function boldText(text, x, y, size, opts = {}) {
  const {
    fill = '#ffe600', stroke = INK, strokeW = size * 0.14, align = 'center',
    rot = 0, scale = 1, maxW = 1700, shadow = true, alpha = 1, glow = null,
  } = opts;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.translate(x, y);
  ctx.rotate(rot);
  ctx.scale(scale, scale);
  let fs = size;
  ctx.font = `${fs}px ${FONT}`;
  while (ctx.measureText(text).width > maxW && fs > 18) {
    fs -= 4;
    ctx.font = `${fs}px ${FONT}`;
  }
  ctx.textAlign = align;
  ctx.textBaseline = 'middle';
  ctx.lineJoin = 'round';
  ctx.miterLimit = 2;
  if (glow) {
    ctx.shadowColor = glow;
    ctx.shadowBlur = 36;
  }
  if (shadow) {
    ctx.fillStyle = 'rgba(0,0,0,0.45)';
    ctx.strokeStyle = 'rgba(0,0,0,0.45)';
    ctx.lineWidth = strokeW;
    ctx.strokeText(text, 8, 12);
    ctx.fillText(text, 8, 12);
  }
  ctx.shadowBlur = 0;
  ctx.lineWidth = strokeW;
  ctx.strokeStyle = stroke;
  ctx.strokeText(text, 0, 0);
  ctx.fillStyle = fill;
  ctx.fillText(text, 0, 0);
  ctx.restore();
}

export function burst(cx, cy, rOut, rIn, n, fill, stroke = INK, rot = 0, lw = 8) {
  const pts = [];
  for (let i = 0; i < n * 2; i++) {
    const a = rot + (i / (n * 2)) * TAU;
    const r = i % 2 === 0 ? rOut : rIn;
    pts.push([cx + Math.cos(a) * r, cy + Math.sin(a) * r]);
  }
  fillPoly(pts, fill, stroke, lw);
}

export function pill(cx, cy, text, opts = {}) {
  const {
    size = 56, bg = INK, border = '#ffe600', fill = '#ffffff', padX = 42, padY = 14,
    skew = -0.12, scale = 1, rot = 0, alpha = 1, maxW = 1500,
  } = opts;
  if (!text) return;
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.translate(cx, cy);
  ctx.rotate(rot);
  ctx.scale(scale, scale);
  let fs = size;
  ctx.font = `${fs}px ${FONT}`;
  const tw = ctx.measureText(text).width;
  fs = Math.min(fs, fs * (maxW / Math.max(1, tw)));
  ctx.font = `${fs}px ${FONT}`;
  const w = ctx.measureText(text).width + padX * 2;
  const h = fs + padY * 2;
  ctx.beginPath();
  const sk = h * skew;
  ctx.moveTo(-w / 2 + sk, -h / 2);
  ctx.lineTo(w / 2 + sk, -h / 2);
  ctx.lineTo(w / 2 - sk, h / 2);
  ctx.lineTo(-w / 2 - sk, h / 2);
  ctx.closePath();
  ctx.fillStyle = bg;
  ctx.fill();
  ctx.strokeStyle = border;
  ctx.lineWidth = 7;
  ctx.lineJoin = 'round';
  ctx.stroke();
  ctx.fillStyle = fill;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, 0, fs * 0.06);
  ctx.restore();
}

const patternCache = new Map();
export function halftonePattern(color, alpha = 0.22, step = 36, radius = 5) {
  const key = `${color}|${alpha}|${step}|${radius}`;
  if (patternCache.has(key)) return patternCache.get(key);
  const cv = document.createElement('canvas');
  cv.width = step * 2;
  cv.height = step * 2;
  const c = cv.getContext('2d');
  c.fillStyle = rgba(color, alpha);
  for (const [ox, oy] of [[0, 0], [step, step]]) {
    c.beginPath();
    c.arc(ox + step / 2, oy + step / 2, radius, 0, TAU);
    c.fill();
  }
  const pat = ctx.createPattern(cv, 'repeat');
  patternCache.set(key, pat);
  return pat;
}
export function fillHalftone(x, y, w, h, color, alpha = 0.22, step = 36, radius = 5) {
  ctx.fillStyle = halftonePattern(color, alpha, step, radius);
  ctx.fillRect(x, y, w, h);
}

export function speedLines(cx, cy, color, n = 40, r0 = 360, r1 = 1100, t = 0, alpha = 0.5, width = 8, seed = 1) {
  const R = rng(seed);
  ctx.save();
  ctx.globalAlpha = alpha;
  ctx.strokeStyle = color;
  ctx.lineCap = 'round';
  for (let i = 0; i < n; i++) {
    const a = R() * TAU;
    const off = ((t * (0.6 + R() * 1.4) + R()) % 1);
    const s = r0 + off * (r1 - r0) * 0.45;
    const len = 60 + R() * 220;
    ctx.lineWidth = width * (0.4 + R() * 0.9);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * s, cy + Math.sin(a) * s);
    ctx.lineTo(cx + Math.cos(a) * (s + len), cy + Math.sin(a) * (s + len));
    ctx.stroke();
  }
  ctx.restore();
}

export function confetti(t, n, colors, seed = 1, opts = {}) {
  const { area = [0, 0, DW, DH], size = 18, fall = 900, alpha = 1, drift = 240 } = opts;
  const R = rng(seed);
  ctx.save();
  ctx.globalAlpha *= alpha;
  for (let i = 0; i < n; i++) {
    const sx = area[0] + R() * area[2];
    const start = R() * 2.2;
    const sp = fall * (0.55 + R() * 0.9);
    const dr = (R() - 0.5) * drift;
    const tt = t + start;
    const y = area[1] + ((tt * sp) % (area[3] + 120)) - 60;
    const x = sx + Math.sin(tt * 2.2 + R() * 6) * 46 + dr * 0.25;
    const w = size * (0.6 + R() * 0.9);
    const h = size * (0.4 + R() * 0.7);
    const col = colors[Math.floor(R() * colors.length)];
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(tt * (2 + R() * 4) + R() * 6);
    ctx.fillStyle = col;
    ctx.fillRect(-w / 2, -h / 2, w, h);
    ctx.strokeStyle = 'rgba(0,0,0,0.35)';
    ctx.lineWidth = 2;
    ctx.strokeRect(-w / 2, -h / 2, w, h);
    ctx.restore();
  }
  ctx.restore();
}

export function drawCallout(beat, lt, calm = false) {
  const text = (beat.callout || '').toUpperCase();
  const len = text.length;
  const size = len <= 6 ? 150 : len <= 10 ? 124 : len <= 15 ? 104 : len <= 20 ? 86 : 74;
  if (calm) {
    // crisp, centered headline that settles gently; no burst / flash / pulse
    const settle = eo(clamp(lt / 0.42, 0, 1));
    const sc = lerp(1.10, 1, settle);
    const rot = Math.sin(lt * 1.4) * 0.003;
    boldText(text, 960, 150, size, {
      fill: '#ffffff', strokeW: size * 0.15, rot, scale: sc, maxW: 1660,
    });
    if (beat.sub) {
      const psc = eo(clamp((lt - 0.10) / 0.42, 0, 1));
      pill(960, 274, beat.sub.toUpperCase(), {
        size: 52, border: beat.visual === 'neon' ? '#00f0ff' : '#ffe600', bg: '#08090d',
        fill: '#ffffff', scale: lerp(0.94, 1, psc), rot: 0, maxW: 1420,
      });
    }
    return;
  }
  const shot = lt < 1.5 ? 0 : 1;
  const st = shot === 0 ? lt : lt - 1.5;
  const slam = back(clamp(st / 0.24), 2.2);
  const sc = lerp(1.55, 1, clamp(slam, 0.2, 1.12)) * (1 + 0.018 * Math.sin(lt * 13));
  const rot = (shot === 0 ? -0.032 : 0.024) + Math.sin(lt * 5) * 0.008;
  if (shot === 1) {
    burst(960, 150, size * 1.62, size * 1.18, 14, beat.visual === 'neon' ? '#ff2bd6' : '#ff2b2b', INK, lt * 1.5, 9);
  }
  boldText(text, 960, 150, size, {
    fill: shot === 0 ? '#ffffff' : '#ffe600', strokeW: size * 0.13, rot, scale: sc, maxW: 1660,
  });
  if (beat.sub) {
    const psc = back(clamp((st - 0.06) / 0.24), 2.0);
    pill(960, 270, beat.sub.toUpperCase(), {
      size: 54, border: beat.visual === 'neon' ? '#00f0ff' : '#ffe600', bg: '#08090d',
      fill: '#ffffff', scale: clamp(psc, 0.5, 1.08), rot: rot * -0.6, maxW: 1420,
    });
  }
}

export function drawCutFX(lt, beat, calm = false) {
  if (calm) return;
  // white flash on beat entry and 1.5s sub-cut (2s pattern-interrupts)
  let a = 0;
  if (lt < 0.12) a = Math.max(a, (1 - lt / 0.12) * 0.55);
  if (lt >= 1.5 && lt < 1.62) a = Math.max(a, (1 - (lt - 1.5) / 0.12) * 0.42);
  if (a > 0.01) {
    ctx.save();
    ctx.fillStyle = `rgba(255,255,255,${a})`;
    ctx.fillRect(0, 0, DW, DH);
    ctx.restore();
  }
  if (lt >= 1.5 && lt < 1.5 + 0.42) {
    const k = 1 - (lt - 1.5) / 0.42;
    if (beat.visual === 'comic') {
      speedLines(960, 600, '#08090d', 34, 420, 1200, lt, 0.55 * k, 10, beat.id + 3);
    } else if (beat.visual === 'neon') {
      speedLines(960, 600, '#00f0ff', 26, 380, 1150, lt, 0.35 * k, 5, beat.id + 5);
    }
  }
}

export function drawVignette() {
  const g = ctx.createRadialGradient(960, 560, 420, 960, 560, 1180);
  g.addColorStop(0, 'rgba(0,0,0,0)');
  g.addColorStop(1, 'rgba(0,0,0,0.34)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, DW, DH);
}

// Cheap tilt-shift depth-of-field: blur top and bottom bands by downscale/upscale.
const tsCv = document.createElement('canvas');
tsCv.width = 160;
tsCv.height = 90;
const tsCtx = tsCv.getContext('2d');
export function applyTiltShift(strength = 1) {
  tsCtx.drawImage(canvas, 0, 0, W, H, 0, 0, tsCv.width, tsCv.height);
  const topH = H * 0.22;
  const botH = H * 0.24;
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalAlpha = 0.94 * strength;
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(tsCv, 0, 0, tsCv.width, tsCv.height * 0.24, 0, 0, W, topH);
  ctx.drawImage(tsCv, 0, tsCv.height * 0.76, tsCv.width, tsCv.height * 0.24, 0, H - botH, W, botH);
  ctx.restore();
}

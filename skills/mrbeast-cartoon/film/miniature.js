// Tilt-shift 3D miniature diorama engine — isometric procedural worlds.
import {
  ctx, clamp, lerp, seg, eo, back, TAU, rng, path, fillPoly, circle, ellipse, capsule,
  boldText, burst, confetti, speedLines, shade, rgba, INK, S,
} from './core.js';

const MPAL = {
  gold: { sky1: '#0b2444', sky2: '#2f6fa8', sky3: '#ffd17a', sun: '#ffd66b', top: '#3fa34d', side: '#1f5c2c', dirt: '#7a4a2b', accent: '#ffd21f', accent2: '#ff5a2b', water: '#25b7ff', track: '#d64a32', ink: '#0a1018' },
  cyan: { sky1: '#041c2c', sky2: '#0a5875', sky3: '#7fe9ff', sun: '#aef6ff', top: '#16b9cc', side: '#0b6f80', dirt: '#2a5566', accent: '#ffe600', accent2: '#ff3b6b', water: '#10c8ee', track: '#ff7a2f', ink: '#04121f' },
  blue: { sky1: '#091a3a', sky2: '#1b4f9c', sky3: '#ffb96b', sun: '#ffd37a', top: '#2c6fd6', side: '#15408a', dirt: '#3a2a1c', accent: '#ffcc2f', accent2: '#ff5a3c', water: '#1cc8ff', track: '#c87a3c', ink: '#06101f' },
  green: { sky1: '#0c2130', sky2: '#2a6d68', sky3: '#c8f08a', sun: '#e8ff9a', top: '#58b84f', side: '#2f7c38', dirt: '#5a3a22', accent: '#ffd21f', accent2: '#ff5a2b', water: '#2cc7ff', track: '#c97b3b', ink: '#08140f' },
};

let CAM = { ox: 960, oy: 620, sx: 58, sy: 32, sz: 64, zoom: 1, rot: 0, shx: 0, shy: 0 };
const OUT = 'rgba(6,10,16,0.9)';

function proj(x, y, z) {
  const c = Math.cos(CAM.rot), s = Math.sin(CAM.rot);
  const rx = x * c - y * s, ry = x * s + y * c;
  const u = CAM.zoom;
  return [
    CAM.ox + CAM.shx + (rx - ry) * CAM.sx * u,
    CAM.oy + CAM.shy + (rx + ry) * CAM.sy * u - z * CAM.sz * u,
  ];
}
function line3(x1, y1, x2, y2, z, col, lw = 3, alpha = 1) {
  const a = proj(x1, y1, z), b = proj(x2, y2, z);
  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.strokeStyle = col;
  ctx.lineWidth = lw;
  ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
  ctx.restore();
}
function poly3(pts, z, fill, stroke = null, lw = 2) {
  fillPoly(pts.map(([x, y]) => proj(x, y, z)), fill, stroke, lw);
}
function groundEllipse(x, y, z, r, fill, stroke = null, lw = 2) {
  const p = proj(x, y, z);
  const rx = r * CAM.sx * CAM.zoom * 1.414;
  const ry = r * CAM.sy * CAM.zoom * 1.414;
  ellipse(p[0], p[1], rx, ry, fill, stroke, lw);
}
function box(x, y, z, w, d, h, col, lw = 2.4) {
  const p = (dx, dy, dz) => proj(x + dx, y + dy, z + dz);
  const a = p(0, 0, 0), b = p(w, 0, 0), c = p(w, d, 0), dd = p(0, d, 0);
  const at = p(0, 0, h), bt = p(w, 0, h), ct = p(w, d, h), dt = p(0, d, h);
  // front-left face (y+d)
  fillPoly([dd, c, ct, dt], shade(col, 0.78), OUT, lw);
  // front-right face (x+w)
  fillPoly([c, b, bt, ct], shade(col, 0.6), OUT, lw);
  // top
  fillPoly([dt, ct, bt, at], shade(col, 1.1), OUT, lw);
  // top highlight edge
  ctx.strokeStyle = 'rgba(255,255,255,0.22)';
  ctx.lineWidth = lw * 0.8;
  ctx.beginPath(); ctx.moveTo(dt[0], dt[1]); ctx.lineTo(ct[0], ct[1]); ctx.stroke();
}
function cyl(x, y, z, r, h, col, lw = 2.2) {
  const pb = proj(x, y, z), pt = proj(x, y, z + h);
  const rx = r * CAM.sx * CAM.zoom * 1.414;
  const ry = r * CAM.sy * CAM.zoom * 1.414;
  // side
  ctx.beginPath();
  ctx.ellipse(pb[0], pb[1], rx, ry, 0, 0, Math.PI);
  ctx.lineTo(pt[0] - rx, pt[1]);
  ctx.ellipse(pt[0], pt[1], rx, ry, 0, Math.PI, 0, true);
  ctx.closePath();
  const g = ctx.createLinearGradient(pb[0] - rx, 0, pb[0] + rx, 0);
  g.addColorStop(0, shade(col, 0.55));
  g.addColorStop(0.45, shade(col, 0.95));
  g.addColorStop(1, shade(col, 0.62));
  ctx.fillStyle = g;
  ctx.fill();
  ctx.strokeStyle = OUT; ctx.lineWidth = lw; ctx.stroke();
  // top
  ellipse(pt[0], pt[1], rx, ry, shade(col, 1.12), OUT, lw);
  ctx.strokeStyle = 'rgba(255,255,255,0.35)';
  ctx.lineWidth = lw * 0.8;
  ctx.beginPath();
  ctx.ellipse(pt[0], pt[1] - 1, rx * 0.6, ry * 0.55, 0, Math.PI * 1.05, Math.PI * 1.85);
  ctx.stroke();
}
function sphere(x, y, z, r, col, lw = 2.4) {
  const p = proj(x, y, z);
  const rr = r * CAM.sx * CAM.zoom * 0.72;
  if (z > 0.2) {
    const g = proj(x, y, 0.01);
    ellipse(g[0], g[1], rr * 1.05, rr * 0.52, 'rgba(0,0,0,0.24)');
  }
  const gr = ctx.createRadialGradient(p[0] - rr * 0.35, p[1] - rr * 0.42, rr * 0.08, p[0], p[1], rr);
  gr.addColorStop(0, shade(col, 1.5));
  gr.addColorStop(0.55, col);
  gr.addColorStop(1, shade(col, 0.55));
  ctx.beginPath(); ctx.arc(p[0], p[1], rr, 0, TAU);
  ctx.fillStyle = gr; ctx.fill();
  ctx.strokeStyle = OUT; ctx.lineWidth = lw; ctx.stroke();
  return p;
}
function person(x, y, z, jersey, t, opts = {}) {
  const { phase = 0, pose = 'run', flip = false, skin = '#f4c89a', pants = '#1c2740' } = opts;
  const p = proj(x, y, z);
  const sc = CAM.zoom * (CAM.sx / 58) * 1.02;
  const g = proj(x, y, 0.01);
  ellipse(g[0], g[1] + 4 * sc, 22 * sc, 10 * sc, 'rgba(0,0,0,0.28)');
  ctx.save();
  ctx.translate(p[0], p[1]);
  ctx.scale(flip ? -sc : sc, sc);
  const sw = Math.sin(t * 11 + phase);
  const bob = pose === 'run' ? Math.abs(Math.sin(t * 11 + phase)) * -5 : pose === 'stuck' ? Math.sin(t * 7) * 2 : 0;
  const lw = 2.6;
  // legs
  const hipY = -25 + bob, footY = 0;
  if (pose === 'sit') {
    capsule(-5, hipY, -14, hipY + 12, 10, pants, OUT, lw);
    capsule(6, hipY, 16, hipY + 12, 10, pants, OUT, lw);
    capsule(-14, hipY + 12, -16, 0, 9, pants, OUT, lw);
    capsule(16, hipY + 12, 18, 0, 9, pants, OUT, lw);
  } else {
    capsule(-5, hipY, -8 + sw * 10, footY - Math.max(0, sw) * 6, 10, pants, OUT, lw);
    capsule(5, hipY, 8 - sw * 10, footY - Math.max(0, -sw) * 6, 10, pants, OUT, lw);
  }
  // torso
  capsule(0, -46 + bob, 0, -24 + bob, 21, jersey, OUT, lw);
  // jersey number stripe
  ctx.strokeStyle = 'rgba(255,255,255,0.75)';
  ctx.lineWidth = 3;
  ctx.beginPath(); ctx.moveTo(-7, -39 + bob); ctx.lineTo(7, -37 + bob); ctx.stroke();
  // arms
  const shY = -43 + bob;
  if (pose === 'stuck') {
    capsule(-9, shY, -30, shY - 4, 8, skin, OUT, lw);
    capsule(9, shY, 30, shY - 4, 8, skin, OUT, lw);
  } else if (pose === 'hang' || pose === 'cheer') {
    capsule(-9, shY, -13, shY - 26, 8, skin, OUT, lw);
    capsule(9, shY, 13, shY - 26, 8, skin, OUT, lw);
  } else {
    capsule(-9, shY, -15 - sw * 11, shY + 16, 8, skin, OUT, lw);
    capsule(9, shY, 15 + sw * 11, shY + 14, 8, skin, OUT, lw);
  }
  // head
  const hy = -61 + bob;
  circle(0, hy, 13.5, skin, OUT, lw);
  // cap / hair
  ctx.beginPath();
  ctx.arc(0, hy - 1, 13.5, Math.PI * 1.03, Math.PI * 1.98);
  ctx.lineTo(15, hy - 4);
  ctx.closePath();
  ctx.fillStyle = jersey;
  ctx.fill();
  ctx.strokeStyle = OUT; ctx.lineWidth = lw; ctx.stroke();
  // tiny sunglasses
  ctx.fillStyle = INK;
  ctx.fillRect(-9, hy - 2, 18, 4.5);
  ctx.restore();
}

function trophy(x, y, z, sc = 1) {
  const p = proj(x, y, z);
  const s = sc * CAM.zoom * (CAM.sx / 58);
  ctx.save();
  ctx.translate(p[0], p[1]);
  ctx.scale(s, s);
  // base
  fillPoly([[-42, 0], [42, 0], [32, -18], [-32, -18]], '#5a3416', OUT, 4);
  fillPoly([[-26, -18], [26, -18], [20, -34], [-20, -34]], '#ffd21f', OUT, 4);
  // handles
  ctx.strokeStyle = OUT; ctx.lineWidth = 18; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.arc(-46, -74, 30, Math.PI * 0.55, Math.PI * 1.5); ctx.stroke();
  ctx.beginPath(); ctx.arc(46, -74, 30, -Math.PI * 0.5, Math.PI * 0.45); ctx.stroke();
  ctx.strokeStyle = '#ffc400'; ctx.lineWidth = 10;
  ctx.beginPath(); ctx.arc(-46, -74, 30, Math.PI * 0.55, Math.PI * 1.5); ctx.stroke();
  ctx.beginPath(); ctx.arc(46, -74, 30, -Math.PI * 0.5, Math.PI * 0.45); ctx.stroke();
  // cup
  ctx.beginPath();
  ctx.moveTo(-46, -120);
  ctx.lineTo(46, -120);
  ctx.bezierCurveTo(44, -68, 24, -42, 0, -34);
  ctx.bezierCurveTo(-24, -42, -44, -68, -46, -120);
  ctx.closePath();
  const g = ctx.createLinearGradient(-46, 0, 46, 0);
  g.addColorStop(0, '#c98a00'); g.addColorStop(0.35, '#ffe86b'); g.addColorStop(0.55, '#fff7c2'); g.addColorStop(1, '#c98a00');
  ctx.fillStyle = g; ctx.fill();
  ctx.strokeStyle = OUT; ctx.lineWidth = 5; ctx.lineJoin = 'round'; ctx.stroke();
  // star
  boldText('$', 0, -84, 48, { fill: '#7a4a00', stroke: 'rgba(0,0,0,0.25)', strokeW: 2, shadow: false });
  ctx.restore();
}

function miniBg(pal, t, shot) {
  const g = ctx.createLinearGradient(0, 0, 0, 1080);
  g.addColorStop(0, pal.sky1);
  g.addColorStop(0.52, pal.sky2);
  g.addColorStop(0.78, pal.sky3);
  g.addColorStop(1, shade(pal.sky1, 0.8));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 1920, 1080);
  // sun glow
  const sg = ctx.createRadialGradient(1460, 250, 30, 1460, 250, 420);
  sg.addColorStop(0, rgba(pal.sun, 0.95));
  sg.addColorStop(0.28, rgba(pal.sun, 0.55));
  sg.addColorStop(1, rgba(pal.sun, 0));
  ctx.fillStyle = sg;
  ctx.fillRect(0, 0, 1920, 1080);
  // soft clouds / bokeh
  const R = rng(77);
  for (let i = 0; i < 9; i++) {
    const x = ((R() * 2400 + t * 14 * (0.4 + R())) % 2300) - 140;
    const y = 90 + R() * 360;
    const r = 50 + R() * 110;
    ctx.fillStyle = `rgba(255,255,255,${0.05 + R() * 0.08})`;
    ctx.beginPath(); ctx.ellipse(x, y, r * 1.9, r * 0.62, 0, 0, TAU); ctx.fill();
  }
  // distant hills / skyline
  const hill = ctx.createLinearGradient(0, 600, 0, 800);
  hill.addColorStop(0, shade(pal.sky2, 0.7));
  hill.addColorStop(1, shade(pal.sky1, 0.7));
  ctx.fillStyle = hill;
  ctx.beginPath();
  ctx.moveTo(0, 820);
  for (let x = 0; x <= 1920; x += 120) {
    ctx.lineTo(x, 700 + Math.sin(x * 0.004 + 1.2) * 60 + Math.sin(x * 0.011) * 24);
  }
  ctx.lineTo(1920, 1080); ctx.lineTo(0, 1080); ctx.closePath(); ctx.fill();
  // floating miniature shadow below platform
  const bg = ctx.createRadialGradient(960, 900, 60, 960, 900, 720);
  bg.addColorStop(0, 'rgba(0,0,0,0.35)');
  bg.addColorStop(1, 'rgba(0,0,0,0)');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 620, 1920, 460);
}

function platform(w, d, topCol, pal, gridCol = 'rgba(255,255,255,0.14)') {
  box(-w / 2, -d / 2, -0.72, w, d, 0.72, topCol, 3);
  // side strata line
  const a = proj(-w / 2, d / 2, -0.38), b = proj(w / 2, d / 2, -0.38), c = proj(w / 2, -d / 2, -0.38);
  ctx.strokeStyle = 'rgba(0,0,0,0.25)'; ctx.lineWidth = 3;
  ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.lineTo(c[0], c[1]); ctx.stroke();
  if (gridCol) {
    for (let x = Math.ceil(-w / 2); x <= w / 2; x++) line3(x, -d / 2, x, d / 2, 0.01, gridCol, 2);
    for (let y = Math.ceil(-d / 2); y <= d / 2; y++) line3(-w / 2, y, w / 2, y, 0.01, gridCol, 2);
  }
}

function tree(x, y, s = 1, t = 0) {
  box(x - 0.09 * s, y - 0.09 * s, 0, 0.18 * s, 0.18 * s, 0.8 * s, '#7a4a2b', 2);
  sphere(x, y, 1.15 * s, 0.48 * s, '#2f9a46', 2);
  sphere(x - 0.2 * s, y + 0.1 * s, 1.5 * s, 0.38 * s, '#46b85c', 2);
  sphere(x + 0.25 * s, y - 0.15 * s, 1.35 * s, 0.34 * s, '#3aa850', 2);
}

function cashBox(x, y, z, w = 0.9, d = 0.55, h = 0.45, col = '#19b85a') {
  box(x, y, z, w, d, h, col, 2);
  // white band
  const p1 = proj(x + w * 0.42, y + d, z + h * 0.1), p2 = proj(x + w * 0.58, y + d, z + h * 0.1);
  const p3 = proj(x + w * 0.58, y + d, z + h * 0.95), p4 = proj(x + w * 0.42, y + d, z + h * 0.95);
  fillPoly([p1, p2, p3, p4], 'rgba(255,255,255,0.8)');
  const pt = proj(x + w / 2, y + d / 2, z + h + 0.01);
  boldText('$', pt[0], pt[1] - 2, 26 * CAM.zoom, { fill: '#ffe600', stroke: INK, strokeW: 3, shadow: false });
}

function coinStack(x, y, n, r = 0.3) {
  for (let i = 0; i < n; i++) {
    cyl(x, y, i * 0.12, r * (1 - i * 0.03), 0.1, '#ffcc2f', 1.8);
  }
}

function crowdRow(x0, y0, dx, count, z, pal, t) {
  for (let i = 0; i < count; i++) {
    const x = x0 + i * dx;
    const bob = Math.sin(t * 8 + i * 1.7) * 0.07;
    sphere(x, y0, z + bob, 0.17, i % 3 === 0 ? pal.accent : i % 3 === 1 ? '#ffffff' : pal.accent2, 1.4);
  }
}

// ─────────────────────────────────────────────────────────────── scenes
function sceneStadium(pal, beat, lt, st, shot, t) {
  platform(10, 10, pal.top, pal);
  // field markings
  line3(-4.2, -4.2, 4.2, -4.2, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(4.2, -4.2, 4.2, 4.2, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(4.2, 4.2, -4.2, 4.2, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(-4.2, 4.2, -4.2, -4.2, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(0, -4.2, 0, 4.2, 0.02, 'rgba(255,255,255,0.55)', 3);
  groundEllipse(0, 0, 0.02, 1.5, null, 'rgba(255,255,255,0.55)', 3);
  // stands on back and sides
  box(-4.8, -5.2, 0, 9.6, 1.1, 1.4, '#36456e', 2.5);
  box(-5.2, -4.2, 0, 1.1, 8.4, 1.1, '#2d3a5e', 2.5);
  box(4.1, -4.2, 0, 1.1, 8.4, 1.1, '#2d3a5e', 2.5);
  crowdRow(-4.0, -4.5, 0.8, 10, 1.6, pal, t);
  // floodlights
  for (const [fx, fy] of [[-4.5, -4.5], [4.5, -4.5], [-4.5, 4.5], [4.5, 4.5]]) {
    cyl(fx, fy, 0, 0.12, 3.1, '#8a93a8', 2);
    box(fx - 0.5, fy - 0.15, 3.1, 1.0, 0.4, 0.55, pal.accent, 2.2);
    const g = proj(fx, fy, 3.5);
    const rg = ctx.createRadialGradient(g[0], g[1], 4, g[0], g[1], 110);
    rg.addColorStop(0, 'rgba(255,240,170,0.55)');
    rg.addColorStop(1, 'rgba(255,240,170,0)');
    ctx.fillStyle = rg;
    ctx.fillRect(g[0] - 120, g[1] - 120, 240, 240);
  }
  // goals
  for (const gx of [-4.9, 4.65]) {
    box(gx, -1.1, 0, 0.12, 0.12, 1.1, '#ffffff', 1.6);
    box(gx, 1.0, 0, 0.12, 0.12, 1.1, '#ffffff', 1.6);
    box(gx, -1.1, 1.0, 0.12, 2.2, 0.1, '#ffffff', 1.6);
  }
  // podium + trophy + briefcase
  box(-2.6, -2.1, 0, 1.5, 1.5, 0.45, '#3d4b78', 2.2);
  trophy(-1.85, -1.35, 0.45, 1.0);
  cashBox(1.9, 1.1, 0, 1.1, 0.65, 0.55, '#1aae56');
  coinStack(2.9, -1.6, 4);
  // running tiny players
  for (let i = 0; i < 8; i++) {
    const a = t * 1.5 + i * TAU / 8;
    const r = 3.1;
    person(Math.cos(a) * r, Math.sin(a) * r, 0.02, i % 2 ? '#2e7bff' : '#ff3b3b', t, { phase: i * 1.3 });
  }
  tree(-4.1, 1.8, 0.75, t);
  tree(4.1, 2.2, 0.7, t);
  // referee hero
  person(0.2, 2.4, 0.02, '#ffe600', t, { phase: 0.7, pose: /TAG|COMPLETE|RECAP|SECRET|CASH/.test(beat.callout) ? 'cheer' : 'run' });
  if (/CASH|FINISH|NO WAY|GLITTER|REMATCH|RECAP|COMPLETE|TAG|SECRET|CONFETTI/.test(beat.callout)) {
    confetti(lt, 60, [pal.accent, pal.accent2, '#ffffff', '#19d05a', '#1c7dff'], beat.id + 5, { size: 20 });
  }
}

function sceneTrack(pal, beat, lt, st, shot, t) {
  platform(10, 8, pal.track, pal, 'rgba(255,255,255,0.08)');
  for (const y of [-3.5, -2.5, -1.5, -0.5, 0.5, 1.5, 2.5, 3.5]) {
    line3(-4.8, y, 4.8, y, 0.02, 'rgba(255,255,255,0.6)', 3);
  }
  line3(-4.3, -3.7, -4.3, 3.7, 0.02, '#ffffff', 6);
  line3(4.1, -3.7, 4.1, 3.7, 0.02, '#ffffff', 6);
  // finish arch
  box(4.25, -3.7, 0, 0.28, 0.28, 3.1, '#f3f5ff', 2);
  box(4.25, 3.4, 0, 0.28, 0.28, 3.1, '#f3f5ff', 2);
  for (let i = 0; i < 8; i++) {
    box(4.25, -3.6 + i * 0.88, 2.75, 0.26, 0.86, 0.36, i % 2 ? '#111622' : '#ffe600', 1.6);
  }
  // hurdles
  for (const hx of [-2.5, -1.0, 0.8, 2.5]) {
    for (const hy of [-2, 0, 2]) {
      box(hx - 0.08, hy - 0.6, 0, 0.16, 0.12, 0.95, '#ffffff', 1.4);
      box(hx - 0.08, hy + 0.48, 0, 0.16, 0.12, 0.95, '#ffffff', 1.4);
      box(hx - 0.1, hy - 0.62, 0.85, 0.2, 1.22, 0.16, pal.accent2, 1.4);
    }
  }
  // glue puddles near start
  groundEllipse(-3.2, 1.4, 0.03, 0.85, 'rgba(255,230,0,0.85)', 'rgba(180,140,0,0.9)', 3);
  groundEllipse(-3.8, -0.9, 0.03, 0.6, 'rgba(255,230,0,0.8)', 'rgba(180,140,0,0.9)', 3);
  // swinging foam arm
  const ang = Math.sin(t * 5) * 1.1;
  cyl(1.7, -3.1, 0, 0.14, 2.4, '#aab2c8', 2);
  const a1 = proj(1.7, -3.1, 2.35);
  const a2 = proj(1.7 + Math.cos(ang) * 2.3, -3.1 + Math.sin(ang) * 1.3, 2.35);
  ctx.lineCap = 'round';
  ctx.strokeStyle = OUT; ctx.lineWidth = 40 * CAM.zoom; ctx.beginPath(); ctx.moveTo(a1[0], a1[1]); ctx.lineTo(a2[0], a2[1]); ctx.stroke();
  ctx.strokeStyle = '#ff7a2f'; ctx.lineWidth = 32 * CAM.zoom; ctx.beginPath(); ctx.moveTo(a1[0], a1[1]); ctx.lineTo(a2[0], a2[1]); ctx.stroke();
  ctx.fillStyle = '#ffffff';
  const am = [(a1[0] + a2[0]) / 2, (a1[1] + a2[1]) / 2];
  ctx.beginPath(); ctx.arc(am[0], am[1], 16 * CAM.zoom, 0, TAU); ctx.fill();
  // runners / robots
  const robots = /ROBOT|BEEP|LAP|SMOKE|PLAN|OVERLOAD/.test(beat.callout) || (beat.id >= 72 && beat.id <= 79);
  const prog = clamp(lt / 3.0);
  if (robots) {
    for (let i = 0; i < 2; i++) {
      const rx = -3.4 + prog * 6.3 - i * 0.55, ry = -1.4 + i * 2.4;
      box(rx - 0.3, ry - 0.28, 0.25, 0.6, 0.56, 0.85, i ? '#8f9bb3' : '#b8c2d6', 2);
      box(rx - 0.22, ry - 0.2, 1.1, 0.44, 0.4, 0.42, i ? '#8f9bb3' : '#b8c2d6', 2);
      sphere(rx, ry, 1.34, 0.12, '#ff3b3b', 1.5);
      sphere(rx - 0.22, ry, 1.22, 0.07, '#ffe600', 1.2);
      // smoke puffs
      if (/SMOKE|BEEP|OVERLOAD|LAP|PLAN/.test(beat.callout) || beat.id >= 72) {
        for (let k = 0; k < 3; k++) {
          const f = (t * 1.6 + k * 0.33) % 1;
          sphere(rx - 0.6 - f * 0.8, ry, 1.15 + f * 0.9, 0.16 + f * 0.16, `rgba(240,245,255,${0.8 * (1 - f)})`, 0);
        }
      }
      if (beat.id === 79 || /BEEP/.test(beat.callout)) {
        // tumble in haystack
        box(rx + 1.0, 2.6, 0, 1.2, 1.0, 0.6, '#f2c84b', 2);
      }
    }
  } else {
    const px = -3.2 + clamp((lt + (shot ? 0.7 : 0)) / 3.0) * 6.2;
    person(px, -1.1, 0.02, '#2e7bff', t, { phase: 0.4 });
    const hx = -3.8 + clamp(lt / 3.0) * 2.4;
    person(hx, 1.5, 0.02, '#ff3b3b', t, { phase: 1.2 });
    // glue pull
    groundEllipse(hx, 1.5, 0.04, 0.55, 'rgba(255,230,0,0.55)');
  }
  tree(-4.4, -3.3, 0.8, t);
  tree(4.3, 3.1, 0.75, t);
  // big sign
  box(-4.4, 2.6, 0, 0.18, 0.18, 1.8, '#ffffff', 2);
  const sp = proj(-4.3, 2.7, 2.0);
  boldText(robots ? '2 LAPS' : '40M', sp[0], sp[1], 48 * CAM.zoom, { fill: pal.accent, strokeW: 8, rot: -0.08 });
  if (/STUCK|WRONG|GLUE/.test(beat.callout)) {
    burst(proj(-3.2, 1.6, 1.4)[0], proj(-3.2, 1.6, 1.4)[1], 90, 55, 10, pal.accent, INK, t, 5);
  }
}

function sceneHoops(pal, beat, lt, st, shot, t) {
  platform(9, 7, '#c98a4b', pal, 'rgba(255,255,255,0.09)');
  // court lines
  line3(-3.8, -2.8, 3.8, -2.8, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(3.8, -2.8, 3.8, 2.8, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(3.8, 2.8, -3.8, 2.8, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(-3.8, 2.8, -3.8, -2.8, 0.02, 'rgba(255,255,255,0.7)', 4);
  line3(0, -2.8, 0, 2.8, 0.02, 'rgba(255,255,255,0.55)', 3);
  groundEllipse(0, 0, 0.02, 1.2, null, 'rgba(255,255,255,0.55)', 3);
  // hoop pole + backboard + rim + net
  cyl(2.9, -1.2, 0, 0.16, 3.4, '#2b3550', 2.2);
  box(2.55, -0.95, 2.6, 0.22, 1.7, 1.15, '#f8f8ff', 2.2);
  const rim = proj(2.25, 0.0, 2.55);
  ctx.strokeStyle = '#ff5a1f'; ctx.lineWidth = 8; ctx.beginPath(); ctx.ellipse(rim[0], rim[1], 58, 30, 0, 0, TAU); ctx.stroke();
  ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 2;
  for (let i = 0; i < 7; i++) {
    const x1 = rim[0] - 52 + i * 17;
    ctx.beginPath(); ctx.moveTo(x1, rim[1] + 4); ctx.lineTo(rim[0] - 32 + i * 10, rim[1] + 78); ctx.stroke();
  }
  // laser cage around shooter
  const lc = proj(-1.3, 1.0, 0);
  for (let i = 0; i < 8; i++) {
    const a = i * TAU / 8;
    const bx = lc[0] + Math.cos(a) * 110;
    const by = lc[1] + Math.sin(a) * 45;
    for (const [w, al] of [[14, 0.2], [4, 0.95]]) {
      ctx.strokeStyle = `rgba(255,43,74,${al})`;
      ctx.lineWidth = w;
      ctx.beginPath(); ctx.moveTo(bx, by); ctx.lineTo(bx, by - 210); ctx.stroke();
    }
  }
  // wrecking ball
  cyl(-0.4, -2.2, 0, 0.12, 3.4, '#8a93a8', 2);
  cyl(-0.4, 2.2, 0, 0.12, 3.4, '#8a93a8', 2);
  box(-0.5, -2.3, 3.3, 0.2, 4.6, 0.2, '#8a93a8', 2);
  const sw = Math.sin(t * 3.6) * 1.1;
  const top = proj(-0.4, 0, 3.3);
  const ball = proj(-0.4 + sw * 1.2, 0, 2.2);
  ctx.strokeStyle = '#3a2a1a'; ctx.lineWidth = 4; ctx.beginPath(); ctx.moveTo(top[0], top[1]); ctx.lineTo(ball[0], ball[1]); ctx.stroke();
  sphere(-0.4 + sw * 1.2, 0, 2.2, 0.48, '#5a6378', 2.4);
  // giant basketball
  const bx = lerp(-1.2, 2.25, seg(lt, 0.1, 1.6));
  const bz = 1.1 + Math.abs(Math.sin(t * 4.2)) * 1.9;
  const bp = sphere(bx, 0.3, shot ? Math.min(bz, 2.9) : bz, 0.55, '#ff7a1f', 2.6);
  // ball seams
  ctx.strokeStyle = 'rgba(20,10,5,0.65)'; ctx.lineWidth = 3;
  ctx.beginPath(); ctx.ellipse(bp[0], bp[1], 34, 16, 0.4, 0, Math.PI); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(bp[0] - 34, bp[1]); ctx.quadraticCurveTo(bp[0], bp[1] + 16, bp[0] + 34, bp[1]); ctx.stroke();
  // shooter + blindfolded pro
  person(-1.3, 1.35, 0.02, '#ff3b3b', t, { phase: 0.6 });
  person(-1.3, 0.65, 0.02, '#2e7bff', t, { phase: 1.4 });
  // blindfold band on pro (approx head pos)
  const hp = proj(-1.3, 0.65, 1.02);
  ctx.fillStyle = '#ffffff'; ctx.strokeStyle = OUT; ctx.lineWidth = 2;
  ctx.save(); ctx.translate(hp[0], hp[1]); ctx.rotate(-0.1);
  ctx.fillRect(-22 * CAM.zoom, -6, 44 * CAM.zoom, 13 * CAM.zoom);
  ctx.strokeRect(-22 * CAM.zoom, -6, 44 * CAM.zoom, 13 * CAM.zoom);
  ctx.restore();
  // scoreboard
  box(-1.6, -3.1, 2.2, 3.2, 0.25, 1.25, '#10182c', 2.4);
  const sbd = proj(0, -2.7, 2.82);
  boldText(beat.id >= 19 ? '1 - 1' : '1 - 0', sbd[0], sbd[1], 48 * CAM.zoom, { fill: '#ffe600', strokeW: 6 });
  if (/SWISH|NET|KIDDING/.test(beat.callout)) {
    burst(rim[0], rim[1], 100, 62, 10, '#ffe600', INK, t, 6);
    confetti(lt, 26, ['#ffe600', '#ff7a1f', '#ffffff'], beat.id + 11, { size: 16 });
  }
}

function sceneVault(pal, beat, lt, st, shot, t) {
  platform(9, 9, '#3c3560', pal, 'rgba(255,214,90,0.14)');
  // back wall
  box(-4.2, -4.4, 0, 8.4, 0.5, 3.4, '#2a2448', 2.4);
  // giant round vault door on wall
  const vc = proj(0, -3.9, 2.1);
  const vr = 2.0 * CAM.sx * CAM.zoom;
  const open = (shot === 1 || /CASH|RAIN|GOTCHA|FLOOR|RISING|REAL|SHARE/.test(beat.callout)) ? 1 : 0;
  const glow = ctx.createRadialGradient(vc[0], vc[1], 10, vc[0], vc[1], vr * 2.1);
  glow.addColorStop(0, `rgba(255,220,80,${0.55 + 0.25 * Math.sin(t * 5) + open * 0.2})`);
  glow.addColorStop(1, 'rgba(255,220,80,0)');
  ctx.fillStyle = glow; ctx.fillRect(vc[0] - vr * 2.3, vc[1] - vr * 2.3, vr * 4.6, vr * 4.6);
  circle(vc[0], vc[1], vr, '#5d6788', OUT, 6);
  circle(vc[0], vc[1], vr * 0.84, open ? '#ffdf4f' : '#aab3cc', OUT, 5);
  if (!open) {
    ctx.strokeStyle = '#3a4258'; ctx.lineWidth = 10;
    for (let i = 0; i < 6; i++) {
      const a = i * TAU / 6 + 0.3;
      ctx.beginPath(); ctx.moveTo(vc[0] + Math.cos(a) * 22, vc[1] + Math.sin(a) * 22);
      ctx.lineTo(vc[0] + Math.cos(a) * vr * 0.68, vc[1] + Math.sin(a) * vr * 0.68); ctx.stroke();
    }
    circle(vc[0], vc[1], 28, '#ffd21f', OUT, 4);
  } else {
    burst(vc[0], vc[1], vr * 0.92, vr * 0.5, 14, '#fff3a8', '#ffb000', t * 0.8, 4);
    boldText('$', vc[0], vc[1] + 4, vr * 0.95, { fill: '#ffb000', stroke: '#5a2b00', strokeW: 8 });
  }
  // gold sign on pedestal
  box(-3.1, 0.6, 0, 0.9, 0.9, 0.9, '#ffd21f', 2.4);
  const sp = proj(-2.65, 1.05, 1.85);
  boldText('$', sp[0], sp[1], 130 * CAM.zoom, { fill: '#ffe600', strokeW: 12, rot: -0.08 });
  // cash stacks & coin stacks
  for (let i = 0; i < 5; i++) {
    cashBox(-2.0 + i * 0.95, 2.2 + (i % 2) * 0.5, 0, 0.85, 0.5, 0.38, i % 2 ? '#1aae56' : '#15934a');
  }
  coinStack(2.6, 1.9, 5, 0.34);
  coinStack(3.2, 0.8, 3, 0.3);
  coinStack(-1.0, -0.4, 4, 0.28);
  // lasers
  for (let i = 0; i < 3; i++) {
    const z = 0.7 + i * 0.6 + Math.sin(t * 4 + i) * 0.12;
    const y = -2.0 + i * 1.0;
    for (const [w, al] of [[16, 0.18], [4, 0.9]]) {
      ctx.strokeStyle = `rgba(255,43,74,${al})`; ctx.lineWidth = w;
      const a = proj(-3.8, y, z), b = proj(3.8, y, z);
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    }
  }
  // characters
  person(-1.5, 0.3, 0.02, '#ff3b3b', t, { phase: 0.5 });
  person(1.2, 1.4, 0.02, '#2e7bff', t, { phase: 1.4, pose: /GOTCHA|NO WAY|STUCK/.test(beat.callout) ? 'stuck' : 'run' });
  tree(-4.1, 2.6, 0.75, t);
  if (/CASH|RAIN|FLOOR|GOTCHA|RISING|SHARE|WHAT A DAY/.test(beat.callout) || (beat.id >= 82 && beat.id <= 83)) {
    confetti(lt, 80, ['#19d05a', '#ffe600', '#ffffff', '#b6ff5c'], beat.id + 3, { size: 22, fall: 1200 });
    // rising giant cash mountain
    for (let i = 0; i < 6; i++) {
      const h = 0.3 + ((Math.sin(t * 1.5 + i) + 1) * 0.35);
      box(-1.2 + i * 0.42, 0.2 + (i % 2) * 0.35, 0, 0.36, 0.3, h, i % 2 ? '#1aae56' : '#ffe600', 1.8);
    }
  }
}

function sceneMaze(pal, beat, lt, st, shot, t) {
  platform(10, 10, pal.top, pal);
  // hedge walls
  const walls = [
    [-4.4, -4.4, 8.8, 0.55], [-4.4, 3.85, 8.8, 0.55], [-4.4, -4.4, 0.55, 8.8], [3.85, -4.4, 0.55, 8.8],
    [-3.0, -3.0, 0.55, 4.2], [0.2, -3.8, 4.6, 0.55], [2.8, -3.0, 0.55, 3.2],
    [-2.6, 1.8, 4.4, 0.55], [1.6, 1.6, 0.55, 2.6], [2.7, 1.6, 2.5, 0.55], [-3.0, -0.5, 2.4, 0.55],
    [-0.9, 3.2, 0.55, 1.2], [-4.4, 0.9, 1.6, 0.55],
  ];
  for (const [x, y, w, d] of walls) {
    box(x, y, 0, w, d, 1.55, '#2f9a46', 2.2);
    // leafy top bumps
    if (w > d) {
      for (let k = 0; k < Math.floor(w / 0.7); k++) sphere(x + 0.35 + k * 0.7, y + d / 2, 1.68, 0.25, k % 2 ? '#46b85c' : '#37a64e', 1.4);
    } else {
      for (let k = 0; k < Math.floor(d / 0.7); k++) sphere(x + w / 2, y + 0.35 + k * 0.7, 1.68, 0.25, k % 2 ? '#46b85c' : '#37a64e', 1.4);
    }
  }
  // center clearing with golden key + button
  box(-0.9, -0.9, 0, 1.8, 1.8, 0.35, '#e8c34a', 2.4);
  const kp = proj(0, 0, 1.35);
  const ksc = CAM.zoom * Math.abs(Math.cos(t * 2.5)) * 0.6 + 0.6;
  ctx.save(); ctx.translate(kp[0], kp[1]); ctx.scale(ksc, 0.75);
  circle(-40, 0, 36, '#ffd21f', OUT, 7);
  circle(-40, 0, 16, '#3c3560', OUT, 5);
  capsule(0, 0, 90, 0, 22, '#ffd21f', OUT, 6);
  capsule(72, 0, 72, 36, 18, '#ffd21f', OUT, 5);
  capsule(92, 0, 92, 30, 16, '#ffd21f', OUT, 5);
  ctx.restore();
  cyl(0.75, 0.75, 0, 0.22, 0.28, '#ff3b3b', 2);
  // glue pools
  groundEllipse(0.7, -2.2, 0.04, 0.8, 'rgba(255,230,0,0.85)', 'rgba(170,130,0,0.9)', 3);
  groundEllipse(2.9, -2.0, 0.04, 0.65, 'rgba(255,230,0,0.8)', 'rgba(170,130,0,0.9)', 3);
  // pro stuck in glue
  person(0.9, -2.2, 0.05, '#2e7bff', t, { phase: 0.4, pose: 'stuck' });
  // hero tiptoeing along secret path
  const hp = clamp(lt / 3.0);
  person(-3.6 + hp * 2.4, 2.7 - hp * 1.2, 0.04, '#ff3b3b', t, { phase: 1.2, pose: 'run' });
  tree(-4.3, -4.2, 0.7, t);
  tree(4.3, 4.3, 0.8, t);
  tree(-4.2, 4.2, 0.75, t);
  if (/SECRET|KEY|BUTTON|GOLDEN/.test(beat.callout)) {
    const g = proj(0, 0, 1.2);
    for (let r = 0; r < 3; r++) {
      const rad = 60 + ((t * 80 + r * 30) % 90);
      ctx.strokeStyle = `rgba(255,230,0,${0.5 * (1 - (rad - 60) / 90)})`;
      ctx.lineWidth = 5;
      ctx.beginPath(); ctx.ellipse(g[0], g[1], rad, rad * 0.55, 0, 0, TAU); ctx.stroke();
    }
    confetti(lt, 24, ['#ffe600', '#ffffff', '#19d05a'], beat.id + 9, { size: 14 });
  }
}

function sceneBalance(pal, beat, lt, st, shot, t) {
  platform(10, 8, pal.water, pal, 'rgba(255,255,255,0.1)');
  // foam bubbles + shark fins circling
  const R = rng(31);
  for (let i = 0; i < 26; i++) {
    const bx = -4.6 + R() * 9.2, by = -3.5 + R() * 7;
    const p = proj(bx, by, 0.03);
    ctx.strokeStyle = 'rgba(255,255,255,0.35)'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.ellipse(p[0], p[1], 12 + R() * 18, 6 + R() * 6, 0, 0, TAU); ctx.stroke();
  }
  for (let i = 0; i < 6; i++) {
    const a = t * 1.1 + i * TAU / 6;
    const fx = Math.cos(a) * 3.6, fy = Math.sin(a) * 2.8;
    const p = proj(fx, fy, 0.25);
    fillPoly([[p[0] - 16, p[1] + 6], [p[0], p[1] - 26], [p[0] + 16, p[1] + 6]], '#2b3d63', OUT, 2.5);
  }
  // pillars + beam
  for (const px of [-4.2, 4.2]) {
    box(px - 0.25, -0.25, 0, 0.5, 0.5, 2.1, '#5d6788', 2.2);
  }
  box(-4.4, -0.22, 2.1, 8.8, 0.44, 0.34, '#ffd21f', 2.4);
  line3(-4.3, 0.24, 4.3, 0.24, 2.25, 'rgba(0,240,255,0.85)', 3);
  // center post + spinning foam arm
  box(-0.25, -0.25, 0, 0.5, 0.5, 2.7, '#3a4568', 2.2);
  const dir = /BACKWARDS|SPIN/.test(beat.callout) && beat.id >= 37 ? -1 : 1;
  const ang = t * 3.2 * dir + (beat.id % 2) * 0.8;
  const c1 = proj(0, 0, 2.65);
  const pEnd = proj(Math.cos(ang) * 2.5, Math.sin(ang) * 2.5, 2.65);
  ctx.lineCap = 'round';
  ctx.strokeStyle = OUT; ctx.lineWidth = 36 * CAM.zoom; ctx.beginPath(); ctx.moveTo(c1[0], c1[1]); ctx.lineTo(pEnd[0], pEnd[1]); ctx.stroke();
  ctx.strokeStyle = '#ff7a2f'; ctx.lineWidth = 28 * CAM.zoom; ctx.beginPath(); ctx.moveTo(c1[0], c1[1]); ctx.lineTo(pEnd[0], pEnd[1]); ctx.stroke();
  const pm = [(c1[0] + pEnd[0]) / 2, (c1[1] + pEnd[1]) / 2];
  ctx.fillStyle = '#ffffff'; ctx.beginPath(); ctx.arc(pm[0], pm[1], 16 * CAM.zoom, 0, TAU); ctx.fill();
  sphere(Math.cos(ang) * 2.5, Math.sin(ang) * 2.5, 2.65, 0.34, '#f2f5ff', 2);
  // pro balancing, hero hanging / falling
  const wob = Math.sin(t * 4) * 0.35;
  person(0.9 + wob * 0.4, 0, 2.5, '#2e7bff', t, { phase: 0.4 });
  if (beat.id === 37 || /SPLASH/.test(beat.callout)) {
    sphere(2.6, 1.4, 0.3, 0.55, '#2e7bff', 2);
    for (let k = 0; k < 4; k++) {
      const rr = 30 + ((t * 70 + k * 24) % 90);
      ctx.strokeStyle = `rgba(255,255,255,${0.5 * (1 - rr / 120)})`; ctx.lineWidth = 4;
      const pp = proj(2.6, 1.4, 0.1);
      ctx.beginPath(); ctx.ellipse(pp[0], pp[1], rr, rr * 0.4, 0, 0, TAU); ctx.stroke();
    }
  } else if (/ONE HAND|ONE-HAND/.test(beat.callout) || beat.id === 36) {
    person(-1.7, 0, 1.35, '#ff3b3b', t, { phase: 1.2, pose: 'hang' });
  } else {
    person(-1.7, 0, 0.15, '#ff3b3b', t, { phase: 1.2, pose: 'run' });
  }
  tree(-4.2, 3.2, 0.7, t);
  tree(4.2, -3.0, 0.7, t);
  if (/TIE|CROWD|INSANE/.test(beat.callout)) {
    confetti(lt, 40, [pal.accent, pal.accent2, '#ffffff', '#00f0ff'], beat.id + 4, { size: 16 });
  }
}

function sceneMountain(pal, beat, lt, st, shot, t) {
  platform(9, 8, '#5d8d4e', pal);
  // stepped rock tower
  const steps = [
    [-2.1, -1.5, 4.2, 3.0, 1.15, '#7c8396'],
    [-1.6, -1.1, 3.2, 2.2, 1.15, '#8d95aa'],
    [-1.15, -0.75, 2.3, 1.5, 1.15, '#9aa2b8'],
    [-0.7, -0.4, 1.4, 0.9, 1.0, '#ffd21f'],
  ];
  let z = 0;
  for (const [x, y, w, d, h, col] of steps) {
    box(x, y, z, w, d, h, col, 2.4);
    z += h;
  }
  // climbing holds
  const R = rng(52);
  for (let i = 0; i < 22; i++) {
    const hx = -1.9 + R() * 3.8;
    const hz = 0.3 + R() * 3.2;
    const hy = -1.5 + ((hx + 2.1) / 4.2) * 3.6;
    const p = proj(hx, hy + 0.05, hz);
    circle(p[0], p[1], 7 * CAM.zoom, ['#ff3b3b', '#ffe600', '#2e7bff', '#19d05a'][i % 4], OUT, 2);
  }
  // rope
  line3(1.9, 0.8, 1.9, 0.8, 4.4, '#f0e0b0', 5);
  const topRope = proj(1.9, 0.8, 4.4), botRope = proj(1.9, 0.8, 0.1);
  ctx.strokeStyle = '#d8c084'; ctx.lineWidth = 6;
  ctx.beginPath(); ctx.moveTo(topRope[0], topRope[1]); ctx.lineTo(botRope[0], botRope[1]); ctx.stroke();
  // fake bell on top
  sphere(-0.05, 0.05, 5.15, 0.45, '#ffd21f', 2.5);
  const bp = proj(-0.05, 0.05, 5.6);
  boldText('?', bp[0] + 42, bp[1] - 6, 60 * CAM.zoom, { fill: '#ff3b3b', strokeW: 7, rot: 0.2 });
  // real golden safe at bottom
  box(2.0, 1.0, 0, 1.9, 1.7, 1.7, '#e2a72e', 2.4);
  const dial = proj(2.95, 2.7, 0.95);
  circle(dial[0], dial[1], 26 * CAM.zoom, '#8d95aa', OUT, 4);
  circle(dial[0], dial[1], 12 * CAM.zoom, '#2b3248', OUT, 3);
  boldText('!', proj(3.4, 1.8, 1.95)[0], proj(3.4, 1.8, 1.95)[1], 64 * CAM.zoom, { fill: '#ff3b3b', strokeW: 7 });
  // climbers
  person(-0.5, -0.1, 4.0, '#2e7bff', t, { phase: 0.5, pose: 'cheer' });
  const slide = /ROPE|SLIDE|REAL|FAKE|SAFE|BELL|LOCK|RING|PLOT/.test(beat.callout) ? clamp(lt / 2.2) : 0.2;
  person(1.9, 0.85, lerp(3.8, 0.1, slide), '#ff3b3b', t, { phase: 1.1, pose: 'cheer' });
  // falling foam rocks
  for (let i = 0; i < 5; i++) {
    const f = (t * 0.55 + i * 0.37) % 1;
    sphere(-1.5 + i * 0.65, -0.6 + (i % 2) * 0.6, lerp(4.6, 0.15, f), 0.28, i % 2 ? '#eef2ff' : '#c9d2e6', 1.8);
  }
  tree(-3.9, 2.9, 0.8, t);
  tree(4.0, -2.6, 0.75, t);
  if (/SMASH|RING|BELL/.test(beat.callout) && beat.id === 49) {
    burst(960, 620, 140, 80, 14, '#ffe600', INK, t * 2, 6);
  }
}

function sceneDome(pal, beat, lt, st, shot, t) {
  platform(9, 9, pal.top, pal);
  // glass dome wireframe
  const baseC = proj(0, 0, 0);
  const rx = 3.9 * CAM.sx * CAM.zoom * 1.1, ry = 3.9 * CAM.sy * CAM.zoom * 1.1;
  const top = proj(0, 0, 4.3);
  const glass = ctx.createLinearGradient(0, top[1], 0, baseC[1]);
  glass.addColorStop(0, 'rgba(170,240,255,0.22)');
  glass.addColorStop(1, 'rgba(60,150,255,0.08)');
  ctx.beginPath();
  ctx.ellipse(baseC[0], baseC[1], rx, ry, 0, Math.PI, 0);
  ctx.quadraticCurveTo(baseC[0] + rx * 0.4, top[1], top[0], top[1]);
  ctx.quadraticCurveTo(baseC[0] - rx * 0.4, top[1], baseC[0] - rx, baseC[1]);
  ctx.closePath();
  ctx.fillStyle = glass; ctx.fill();
  // dome arcs
  ctx.strokeStyle = 'rgba(150,240,255,0.55)'; ctx.lineWidth = 4;
  ctx.beginPath(); ctx.ellipse(baseC[0], baseC[1], rx, ry, 0, 0, TAU); ctx.stroke();
  for (let i = 1; i <= 3; i++) {
    const f = i / 4;
    ctx.beginPath(); ctx.ellipse(baseC[0], baseC[1] - (baseC[1] - top[1]) * f * 0.35, rx * Math.cos(f * 1.1), ry * 0.55 * Math.cos(f * 1.1), 0, 0, TAU); ctx.stroke();
  }
  for (const k of [-0.7, -0.35, 0, 0.35, 0.7]) {
    ctx.beginPath();
    ctx.ellipse(baseC[0], baseC[1], Math.abs(k) * rx + 20, baseC[1] - top[1], 0, Math.PI, 0);
    ctx.stroke();
  }
  // pedestal + briefcase
  box(-1.0, -0.5, 0, 2.0, 1.4, 0.75, '#3a466e', 2.4);
  const open = beat.id === 61 || /CONFETTI|POP/.test(beat.callout);
  if (open) {
    burst(proj(0, 0, 2.0)[0], proj(0, 0, 2.0)[1], 170, 100, 14, '#fff2a0', '#ffb000', t, 5);
  }
  box(-0.75, -0.35, 0.75, 1.5, 0.7, 1.05, open ? '#ffd21f' : '#1aae56', 2.4);
  box(-0.45, -0.42, 1.55, 0.9, 0.85, 0.22, '#e8e8f5', 2.2); // handle
  // briefcase glow
  const gp = proj(0, 0, 1.6);
  const gg = ctx.createRadialGradient(gp[0], gp[1], 10, gp[0], gp[1], 170);
  gg.addColorStop(0, 'rgba(255,230,0,0.38)');
  gg.addColorStop(1, 'rgba(255,230,0,0)');
  ctx.fillStyle = gg; ctx.fillRect(gp[0] - 180, gp[1] - 180, 360, 360);
  // lasers at dome base
  for (let i = 0; i < 10; i++) {
    const a = i * TAU / 10;
    const lx = Math.cos(a) * 4.2, ly = Math.sin(a) * 4.2;
    const p = proj(lx, ly, 0.1);
    const p2 = proj(lx, ly, 1.6);
    for (const [w, al] of [[12, 0.18], [3.5, 0.85]]) {
      ctx.strokeStyle = `rgba(255,43,74,${al})`; ctx.lineWidth = w;
      ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(p2[0], p2[1]); ctx.stroke();
    }
  }
  // characters
  person(-0.5, 0.55, 0.95, '#ff3b3b', t, { phase: 0.4, pose: 'sit' });
  person(2.0, 1.2, 0.02, '#2e7bff', t, { phase: 1.1, pose: /LAST|TOUCH|HANDLE|DIVE/.test(beat.callout) ? 'run' : 'cheer' });
  // foam robots
  box(-3.1, -2.0, 0, 0.8, 0.8, 1.1, '#8f9bb3', 2);
  box(-3.1, -2.0, 1.1, 0.7, 0.7, 0.55, '#aab5cc', 2);
  sphere(-2.75, -1.6, 1.8, 0.13, '#ff3b3b', 1.4);
  box(2.7, -2.4, 0, 0.8, 0.8, 1.1, '#8f9bb3', 2);
  box(2.7, -2.4, 1.1, 0.7, 0.7, 0.55, '#aab5cc', 2);
  sphere(3.1, -2.0, 1.8, 0.13, '#ff3b3b', 1.4);
  if (open || /LUCK|SKILL|CONFETTI/.test(beat.callout)) {
    confetti(lt, 70, ['#ffe600', '#ff3b3b', '#ffffff', '#19d05a', '#00f0ff'], beat.id + 8, { size: 20 });
  }
}

function cameraFor(scene, shot, st, beat, t, calm = false) {
  let focus = { dx: 0, dy: -20, zoom: 1.38, rot: 0.045 };
  if (scene === 'stadium') focus = { dx: -20, dy: -36, zoom: 1.42, rot: 0.05 };
  if (scene === 'track') focus = { dx: 90, dy: -18, zoom: 1.4, rot: 0.04 };
  if (scene === 'hoops') focus = { dx: 120, dy: -55, zoom: 1.42, rot: 0.04 };
  if (scene === 'vault') focus = { dx: 0, dy: -30, zoom: 1.42, rot: 0.03 };
  if (scene === 'maze') focus = { dx: 0, dy: -24, zoom: 1.42, rot: -0.04 };
  if (scene === 'balance') focus = { dx: 0, dy: -60, zoom: 1.45, rot: 0.05 };
  if (scene === 'mountain') focus = /FAKE|SAFE|REAL|LOCK|RING|PLOT/.test(beat.callout) ? { dx: 150, dy: 20, zoom: 1.42, rot: 0.03 } : { dx: -30, dy: -110, zoom: 1.4, rot: 0.05 };
  if (scene === 'dome') focus = { dx: 0, dy: -18, zoom: 1.48, rot: 0.04 };
  let ox = 960, oy = 615, zoom = 1.03 + 0.035 * st, rot = -0.045 + 0.018 * Math.sin(t * 0.7);
  if (scene === 'balance') oy = 640;
  if (scene === 'mountain') oy = 650;
  if (shot === 1) {
    const e = eo(clamp(st / 0.22));
    ox += focus.dx * e;
    oy += focus.dy * e;
    zoom = lerp(1.06, focus.zoom, e);
    rot = lerp(rot, focus.rot, e);
  }
  if (calm) {
    // slow, steady ease-out push; no kick / shake
    const p = clamp(st / 3.0, 0, 1);
    zoom = 1.025 + 0.030 * (1 - Math.pow(1 - p, 2));
    CAM = {
      ox, oy, sx: 58, sy: 32, sz: 64, zoom, rot,
      shx: 0, shy: 0,
    };
    CAM.ox += Math.sin(t * 0.7 + beat.id) * 2.5;
    CAM.oy += Math.cos(t * 0.6 + beat.id) * 1.8;
    return;
  }
  const kick = 1 + 0.06 * (1 - clamp(st / 0.3));
  const shake = st < 0.24 ? 1 - st / 0.24 : 0;
  CAM = {
    ox, oy, sx: 58, sy: 32, sz: 64, zoom: zoom * kick, rot,
    shx: Math.sin(st * 92) * 15 * shake + Math.sin(ltShake(st)) * 0,
    shy: Math.cos(st * 76) * 10 * shake,
  };
  // tiny handheld drift in shot 0
  CAM.ox += Math.sin(t * 1.3 + beat.id) * 8;
  CAM.oy += Math.cos(t * 1.1 + beat.id) * 5;
}
const ltShake = () => 0;

export function drawMiniature(beat, lt, shot, st, t, calm = false) {
  const pal = MPAL[beat.palette] || MPAL.gold;
  miniBg(pal, t, shot);
  cameraFor(beat.scene, shot, st, beat, t, calm);
  const fn = {
    stadium: sceneStadium, track: sceneTrack, hoops: sceneHoops, vault: sceneVault,
    maze: sceneMaze, balance: sceneBalance, mountain: sceneMountain, dome: sceneDome,
  }[beat.scene] || sceneStadium;
  fn(pal, beat, lt, st, shot, t);
  // reset transform state before overlays
  ctx.setTransform(S, 0, 0, S, 0, 0);
}

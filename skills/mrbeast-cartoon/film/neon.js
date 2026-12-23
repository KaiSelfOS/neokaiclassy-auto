// Neon-tubes / synthwave cyber arena engine.
import {
  ctx, clamp, lerp, seg, eo, back, TAU, rng, circle, burst, boldText, confetti, speedLines,
  rgba, shade, INK, fillPoly, S,
} from './core.js';

const NP = {
  bg1: '#040116', bg2: '#170638', bg3: '#3a0c5e',
  cyan: '#00f0ff', pink: '#ff2bd6', yellow: '#ffe600', green: '#22ff88', red: '#ff2b4a', purple: '#8a4bff', white: '#ffffff',
};

function trace(pts) {
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
}
function neonStroke(pts, color, w = 6, alpha = 1) {
  ctx.save();
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.globalCompositeOperation = 'lighter';
  ctx.strokeStyle = rgba(color, 0.16 * alpha);
  ctx.lineWidth = w * 4.2;
  trace(pts); ctx.stroke();
  ctx.strokeStyle = rgba(color, 0.42 * alpha);
  ctx.lineWidth = w * 2.0;
  trace(pts); ctx.stroke();
  ctx.globalCompositeOperation = 'source-over';
  ctx.strokeStyle = rgba(color, alpha);
  ctx.lineWidth = w;
  trace(pts); ctx.stroke();
  ctx.strokeStyle = `rgba(255,255,255,${0.55 * alpha})`;
  ctx.lineWidth = Math.max(1.2, w * 0.32);
  trace(pts); ctx.stroke();
  ctx.restore();
}
function neonCircle(cx, cy, r, color, w = 6, alpha = 1, a0 = 0, a1 = TAU) {
  ctx.save();
  ctx.lineCap = 'round';
  ctx.globalCompositeOperation = 'lighter';
  for (const [mul, al] of [[4.2, 0.15], [2.0, 0.4]]) {
    ctx.strokeStyle = rgba(color, al * alpha);
    ctx.lineWidth = w * mul;
    ctx.beginPath(); ctx.arc(cx, cy, r, a0, a1); ctx.stroke();
  }
  ctx.globalCompositeOperation = 'source-over';
  ctx.strokeStyle = rgba(color, alpha);
  ctx.lineWidth = w;
  ctx.beginPath(); ctx.arc(cx, cy, r, a0, a1); ctx.stroke();
  ctx.strokeStyle = `rgba(255,255,255,${0.5 * alpha})`;
  ctx.lineWidth = Math.max(1.2, w * 0.3);
  ctx.beginPath(); ctx.arc(cx, cy, r, a0, a1); ctx.stroke();
  ctx.restore();
}
function glowDot(x, y, r, color, alpha = 0.8) {
  const g = ctx.createRadialGradient(x, y, 0, x, y, r);
  g.addColorStop(0, rgba(color, alpha));
  g.addColorStop(0.35, rgba(color, alpha * 0.45));
  g.addColorStop(1, rgba(color, 0));
  ctx.fillStyle = g;
  ctx.fillRect(x - r, y - r, r * 2, r * 2);
}

function neonBg(t, shot) {
  const g = ctx.createLinearGradient(0, 0, 0, 1080);
  g.addColorStop(0, NP.bg1);
  g.addColorStop(0.5, NP.bg2);
  g.addColorStop(0.72, '#28094b');
  g.addColorStop(1, '#07021a');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 1920, 1080);
  const HOR = 470;
  // sun / halo rings behind horizon
  const pulse = 1 + 0.03 * Math.sin(t * 3);
  for (const [r, c, w, a] of [[250, NP.pink, 7, 0.55], [200, NP.yellow, 5, 0.5], [150, NP.cyan, 4, 0.55]]) {
    neonCircle(960, 430, r * pulse, c, w, a);
  }
  glowDot(960, 430, 360, NP.pink, 0.22);
  // set sun horizontal slices
  ctx.save();
  ctx.beginPath(); ctx.arc(960, 430, 122, 0, TAU); ctx.clip();
  const sg = ctx.createLinearGradient(0, 310, 0, 560);
  sg.addColorStop(0, '#ffe600'); sg.addColorStop(0.55, '#ff2bd6'); sg.addColorStop(1, '#6a1bff');
  ctx.fillStyle = sg; ctx.fillRect(820, 300, 280, 270);
  for (let i = 0; i < 7; i++) {
    const y = 470 + i * 14;
    ctx.fillStyle = 'rgba(6,2,24,0.85)';
    ctx.fillRect(820, y, 280, 4 + i * 1.1);
  }
  ctx.restore();
  // skyline blocks
  const R = rng(91);
  for (let i = 0; i < 26; i++) {
    const w = 40 + R() * 70, h = 40 + R() * 150, x = -40 + i * 76 + R() * 20;
    ctx.fillStyle = '#0c0524';
    ctx.fillRect(x, HOR - h, w, h + 40);
    ctx.strokeStyle = rgba(i % 2 ? NP.cyan : NP.pink, 0.33);
    ctx.lineWidth = 2.5;
    ctx.strokeRect(x, HOR - h, w, h + 40);
    for (let k = 0; k < 3; k++) {
      if (R() > 0.35) {
        ctx.fillStyle = rgba(i % 2 ? NP.cyan : NP.yellow, 0.4);
        ctx.fillRect(x + 8 + R() * (w - 22), HOR - h + 12 + R() * (h - 20), 8, 8);
      }
    }
  }
  // horizon glow line
  neonStroke([[-20, HOR], [1940, HOR]], NP.cyan, 4, 0.75);
  // perspective floor grid
  for (let i = -8; i <= 8; i++) {
    const bx = 960 + i * 280;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    ctx.strokeStyle = rgba(i % 2 ? NP.pink : NP.cyan, 0.36);
    ctx.lineWidth = 2.4;
    ctx.beginPath(); ctx.moveTo(960, HOR); ctx.lineTo(bx, 1080); ctx.stroke();
    ctx.restore();
  }
  for (let i = 0; i < 16; i++) {
    const z = ((i / 16) + t * 0.24) % 1;
    const y = HOR + Math.pow(z, 2.25) * 620;
    if (y > 1075) continue;
    ctx.save();
    ctx.strokeStyle = rgba(i % 2 ? NP.cyan : NP.pink, 0.18 + 0.55 * z);
    ctx.lineWidth = 1.5 + z * 3.5;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(1920, y); ctx.stroke();
    ctx.restore();
  }
  // floating stars
  const S = rng(13);
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  for (let i = 0; i < 40; i++) {
    const x = S() * 1920, y = S() * HOR * 0.9;
    const tw = 0.3 + 0.7 * Math.abs(Math.sin(t * (1 + S() * 2) + i));
    ctx.fillStyle = rgba(i % 3 ? NP.white : NP.cyan, tw * 0.6);
    ctx.fillRect(x, y, 3, 3);
  }
  ctx.restore();
}

let NEON_CALM = false;

function withCam(shot, st, fx, fy, targetZoom, fn) {
  const e = eo(clamp(st / 0.22));
  const z = NEON_CALM ? 1.015 + 0.030 * (1 - Math.pow(1 - clamp(st / 3.0, 0, 1), 2)) : (shot ? lerp(1.03, targetZoom, e) : 1.0 + 0.025 * st);
  const sh = NEON_CALM ? 0 : (st < 0.22 ? 1 - st / 0.22 : 0);
  ctx.save();
  ctx.translate(fx + Math.sin(st * 90) * 13 * sh, fy + Math.cos(st * 72) * 9 * sh);
  ctx.scale(z, z);
  ctx.translate(-fx, -fy);
  fn();
  ctx.restore();
}

// Chunky neon-outlined athlete silhouette (not a stickman: thick body, filled rim light)
function neonFigure(x, y, sc, color, pose, t, flip = false) {
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(flip ? -sc : sc, sc);
  const limb = (pts, w) => {
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    ctx.strokeStyle = rgba(color, 0.22); ctx.lineWidth = w + 26;
    trace(pts); ctx.stroke();
    ctx.restore();
    ctx.strokeStyle = color; ctx.lineWidth = w + 6; trace(pts); ctx.stroke();
    ctx.strokeStyle = '#0a0520'; ctx.lineWidth = w - 2; trace(pts); ctx.stroke();
  };
  const head = (hx, hy, r = 22) => {
    ctx.save(); ctx.globalCompositeOperation = 'lighter';
    circle(hx, hy, r + 16, rgba(color, 0.22)); ctx.restore();
    circle(hx, hy, r + 4.5, color);
    circle(hx, hy, r, '#0a0520');
  };
  const sw = Math.sin(t * 12.5);
  if (pose === 'dive') {
    ctx.rotate(0.92 + Math.sin(t * 4) * 0.06);
    // horizontal dive pose after rotation
    limb([[-10, -72], [-35, -48], [-52, -20]], 25);
    limb([[10, -72], [30, -40], [48, -14]], 25);
    limb([[0, -112], [-6, -74]], 40);
    limb([[-10, -118], [-42, -150], [-70, -164]], 20);
    limb([[10, -118], [44, -146], [74, -154]], 20);
    head(4, -150, 23);
  } else if (pose === 'sit') {
    limb([[-18, -68], [-42, -46], [-34, -2]], 26);
    limb([[18, -68], [40, -44], [36, -2]], 26);
    limb([[0, -110], [0, -66]], 42);
    limb([[-16, -116], [-34, -84], [-22, -58]], 20);
    limb([[16, -116], [34, -84], [22, -58]], 20);
    head(0, -150, 23);
  } else if (pose === 'fight') {
    const bob = Math.sin(t * 9) * 5;
    const punch = Math.sin(t * 9) * 22;
    limb([[-14, -66], [-28, -34], [-36, 0 + bob * 0.2]], 26);
    limb([[14, -66], [26, -34], [34, 0 + bob * 0.2]], 26);
    limb([[0, -112 + bob], [4, -64 + bob]], 42);
    limb([[-14, -114 + bob], [-34, -138 + bob], [-20 + punch, -152 + bob]], 20);
    limb([[14, -114 + bob], [38, -136 + bob], [52 + punch, -146 + bob]], 20);
    head(16, -150 + bob, 23);
  } else if (pose === 'cheer') {
    const bob = Math.abs(Math.sin(t * 6)) * -8;
    limb([[-12, -68 + bob], [-22, -32], [-26, 0]], 26);
    limb([[12, -68 + bob], [22, -32], [26, 0]], 26);
    limb([[0, -112 + bob], [0, -66 + bob]], 42);
    limb([[-14, -116 + bob], [-38, -156 + bob], [-44, -196 + bob]], 20);
    limb([[14, -116 + bob], [38, -156 + bob], [44, -196 + bob]], 20);
    head(0, -152 + bob, 23);
  } else {
    // run
    const bob = Math.abs(sw) * -7;
    const la = sw * 0.85, ra = -sw * 0.85;
    const kg = 0.55, ka = 0.55;
    limb([[-8, -68 + bob], [-8 + Math.sin(la) * 34, -36 + bob], [-8 + Math.sin(la * 1.5) * 42, 0 - Math.max(0, Math.sin(la)) * 14]], 25);
    limb([[8, -68 + bob], [8 + Math.sin(ra) * 34, -36 + bob], [8 + Math.sin(ra * 1.5) * 42, 0 - Math.max(0, Math.sin(ra)) * 14]], 25);
    limb([[6, -112 + bob], [10, -64 + bob]], 40);
    limb([[4, -116 + bob], [4 - Math.sin(la) * 38, -86 + bob], [4 - Math.sin(la) * 56, -64 + bob]], 20);
    limb([[10, -116 + bob], [10 - Math.sin(ra) * 38, -88 + bob], [10 - Math.sin(ra) * 56, -66 + bob]], 20);
    head(16, -152 + bob, 23);
  }
  ctx.restore();
}

function neonCoins(t, n, color) {
  const R = rng(44);
  for (let i = 0; i < n; i++) {
    const x = 240 + R() * 1440;
    const y = 200 + ((R() * 760 + t * (60 + R() * 90)) % 780);
    const r = 16 + R() * 18;
    neonCircle(x + Math.sin(t * 2 + i) * 24, y, r, color, 3, 0.85);
    boldText('$', x + Math.sin(t * 2 + i) * 24, y + 1, r * 1.4, { fill: color, stroke: '#0a0520', strokeW: 3, shadow: false });
  }
}

const scenes = {
  arena(beat, lt, st, shot, t) {
    withCam(shot, st, 960, 560, 1.25, () => {
      // glowing stage ellipse
      ctx.save();
      ctx.translate(960, 805);
      ctx.scale(1, 0.32);
      neonCircle(0, 0, 470, NP.cyan, 9, 0.9);
      neonCircle(0, 0, 390, NP.pink, 6, 0.7);
      neonCircle(0, 0, 240, NP.yellow, 4, 0.55);
      ctx.restore();
      // receding arches
      const arches = [[560, 250, NP.cyan], [440, 330, NP.pink], [320, 400, NP.yellow]];
      arches.forEach(([hw, topY, col], i) => {
        const pts = [];
        const r = hw * 0.6;
        pts.push([960 - hw, 805], [960 - hw, topY + r]);
        for (let k = 0; k <= 16; k++) {
          const a = Math.PI + (k / 16) * Math.PI;
          pts.push([960 + Math.cos(a) * hw, topY + r + Math.sin(a) * r]);
        }
        pts.push([960 + hw, 805]);
        neonStroke(pts, col, 8 - i * 1.5, 0.85);
        // arch lights
        for (let k = 0; k < 6; k++) {
          const a = Math.PI + ((k + 0.5) / 6) * Math.PI;
          glowDot(960 + Math.cos(a) * hw, topY + r + Math.sin(a) * r, 26, NP.white, 0.5);
        }
      });
      // central neon trophy hologram
      const tp = 520 + Math.sin(t * 2.2) * 12;
      const trophyPts = [[900, tp + 120], [1020, tp + 120], [1000, tp + 90], [980, tp + 40], [1000, tp - 40], [1040, tp - 50], [1040, tp - 6], [1000, tp - 6], [996, tp - 80], [924, tp - 80], [920, tp - 6], [880, tp - 6], [880, tp - 50], [920, tp - 40], [940, tp + 40], [920, tp + 90], [900, tp + 120]];
      fillPoly(trophyPts, 'rgba(10,4,36,0.72)');
      neonStroke(trophyPts, NP.yellow, 6, 0.95);
      neonCircle(960, tp - 30, 110 + Math.sin(t * 4) * 8, NP.cyan, 3, 0.5);
      // runners with trails
      const r1x = 360 + ((lt * 340) % 1150);
      const r2x = 250 + ((lt * 300) % 1150);
      for (let k = 0; k < 4; k++) {
        neonStroke([[r1x - 60 - k * 45, 830 - k * 2], [r1x - 140 - k * 55, 830 - k * 2]], NP.cyan, 5, 0.35 - k * 0.07);
        neonStroke([[r2x - 60 - k * 45, 858 - k * 2], [r2x - 140 - k * 55, 858 - k * 2]], NP.pink, 5, 0.32 - k * 0.06);
      }
      neonFigure(r1x, 852, 1.02, NP.cyan, 'run', t);
      neonFigure(r2x, 884, 0.92, NP.pink, 'run', t + 0.7);
      // crowd glow dots
      for (let i = 0; i < 18; i++) {
        const x = 150 + i * 97;
        const y = 700 + Math.sin(t * 5 + i) * 12;
        glowDot(x, y, 24, i % 2 ? NP.cyan : NP.pink, 0.7);
      }
      if (/SPLIT|CASH|MONEY|PRIZE|FLOOR|TWIST|PRO JOINS|BEAT THE BOTS|SEE YOU/.test(beat.callout)) neonCoins(t, 10, NP.yellow);
    });
  },

  lasers(beat, lt, st, shot, t) {
    withCam(shot, st, 960, 560, 1.28, () => {
      // portal glow
      glowDot(960, 530, 260, NP.green, 0.5);
      neonCircle(960, 530, 150 + Math.sin(t * 5) * 10, NP.green, 6, 0.9);
      neonCircle(960, 530, 90, NP.yellow, 4, 0.8);
      // corridor gates
      for (let i = 0; i < 6; i++) {
        const f = 1 - i * 0.15;
        const hw = 620 * f, hh = 300 * f;
        const col = [NP.cyan, NP.pink, NP.purple][i % 3];
        const x0 = 960 - hw, x1 = 960 + hw, y0 = 520 - hh, y1 = 520 + hh;
        neonStroke([[x0, 960], [x0, y0 + 40], [x0 + 40, y0], [x1 - 40, y0], [x1, y0 + 40], [x1, 960]], col, 7 * f + 2, 0.85);
      }
      // sweeping laser beams
      const speed = shot ? t * 6.2 : t * 4;
      for (let i = 0; i < 9; i++) {
        const y = 250 + i * 60 + Math.sin(speed + i * 0.85) * 34;
        const inset = 160 + i * 40;
        neonStroke([[inset, y], [1920 - inset, y]], i % 2 ? NP.red : NP.pink, 4.2, 0.9);
        glowDot(inset, y, 20, NP.red, 0.8);
        glowDot(1920 - inset, y, 20, NP.red, 0.8);
      }
      // vertical closing beams on shot 1
      if (shot) {
        const gap = Math.max(60, 330 - st * 150);
        neonStroke([[960 - gap, 160], [960 - gap, 920]], NP.red, 7, 0.95);
        neonStroke([[960 + gap, 160], [960 + gap, 920]], NP.red, 7, 0.95);
      }
      // diving hero
      const dx = shot ? 960 + Math.sin(st * 2.4) * 60 : 820 + Math.sin(lt * 2) * 30;
      const dy = shot ? 780 - st * 26 : 790;
      neonFigure(dx, dy, 1.08, NP.cyan, 'dive', t);
      // sparks
      const R = rng(19);
      for (let i = 0; i < 18; i++) {
        const x = R() * 1920, y = 240 + ((R() * 600 + t * (80 + R() * 140)) % 640);
        glowDot(x, y, 10 + R() * 16, i % 2 ? NP.yellow : NP.cyan, 0.6);
      }
    });
  },

  ring(beat, lt, st, shot, t) {
    withCam(shot, st, 960, 690, 1.22, () => {
      // spotlight beams
      for (const [sx, col] of [[420, NP.pink], [1500, NP.cyan]]) {
        const gr = ctx.createLinearGradient(sx, 0, 960, 820);
        gr.addColorStop(0, rgba(col, 0.35));
        gr.addColorStop(1, rgba(col, 0));
        ctx.fillStyle = gr;
        ctx.beginPath(); ctx.moveTo(sx - 60, 0); ctx.lineTo(sx + 60, 0); ctx.lineTo(1200, 840); ctx.lineTo(720, 840); ctx.closePath(); ctx.fill();
      }
      // ring platform
      ctx.save();
      ctx.translate(960, 810);
      ctx.scale(1, 0.32);
      neonCircle(0, 0, 470, NP.cyan, 9, 0.9);
      neonCircle(0, 0, 410, NP.pink, 6, 0.8);
      neonCircle(0, 0, 180, NP.yellow, 4, 0.55);
      ctx.restore();
      // crowd dots
      for (let i = 0; i < 20; i++) {
        const x = 110 + i * 90;
        const y = 670 + Math.sin(t * 6 + i * 1.3) * 12;
        glowDot(x, y, 22, i % 2 ? NP.pink : NP.cyan, 0.55);
      }
      // two fighters
      const bounce = Math.abs(Math.sin(t * 7)) * 12;
      neonFigure(745, 820 - bounce, 1.18, NP.pink, 'fight', t, false);
      neonFigure(1175, 820 - bounce, 1.18, NP.cyan, 'fight', t + 1.1, true);
      // clash burst on shot 1
      if (shot) {
        const k = clamp(st / 0.25);
        burst(960, 660, 180 * k + 40, 95 * k + 20, 14, rgba(NP.yellow, 0.92), '#0a0520', t * 2, 8);
        neonCircle(960, 680, 70 + ((st * 420) % 170), NP.yellow, 5, 0.8);
        neonCircle(960, 680, 40 + ((st * 520 + 60) % 190), NP.cyan, 4, 0.7);
      }
      // floating hearts / sparks
      const R = rng(23);
      for (let i = 0; i < 16; i++) {
        const x = R() * 1920, y = 180 + ((R() * 560 + t * (90 + R() * 90)) % 600);
        glowDot(x, y, 12 + R() * 14, i % 2 ? NP.pink : NP.yellow, 0.55);
      }
      if (/SWISH|TIE|LIKE|SPLIT/.test(beat.callout)) neonCoins(t, 8, NP.yellow);
    });
  },

  timer(beat, lt, st, shot, t) {
    withCam(shot, st, 960, 560, 1.2, () => {
      const cx = 960, cy = 560;
      // concentric rings
      neonCircle(cx, cy, 300 + Math.sin(t * 4) * 8, NP.pink, 8, 0.85);
      neonCircle(cx, cy, 258, NP.cyan, 5, 0.85);
      neonCircle(cx, cy, 225, NP.purple, 4, 0.6);
      // tick marks
      for (let i = 0; i < 24; i++) {
        const a = i * TAU / 24 + t * 0.15;
        const r0 = i % 6 === 0 ? 200 : 216, r1 = 244;
        neonStroke([[cx + Math.cos(a) * r0, cy + Math.sin(a) * r0], [cx + Math.cos(a) * r1, cy + Math.sin(a) * r1]], i % 6 === 0 ? NP.yellow : NP.white, i % 6 === 0 ? 6 : 3, 0.9);
      }
      // sweeping arc
      const sw = t * 2.2;
      neonCircle(cx, cy, 272, NP.yellow, 7, 0.95, sw, sw + 1.1);
      glowDot(cx + Math.cos(sw + 1.1) * 272, cy + Math.sin(sw + 1.1) * 272, 38, NP.yellow, 0.9);
      // inner disc
      circle(cx, cy, 200, 'rgba(6,2,26,0.86)');
      neonCircle(cx, cy, 200, NP.cyan, 4, 0.8);
      // digits
      let label = 'GO';
      const badge = beat.badge || '';
      const src = /\d/.test(badge) ? badge : (beat.sub || beat.callout || '');
      const m = src.match(/\d+/);
      if (badge === '?') label = '?';
      else if (m) label = String(Math.max(0, Number(m[0]) - Math.floor(lt * 1.45)));
      const pulse = 1 + 0.04 * Math.sin(t * 12);
      ctx.save();
      ctx.translate(cx, cy);
      ctx.scale(pulse, pulse);
      boldText(label, 0, 6, 220, { fill: NP.yellow, stroke: '#12042a', strokeW: 22, shadow: false, glow: NP.pink, maxW: 360 });
      ctx.restore();
      // orbiting dots
      for (let i = 0; i < 8; i++) {
        const a = t * 1.5 + i * TAU / 8;
        glowDot(cx + Math.cos(a) * 340, cy + Math.sin(a) * 340, 26, i % 2 ? NP.cyan : NP.pink, 0.8);
      }
      if (shot) {
        neonCircle(cx, cy, 120 + ((st * 520) % 260), NP.yellow, 5, 0.65);
        speedLines(cx, cy, NP.cyan, 22, 300, 1000, t, 0.28, 5, beat.id + 2);
      }
    });
  },

  vault(beat, lt, st, shot, t) {
    withCam(shot, st, 960, 560, 1.24, () => {
      const cx = 960, cy = 560;
      const open = shot || /KEY|LOCK|OPEN|CODE|GOLDEN|TAG/.test(beat.callout);
      glowDot(cx, cy, 420, open ? NP.yellow : NP.green, open ? 0.5 : 0.3);
      neonCircle(cx, cy, 320, NP.pink, 9, 0.9);
      // rotating segmented ring
      const rot = t * 0.8;
      for (let i = 0; i < 10; i++) {
        const a0 = rot + i * TAU / 10, a1 = a0 + TAU / 14;
        neonStroke([
          [cx + Math.cos(a0) * 282, cy + Math.sin(a0) * 282],
          [cx + Math.cos(a1) * 282, cy + Math.sin(a1) * 282],
        ], i % 2 ? NP.cyan : NP.yellow, 7, 0.9);
      }
      neonCircle(cx, cy, 242, NP.purple, 6, 0.75);
      // door
      circle(cx, cy, 210, '#0a0426');
      neonCircle(cx, cy, 210, NP.cyan, 5, 0.85);
      if (open) {
        const gg = ctx.createRadialGradient(cx, cy, 10, cx, cy, 210);
        gg.addColorStop(0, '#fff9c4'); gg.addColorStop(0.55, '#ffd21f'); gg.addColorStop(1, '#ff8a1f');
        ctx.beginPath(); ctx.arc(cx, cy, 200, 0, TAU); ctx.fillStyle = gg; ctx.fill();
        burst(cx, cy, 185, 100, 14, rgba(NP.yellow, 0.9), '#5a2b00', t * 1.5, 5);
        boldText('$', cx, cy + 6, 260, { fill: '#ff2bd6', stroke: '#2a0640', strokeW: 22, shadow: false });
      } else {
        // spokes + wheel
        for (let i = 0; i < 6; i++) {
          const a = i * TAU / 6 + t * 0.5;
          neonStroke([[cx + Math.cos(a) * 52, cy + Math.sin(a) * 52], [cx + Math.cos(a) * 165, cy + Math.sin(a) * 165]], NP.cyan, 5, 0.8);
        }
        neonCircle(cx, cy, 60, NP.yellow, 6, 0.95);
        neonCircle(cx, cy, 26, NP.pink, 5, 0.9);
      }
      // beams across front
      for (let i = 0; i < 3; i++) {
        const y = 690 + i * 70 + Math.sin(t * 4 + i) * 14;
        neonStroke([[220 + i * 80, y], [1700 - i * 80, y]], NP.red, 4.5, 0.85);
      }
      // floating coins
      neonCoins(t, 12, NP.yellow);
      // approaching runner silhouette
      neonFigure(320 + Math.sin(t * 2) * 30, 920, 1.15, NP.cyan, 'run', t);
      if (open) {
        confetti(lt, 36, [NP.yellow, NP.green, NP.white, NP.pink], beat.id + 13, { size: 18 });
      }
    });
  },

  race(beat, lt, st, shot, t) {
    withCam(shot, st, 960, 720, 1.22, () => {
      // track lanes from vanishing point
      for (let i = -3; i <= 3; i++) {
        neonStroke([[960 + i * 55, 480], [960 + i * 440, 1080]], i === 0 ? NP.yellow : NP.cyan, i === 0 ? 5 : 3.2, i === 0 ? 0.9 : 0.55);
      }
      // finish gate
      const gx = 960, gy = 420;
      neonStroke([[gx - 300, 900], [gx - 300, gy + 40], [gx - 250, gy], [gx + 250, gy], [gx + 300, gy + 40], [gx + 300, 900]], NP.yellow, 8, 0.95);
      for (let i = 0; i < 10; i++) {
        const x0 = gx - 245 + i * 49;
        fillPoly([[x0, gy], [x0 + 49, gy], [x0 + 49, gy + 55 * (i % 2 ? 0.7 : 1)], [x0, gy + 55]], i % 2 ? NP.white : '#12042a');
      }
      // receding hurdles
      for (let i = 0; i < 5; i++) {
        const z = ((i / 5 + t * 0.1) % 1);
        const y = 500 + Math.pow(z, 2.1) * 520;
        const hw = 80 + 760 * z;
        const hh = 24 + 120 * z;
        neonStroke([[960 - hw, y], [960 + hw, y]], i % 2 ? NP.pink : NP.cyan, 4 + 4 * z, 0.85);
        neonStroke([[960 - hw, y], [960 - hw, y - hh]], i % 2 ? NP.pink : NP.cyan, 4 + 3 * z, 0.75);
        neonStroke([[960 + hw, y], [960 + hw, y - hh]], i % 2 ? NP.pink : NP.cyan, 4 + 3 * z, 0.75);
      }
      // runners with trails
      const p1 = (lt * 0.33) % 1, p2 = (lt * 0.3 + 0.18) % 1;
      const r1x = 680 + Math.sin(t * 2.4) * 40, r2x = 1240 + Math.sin(t * 2.1 + 1) * 40;
      for (let k = 0; k < 4; k++) {
        neonStroke([[r1x - 70 - k * 40, 840], [r1x - 160 - k * 55, 840]], NP.cyan, 6, 0.42 - k * 0.08);
        neonStroke([[r2x - 70 - k * 40, 860], [r2x - 160 - k * 55, 860]], NP.pink, 6, 0.4 - k * 0.08);
      }
      neonFigure(r1x, 860, 1.08, NP.cyan, 'run', t);
      neonFigure(r2x, 885, 1.0, NP.pink, 'run', t + 0.8);
      // speed streaks
      speedLines(960, 650, NP.cyan, 20, 360, 1100, t, 0.3, 5, beat.id + 7);
    });
  },
};

export function drawNeon(beat, lt, shot, st, t, calm = false) {
  NEON_CALM = !!calm;
  neonBg(t, shot);
  const fn = scenes[beat.scene] || scenes.arena;
  fn(beat, lt, st, shot, t);
  ctx.setTransform(S, 0, 0, S, 0, 0);
}

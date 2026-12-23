// Bold comic / pop-art halftone engine.
import {
  ctx, clamp, lerp, seg, eo, back, TAU, rng, fillPoly, circle, ellipse, capsule,
  boldText, burst, pill, confetti, halftonePattern, rgba, shade, INK, S,
} from './core.js';

const CP = {
  red: { bg: '#ff2b2b', bg2: '#ffd21f', ray: '#ff8a1f', accent: '#ffe600', accent2: '#1c7dff', deep: '#a80018' },
  yellow: { bg: '#ffe600', bg2: '#ff2b2b', ray: '#ff9d00', accent: '#ff2b2b', accent2: '#1c7dff', deep: '#c98f00' },
  blue: { bg: '#1c7dff', bg2: '#ffe600', ray: '#4aa0ff', accent: '#ffe600', accent2: '#ff2b2b', deep: '#0a3aa8' },
  green: { bg: '#19d05a', bg2: '#ffe600', ray: '#5eff8f', accent: '#ffe600', accent2: '#ff2b2b', deep: '#0c7a33' },
};

function comicShape(pts, fill, lw = 12) {
  fillPoly(pts, fill, INK, lw);
}
function comicCapsule(x1, y1, x2, y2, w, fill, lw = 6) {
  capsule(x1, y1, x2, y2, w, fill, INK, lw);
}
function star(cx, cy, rOut, rIn, n, fill, rot = 0, lw = 8) {
  burst(cx, cy, rOut, rIn, n, fill, INK, rot, lw);
}

function comicBg(cp, t, shot, seed) {
  ctx.fillStyle = shot ? cp.bg2 : cp.bg;
  ctx.fillRect(0, 0, 1920, 1080);
  // radial rays
  ctx.save();
  ctx.translate(960, 590);
  ctx.rotate(t * 0.12 + seed);
  for (let i = 0; i < 24; i++) {
    const a0 = (i / 24) * TAU, a1 = ((i + 0.55) / 24) * TAU;
    ctx.fillStyle = i % 2 ? rgba(cp.ray, 0.55) : rgba('#ffffff', 0.18);
    ctx.beginPath(); ctx.moveTo(0, 0);
    ctx.lineTo(Math.cos(a0) * 1500, Math.sin(a0) * 1500);
    ctx.lineTo(Math.cos(a1) * 1500, Math.sin(a1) * 1500);
    ctx.closePath(); ctx.fill();
  }
  ctx.restore();
  // halftone corner field
  ctx.fillStyle = halftonePattern(shot ? INK : cp.deep, 0.22, 40, 7);
  ctx.fillRect(0, 0, 1920, 1080);
  // diagonal speed stripes top/bottom corners
  ctx.save();
  ctx.globalAlpha = 0.22;
  ctx.strokeStyle = INK;
  for (let i = 0; i < 16; i++) {
    ctx.lineWidth = 8 + (i % 3) * 5;
    ctx.beginPath(); ctx.moveTo(-100 + i * 90, 0); ctx.lineTo(-340 + i * 90, 240); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(2020 - i * 90, 1080); ctx.lineTo(2260 - i * 90, 840); ctx.stroke();
  }
  ctx.restore();
}

// Chunky pop-comic athlete (solid filled body, thick ink outline)
function comicFigure(x, y, sc, color, pose, t, flip = false) {
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(flip ? -sc : sc, sc);
  const sw = Math.sin(t * 11);
  const lw = 6;
  const skin = '#f6bd86';
  const pants = '#20283d';
  const bob = pose === 'cheer' ? Math.abs(Math.sin(t * 6)) * -8 : pose === 'run' ? Math.abs(sw) * -7 : 0;
  if (pose === 'hang') {
    ctx.scale(1, -1);
  }
  // legs
  if (pose === 'sit') {
    comicCapsule(-10, -75, -38, -48, 24, pants, lw);
    comicCapsule(10, -75, 38, -48, 24, pants, lw);
    comicCapsule(-38, -48, -40, 0, 22, pants, lw);
    comicCapsule(38, -48, 40, 0, 22, pants, lw);
  } else if (pose === 'hang') {
    comicCapsule(-12, -72, -18, -120, 24, pants, lw);
    comicCapsule(12, -72, 18, -120, 24, pants, lw);
  } else {
    comicCapsule(-12, -72 + bob, -12 + sw * 34, -36 + bob, 24, pants, lw);
    comicCapsule(-12 + sw * 34, -36 + bob, -12 + sw * 48, 0 - Math.max(0, sw) * 12, 22, pants, lw);
    comicCapsule(12, -72 + bob, 12 - sw * 34, -36 + bob, 24, pants, lw);
    comicCapsule(12 - sw * 34, -36 + bob, 12 - sw * 48, 0 - Math.max(0, -sw) * 12, 22, pants, lw);
  }
  // torso jersey
  comicCapsule(0, -135 + bob, 0, -76 + bob, 66, color, lw + 2);
  // jersey number
  boldText('3', 0, -106 + bob, 48, { fill: '#ffffff', stroke: INK, strokeW: 7, shadow: false });
  // arms
  const sh = -128 + bob;
  if (pose === 'cheer') {
    comicCapsule(-26, sh, -54, sh - 44, 24, skin, lw);
    comicCapsule(-54, sh - 44, -58, sh - 88, 22, skin, lw);
    comicCapsule(26, sh, 54, sh - 44, 24, skin, lw);
    comicCapsule(54, sh - 44, 58, sh - 88, 22, skin, lw);
  } else if (pose === 'flex') {
    comicCapsule(-26, sh, -62, sh - 22, 24, skin, lw);
    comicCapsule(-62, sh - 22, -48, sh - 72, 24, skin, lw);
    comicCapsule(26, sh, 64, sh - 8, 24, skin, lw);
    comicCapsule(64, sh - 8, 96, sh - 40, 22, skin, lw);
  } else if (pose === 'hang') {
    comicCapsule(-26, sh, -34, sh - 62, 22, skin, lw);
    comicCapsule(26, sh, 34, sh - 62, 22, skin, lw);
  } else if (pose === 'dance') {
    comicCapsule(-26, sh, -70, sh - 28, 24, skin, lw);
    comicCapsule(-70, sh - 28, -86, sh - 64, 22, skin, lw);
    comicCapsule(26, sh, 60, sh + 8, 24, skin, lw);
    comicCapsule(60, sh + 8, 82, sh - 18, 22, skin, lw);
  } else {
    comicCapsule(-26, sh, -52 - sw * 18, sh + 34, 24, skin, lw);
    comicCapsule(26, sh, 52 + sw * 18, sh + 30, 24, skin, lw);
  }
  // head
  const hy = -172 + bob;
  circle(0, hy, 38, skin, INK, 10);
  // hair/cap
  ctx.beginPath();
  ctx.arc(0, hy - 2, 38, Math.PI * 1.02, Math.PI * 1.98);
  ctx.lineTo(44, hy - 14);
  ctx.closePath();
  ctx.fillStyle = color; ctx.fill();
  ctx.strokeStyle = INK; ctx.lineWidth = 9; ctx.lineJoin = 'round'; ctx.stroke();
  // sunglasses + grin
  ctx.fillStyle = INK;
  ctx.fillRect(-25, hy - 6, 50, 13);
  ctx.strokeStyle = INK; ctx.lineWidth = 6; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.arc(0, hy + 10, 18, 0.2 * Math.PI, 0.8 * Math.PI); ctx.stroke();
  ctx.restore();
}

function comicTrophy(cx, cy, s, rot = 0) {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate(rot);
  ctx.scale(s, s);
  // handles
  ctx.lineCap = 'round';
  ctx.strokeStyle = INK; ctx.lineWidth = 42;
  ctx.beginPath(); ctx.arc(-135, -130, 68, Math.PI * 0.55, Math.PI * 1.5); ctx.stroke();
  ctx.beginPath(); ctx.arc(135, -130, 68, -Math.PI * 0.5, Math.PI * 0.45); ctx.stroke();
  ctx.strokeStyle = '#ffc400'; ctx.lineWidth = 24;
  ctx.beginPath(); ctx.arc(-135, -130, 68, Math.PI * 0.55, Math.PI * 1.5); ctx.stroke();
  ctx.beginPath(); ctx.arc(135, -130, 68, -Math.PI * 0.5, Math.PI * 0.45); ctx.stroke();
  // base
  comicShape([[-120, 0], [120, 0], [92, -42], [-92, -42]], '#7a4a2b', 12);
  comicShape([[-72, -42], [72, -42], [56, -84], [-56, -84]], '#ffd21f', 12);
  // bowl
  ctx.beginPath();
  ctx.moveTo(-140, -300); ctx.lineTo(140, -300);
  ctx.bezierCurveTo(132, -150, 70, -84, 0, -74);
  ctx.bezierCurveTo(-70, -84, -132, -150, -140, -300);
  ctx.closePath();
  const g = ctx.createLinearGradient(-140, 0, 140, 0);
  g.addColorStop(0, '#ffb400'); g.addColorStop(0.35, '#fff06a'); g.addColorStop(0.55, '#fffbe0'); g.addColorStop(1, '#ffb400');
  ctx.fillStyle = g; ctx.fill();
  ctx.strokeStyle = INK; ctx.lineWidth = 16; ctx.lineJoin = 'round'; ctx.stroke();
  // star emblem
  star(0, -200, 56, 24, 5, '#ffffff', -Math.PI / 2, 9);
  ctx.restore();
}

function comicBall(cx, cy, r, rot = 0) {
  ctx.save();
  ctx.translate(cx, cy); ctx.rotate(rot);
  circle(0, 0, r, '#ff7a1f', INK, 16);
  ctx.strokeStyle = INK; ctx.lineWidth = 12;
  ctx.beginPath(); ctx.ellipse(0, 0, r * 0.68, r, 0, 0, TAU); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(-r, 0); ctx.lineTo(r, 0); ctx.stroke();
  ctx.beginPath(); ctx.arc(0, -r * 0.95, r * 0.95, 0.35 * Math.PI, 0.65 * Math.PI); ctx.stroke();
  ctx.beginPath(); ctx.arc(0, r * 0.95, r * 0.95, -0.65 * Math.PI, -0.35 * Math.PI); ctx.stroke();
  // shine
  ctx.fillStyle = 'rgba(255,255,255,0.35)';
  ctx.beginPath(); ctx.ellipse(-r * 0.38, -r * 0.4, r * 0.22, r * 0.12, -0.6, 0, TAU); ctx.fill();
  ctx.restore();
}

function comicStopwatch(cx, cy, r, t, rot = -0.15) {
  ctx.save();
  ctx.translate(cx, cy); ctx.rotate(rot);
  // crown & buttons
  comicShape([[-r * 0.2, -r * 1.22], [r * 0.2, -r * 1.22], [r * 0.14, -r * 0.98], [-r * 0.14, -r * 0.98]], '#ff2b2b', 12);
  comicShape([[-r * 0.16, -r * 1.42], [r * 0.16, -r * 1.42], [r * 0.2, -r * 1.22], [-r * 0.2, -r * 1.22]], '#ff2b2b', 12);
  comicShape([[r * 0.85, -r * 0.78], [r * 1.08, -r * 0.58], [r * 0.86, -r * 0.28], [r * 0.64, -r * 0.5]], '#ffd21f', 10);
  circle(0, 0, r, '#fffbe8', INK, 18);
  circle(0, 0, r * 0.82, '#ffe600', INK, 8);
  for (let i = 0; i < 12; i++) {
    const a = i * TAU / 12;
    const r0 = i % 3 === 0 ? r * 0.62 : r * 0.7;
    ctx.strokeStyle = INK; ctx.lineWidth = i % 3 === 0 ? 12 : 7; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(Math.cos(a) * r0, Math.sin(a) * r0);
    ctx.lineTo(Math.cos(a) * r * 0.78, Math.sin(a) * r * 0.78); ctx.stroke();
  }
  const a = t * 3.4 - Math.PI / 2;
  ctx.strokeStyle = '#ff2b2b'; ctx.lineWidth = 18; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(Math.cos(a) * r * 0.55, Math.sin(a) * r * 0.55); ctx.stroke();
  ctx.strokeStyle = INK; ctx.lineWidth = 12;
  ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(Math.cos(a - 1.9) * r * 0.36, Math.sin(a - 1.9) * r * 0.36); ctx.stroke();
  circle(0, 0, 17, '#ff2b2b', INK, 8);
  ctx.restore();
}

function comicBolt(cx, cy, s, color = '#ffe600', rot = 0) {
  ctx.save(); ctx.translate(cx, cy); ctx.rotate(rot); ctx.scale(s, s);
  comicShape([[24, -170], [-62, -20], [8, -20], [-34, 170], [78, -8], [6, -8], [58, -170]], color, 16);
  ctx.restore();
}

function comicMoneyBag(cx, cy, s, cp, t, label = '$') {
  ctx.save(); ctx.translate(cx, cy); ctx.scale(s, s);
  // bag body
  ctx.beginPath();
  ctx.moveTo(-46, -110);
  ctx.bezierCurveTo(-220, -90, -230, 150, 0, 168);
  ctx.bezierCurveTo(230, 150, 220, -90, 46, -110);
  ctx.closePath();
  ctx.fillStyle = '#19c25a'; ctx.fill();
  ctx.strokeStyle = INK; ctx.lineWidth = 16; ctx.lineJoin = 'round'; ctx.stroke();
  // tied neck
  comicShape([[-70, -152], [70, -152], [46, -98], [-46, -98]], '#19c25a', 14);
  comicShape([[-84, -196], [84, -196], [104, -146], [-104, -146]], '#19c25a', 14);
  // highlight
  ctx.strokeStyle = 'rgba(255,255,255,0.45)'; ctx.lineWidth = 18; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.arc(0, 20, 130, Math.PI * 1.08, Math.PI * 1.42); ctx.stroke();
  boldText(label, 0, 28, 190, { fill: '#ffe600', stroke: INK, strokeW: 20, shadow: false });
  ctx.restore();
}

function comicKey(cx, cy, s, rot = -0.25) {
  ctx.save(); ctx.translate(cx, cy); ctx.rotate(rot); ctx.scale(s, s);
  circle(-130, 0, 96, '#ffd21f', INK, 18);
  circle(-130, 0, 40, '#ff2b2b', INK, 12);
  comicCapsule(0, 0, 205, 0, 56, '#ffd21f', 12);
  comicCapsule(165, 0, 165, 82, 42, '#ffd21f', 10);
  comicCapsule(212, 0, 212, 68, 38, '#ffd21f', 10);
  ctx.restore();
}

function comicBriefcase(cx, cy, s, open, cp, t) {
  ctx.save(); ctx.translate(cx, cy); ctx.scale(s, s);
  // handle
  ctx.strokeStyle = INK; ctx.lineWidth = 34; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.arc(0, -140, 68, Math.PI, 0); ctx.stroke();
  ctx.strokeStyle = '#ffd21f'; ctx.lineWidth = 16;
  ctx.beginPath(); ctx.arc(0, -140, 68, Math.PI, 0); ctx.stroke();
  if (open) {
    ctx.save(); ctx.translate(0, -128); ctx.rotate(-0.28);
    comicShape([[-190, -30], [190, -30], [172, -120], [-172, -120]], '#15934a', 14);
    ctx.restore();
    circle(0, -70, 120, 'rgba(255,230,0,0.55)');
    for (let i = 0; i < 7; i++) {
      const a = -Math.PI / 2 + (i - 3) * 0.3 + Math.sin(t * 2 + i) * 0.05;
      comicShape([[Math.cos(a) * 30, -80 + Math.sin(a) * 30], [Math.cos(a) * 300 - 24, -80 + Math.sin(a) * 300], [Math.cos(a) * 300 + 24, -80 + Math.sin(a) * 300 + 12]], '#ffe600', 8);
    }
  }
  comicShape([[-190, -60], [190, -60], [214, 150], [-214, 150]], '#1aae56', 16);
  comicShape([[-214, 60], [214, 60], [214, 150], [-214, 150]], '#0f7c3c', 14);
  comicShape([[-34, -60], [34, -60], [34, 30], [-34, 30]], '#ffd21f', 10);
  circle(0, 72, 42, '#ffe600', INK, 12);
  boldText('$', 0, 74, 58, { fill: '#7a4a00', stroke: 'rgba(0,0,0,0.2)', strokeW: 2, shadow: false });
  ctx.restore();
}

function comicBell(cx, cy, s, fake, t) {
  ctx.save(); ctx.translate(cx, cy); ctx.rotate(Math.sin(t * 8) * (fake ? 0.05 : 0.12)); ctx.scale(s, s);
  ctx.beginPath();
  ctx.moveTo(-120, 80);
  ctx.bezierCurveTo(-120, -30, -84, -130, 0, -140);
  ctx.bezierCurveTo(84, -130, 120, -30, 120, 80);
  ctx.lineTo(146, 102); ctx.lineTo(-146, 102); ctx.closePath();
  ctx.fillStyle = '#ffd21f'; ctx.fill();
  ctx.strokeStyle = INK; ctx.lineWidth = 16; ctx.lineJoin = 'round'; ctx.stroke();
  circle(0, 128, 30, '#ff8a1f', INK, 12);
  circle(0, -160, 24, '#ff2b2b', INK, 10);
  ctx.restore();
  if (fake) {
    ctx.save(); ctx.translate(cx, cy - 20);
    ctx.strokeStyle = '#ff2b2b'; ctx.lineWidth = 30; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(-130, -130); ctx.lineTo(130, 130); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(130, -130); ctx.lineTo(-130, 130); ctx.stroke();
    ctx.restore();
  }
}

const scenes = {
  arena(beat, lt, st, shot, t, cp, pop) {
    // big money bag / cash + cheering figure + bolts
    star(960, 600, 560 * pop, 400 * pop, 18, cp.accent, t * 0.25, 16);
    comicMoneyBag(760, 560, 1.15 * pop, cp, t, '$');
    for (let i = 0; i < 9; i++) {
      const a = i * TAU / 9 + t * 0.5;
      const x = 760 + Math.cos(a) * (360 + Math.sin(t * 3 + i) * 30);
      const y = 560 + Math.sin(a) * 300;
      ctx.save(); ctx.translate(x, y); ctx.rotate(t * 2 + i);
      comicShape([[-44, -26], [44, -26], [44, 26], [-44, 26]], i % 2 ? '#19c25a' : '#ffe600', 10);
      boldText('$', 0, 2, 42, { fill: i % 2 ? '#ffe600' : '#0a7a33', stroke: INK, strokeW: 4, shadow: false });
      ctx.restore();
    }
    comicFigure(1290, 880, 1.55 * pop, '#1c7dff', /ONE WIN|SPLIT/.test(beat.callout) ? 'flex' : 'cheer', t);
    comicBolt(430, 380, 0.9, '#ffe600', -0.15);
    comicBolt(1470, 350, 0.78, '#ffffff', 0.22);
    confetti(lt, 34, ['#ffe600', '#ff2b2b', '#ffffff', '#1c7dff'], beat.id + 2, { size: 20 });
  },

  stadium(beat, lt, st, shot, t, cp, pop) {
    star(960, 560, 580 * pop, 420 * pop, 20, '#ffffff', t * 0.2, 16);
    comicTrophy(820, 800 * 1, 1.32 * pop, -0.06);
    comicFigure(1340, 880, 1.45 * pop, '#ff2b2b', 'cheer', t);
    // podium blocks
    comicShape([[480, 1000], [920, 1000], [920, 860], [480, 860]], '#1c7dff', 16);
    comicShape([[920, 1000], [1320, 1000], [1320, 900], [920, 900]], '#ffe600', 16);
    boldText('1', 700, 930, 96, { fill: '#ffffff', strokeW: 12 });
    boldText('2', 1120, 950, 80, { fill: '#ff2b2b', strokeW: 12 });
    comicFigure(360, 920, 1.1 * pop, '#1c7dff', 'cheer', t + 0.8);
    confetti(lt, 60, ['#ffe600', '#ff2b2b', '#ffffff', '#19d05a', '#1c7dff'], beat.id + 4, { size: 24 });
    comicBolt(1640, 300, 0.7, '#ffe600', 0.3);
  },

  track(beat, lt, st, shot, t, cp, pop) {
    star(960, 590, 560 * pop, 380 * pop, 16, '#ffe600', -t * 0.2, 16);
    comicStopwatch(690, 540, 250 * pop, t, -0.18);
    comicFigure(1250, 880, 1.55 * pop, '#ff2b2b', 'run', t);
    // speed lines
    for (let i = 0; i < 5; i++) {
      comicShape([[330, 330 + i * 76], [620, 300 + i * 76], [610, 326 + i * 76], [320, 362 + i * 76]], '#1c7dff', 6);
    }
    comicBolt(1560, 340, 0.9, '#ffe600', 0.15);
    // glue puddle under runner
    ctx.beginPath(); ctx.ellipse(1280, 900, 200 * pop, 52, 0, 0, TAU);
    ctx.fillStyle = '#ffe600'; ctx.fill(); ctx.strokeStyle = INK; ctx.lineWidth = 14; ctx.stroke();
    if (/STUCK|GLUE/.test(beat.callout)) {
      pill(1350, 420, 'STUCK!', { size: 76, bg: '#ff2b2b', border: INK, fill: '#ffffff', rot: 0.08, scale: pop });
    }
  },

  hoops(beat, lt, st, shot, t, cp, pop) {
    star(960, 580, 580 * pop, 410 * pop, 18, '#ff8a1f', t * 0.15, 16);
    comicBall(640, 590, 230 * pop, t * 0.5);
    // flame trail
    for (let i = 0; i < 4; i++) {
      const fx = 860 + i * 110, fy = 560 + Math.sin(t * 6 + i) * 60;
      comicShape([[fx, fy - 70], [fx + 130, fy], [fx + 20, fy + 40], [fx + 80, fy + 120], [fx - 50, fy + 30]], i % 2 ? '#ffe600' : '#ff2b2b', 10);
    }
    // hoop ring + net
    ctx.save();
    ctx.strokeStyle = INK; ctx.lineWidth = 32; ctx.beginPath(); ctx.ellipse(1420, 440, 190, 66, 0, 0, TAU); ctx.stroke();
    ctx.strokeStyle = '#ff5a1f'; ctx.lineWidth = 16; ctx.beginPath(); ctx.ellipse(1420, 440, 190, 66, 0, 0, TAU); ctx.stroke();
    ctx.strokeStyle = INK; ctx.lineWidth = 10; ctx.lineCap = 'round';
    for (let i = 0; i <= 8; i++) {
      const x = 1250 + i * 42;
      ctx.beginPath(); ctx.moveTo(x, 470); ctx.lineTo(1300 + i * 30, 610); ctx.stroke();
      if (i < 8) { ctx.beginPath(); ctx.moveTo(x + 42, 470); ctx.lineTo(1300 + i * 30, 610); ctx.stroke(); }
    }
    ctx.restore();
    comicFigure(350, 880, 1.35 * pop, '#1c7dff', 'cheer', t);
    comicBolt(1660, 760, 0.8, '#ffe600', 0.2);
    confetti(lt, 30, ['#ffe600', '#ff7a1f', '#ffffff'], beat.id + 6, { size: 20 });
  },

  vault(beat, lt, st, shot, t, cp, pop) {
    star(960, 590, 580 * pop, 420 * pop, 18, '#ffd21f', t * 0.18, 16);
    const empty = /EMPTY|TINY|ENVELOPE|GOTCHA|PRANK|TICKET/.test(beat.callout);
    if (empty) {
      // big envelope + golden ticket
      ctx.save(); ctx.translate(940, 590); ctx.rotate(-0.08 + Math.sin(t * 2) * 0.02); ctx.scale(1.25 * pop, 1.25 * pop);
      comicShape([[-280, -170], [280, -170], [280, 170], [-280, 170]], '#fff7dc', 18);
      ctx.strokeStyle = INK; ctx.lineWidth = 14; ctx.lineJoin = 'round';
      ctx.beginPath(); ctx.moveTo(-280, -170); ctx.lineTo(0, 40); ctx.lineTo(280, -170); ctx.stroke();
      comicShape([[-170, -110], [170, -110], [170, 70], [-170, 70]], '#ffd21f', 12);
      boldText('TICKET', 0, -20, 86, { fill: '#ff2b2b', strokeW: 12 });
      ctx.restore();
      comicFigure(1480, 880, 1.35 * pop, '#ff2b2b', 'cheer', t);
    } else {
      comicMoneyBag(760, 560, 1.2 * pop, cp, t, '$');
      // coins flying
      for (let i = 0; i < 10; i++) {
        const a = i * 0.63 + t * 0.8;
        const x = 760 + Math.cos(a) * (350 + i * 12);
        const y = 560 + Math.sin(a) * (250 + i * 8);
        circle(x, y, 34 + (i % 3) * 10, '#ffd21f', INK, 10);
        boldText('$', x, y + 2, 42 + (i % 3) * 10, { fill: '#a85a00', stroke: 'rgba(0,0,0,0.2)', strokeW: 2, shadow: false });
      }
      comicFigure(1310, 880, 1.5 * pop, '#1c7dff', 'flex', t);
    }
    confetti(lt, 38, ['#19c25a', '#ffe600', '#ffffff'], beat.id + 8, { size: 22 });
  },

  maze(beat, lt, st, shot, t, cp, pop) {
    star(960, 590, 560 * pop, 400 * pop, 16, '#ffe600', -t * 0.2, 16);
    // flat maze blocks corner
    for (let i = 0; i < 5; i++) {
      comicShape([[130 + i * 88, 760], [200 + i * 88, 760], [200 + i * 88, 900], [130 + i * 88, 900]], '#2f9a46', 12);
    }
    for (let i = 0; i < 4; i++) {
      comicShape([[130, 620 + i * 42], [300, 620 + i * 42], [300, 660 + i * 42], [130, 660 + i * 42]], '#2f9a46', 12);
    }
    comicKey(900, 560, 1.15 * pop, -0.22 + Math.sin(t * 2.2) * 0.05);
    comicFigure(1370, 880, 1.4 * pop, '#ff2b2b', /STUCK|GLUE/.test(beat.callout) ? 'dance' : 'run', t);
    // glue glob
    ctx.beginPath(); ctx.ellipse(1370, 900, 210 * pop, 50, 0, 0, TAU);
    ctx.fillStyle = '#ffe600'; ctx.fill(); ctx.strokeStyle = INK; ctx.lineWidth = 14; ctx.stroke();
    if (/STUCK|GLUE|STATUE/.test(beat.callout)) {
      comicBolt(1450, 360, 0.8, '#ffe600', 0.15);
      pill(1420, 360, 'STUCK!', { size: 72, bg: '#ff2b2b', border: INK, fill: '#fff', rot: 0.06, scale: pop });
    }
  },

  balance(beat, lt, st, shot, t, cp, pop) {
    star(960, 590, 570 * pop, 390 * pop, 16, '#ffe600', t * 0.15, 16);
    // tilted beam
    ctx.save(); ctx.translate(960, 650); ctx.rotate(-0.16 + Math.sin(t * 3.2) * 0.03);
    comicShape([[-640, -36], [640, -36], [640, 36], [-640, 36]], '#ffd21f', 16);
    for (let i = 0; i < 8; i++) comicShape([[-560 + i * 160, -36], [-480 + i * 160, -36], [-510 + i * 160, 36], [-590 + i * 160, 36]], '#ff2b2b', 6);
    ctx.restore();
    // spinning striped foam arm
    ctx.save(); ctx.translate(960, 600); ctx.rotate(t * 3.2);
    comicCapsule(-260, 0, 220, 0, 44, '#ff8a1f', 10);
    ctx.restore();
    comicFigure(1450, 700, 1.25 * pop, '#1c7dff', 'hang', t);
    comicFigure(430, 880, 1.25 * pop, '#ff2b2b', 'cheer', t);
    for (let i = 0; i < 5; i++) {
      const a = t * 2 + i * TAU / 5;
      star(1050 + Math.cos(a) * 240, 330 + Math.sin(a) * 90, 42, 18, 5, '#ffffff', a, 7);
    }
    confetti(lt, 26, ['#ffe600', '#ff7a1f', '#ffffff'], beat.id + 5, { size: 18 });
  },

  mountain(beat, lt, st, shot, t, cp, pop) {
    const fake = /FAKE|PLOT|BELL/.test(beat.callout) && !/REAL|SAFE/.test(beat.callout);
    star(960, 580, 560 * pop, 400 * pop, 16, '#ffe600', t * 0.20, 16);
    // cliff blocks
    const blocks = [[260, 900, 340, 190, '#8d95aa'], [420, 790, 300, 170, '#7c8396'], [560, 690, 250, 150, '#9aa2b8'], [690, 590, 220, 140, '#b0b8cc']];
    for (const [x, y, w, h, col] of blocks) comicShape([[x, y], [x + w, y], [x + w + 28, y + h], [x - 28, y + h]], col, 16);
    // climber
    comicFigure(820, 700, 1.15 * pop, '#1c7dff', 'cheer', t);
    // target bell / safe
    if (fake) {
      comicBell(1330, 500, 1.1 * pop, true, t);
      pill(1340, 790, 'FAKE!', { size: 88, bg: '#ff2b2b', border: INK, fill: '#ffe600', rot: -0.08, scale: pop });
    } else {
      ctx.save(); ctx.translate(1340, 610); ctx.scale(1.05 * pop, 1.05 * pop);
      comicShape([[-220, -190], [220, -190], [250, 170], [-250, 170]], '#e2a72e', 18);
      comicShape([[-180, -140], [180, -140], [204, 130], [-204, 130]], '#ffd21f', 12);
      circle(0, 0, 88, '#8d95aa', INK, 16);
      circle(0, 0, 34, '#2b3248', INK, 12);
      ctx.strokeStyle = INK; ctx.lineWidth = 16; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(70, -70); ctx.stroke();
      ctx.restore();
      comicBell(420, 420, 0.8 * pop, false, t);
    }
    comicBolt(1700, 260, 0.75, '#ffe600', 0.25);
  },

  dome(beat, lt, st, shot, t, cp, pop) {
    star(960, 570, 580 * pop, 410 * pop, 18, '#ffe600', t * 0.15, 16);
    // spotlight cone
    const gr = ctx.createLinearGradient(960, 0, 960, 760);
    gr.addColorStop(0, 'rgba(255,255,255,0.45)');
    gr.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = gr;
    ctx.beginPath(); ctx.moveTo(860, 0); ctx.lineTo(1060, 0); ctx.lineTo(1420, 840); ctx.lineTo(500, 840); ctx.closePath(); ctx.fill();
    const open = /CONFETTI|POP|HOLD ON|LUCK|SKILL|LAST/.test(beat.callout);
    comicBriefcase(960, 660, 1.35 * pop, open, cp, t);
    comicFigure(430, 880, 1.3 * pop, '#ff2b2b', 'sit', t);
    comicFigure(1500, 880, 1.3 * pop, '#1c7dff', 'cheer', t);
    if (open) confetti(lt, 70, ['#ffe600', '#ff2b2b', '#ffffff', '#19d05a', '#1c7dff'], beat.id + 12, { size: 24 });
    comicBolt(1620, 300, 0.7, '#ffe600', 0.22);
  },

  ring(beat, lt, st, shot, t, cp, pop) {
    // split diagonal background panels
    ctx.save();
    ctx.fillStyle = cp.accent;
    ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(1120, 0); ctx.lineTo(760, 1080); ctx.lineTo(0, 1080); ctx.closePath(); ctx.fill();
    ctx.fillStyle = cp.accent2;
    ctx.beginPath(); ctx.moveTo(1120, 0); ctx.lineTo(1920, 0); ctx.lineTo(1920, 1080); ctx.lineTo(760, 1080); ctx.closePath(); ctx.fill();
    ctx.strokeStyle = INK; ctx.lineWidth = 22; ctx.beginPath(); ctx.moveTo(1120, 0); ctx.lineTo(760, 1080); ctx.stroke();
    ctx.restore();
    ctx.fillStyle = halftonePattern(INK, 0.16, 38, 6);
    ctx.fillRect(0, 0, 1920, 1080);
    comicFigure(520, 890, 1.55 * pop, '#ff2b2b', 'flex', t);
    comicFigure(1400, 890, 1.55 * pop, '#ffd21f', 'flex', t + 0.8, true);
    star(960, 520, 230 * pop, 130 * pop, 14, '#ffe600', t * 0.4, 14);
    boldText('VS', 960, 520, 180, { fill: '#ffffff', stroke: INK, strokeW: 26, rot: -0.06, scale: pop });
    comicBolt(960, 260, 0.65, '#ffe600', 0.1);
    confetti(lt, 26, ['#ffe600', '#ffffff', '#ff2b2b', '#1c7dff'], beat.id + 6, { size: 20 });
  },

  lasers(beat, lt, st, shot, t, cp, pop) {
    star(960, 590, 570 * pop, 400 * pop, 18, '#ff2b2b', t * 0.15, 16);
    // diagonal comic laser bars
    for (let i = 0; i < 6; i++) {
      const y = 220 + i * 120 + Math.sin(t * 4 + i) * 26;
      ctx.save(); ctx.translate(960, y); ctx.rotate(-0.12);
      comicShape([[-900, -17], [900, -17], [900, 17], [-900, 17]], i % 2 ? '#ffe600' : '#ffffff', 10);
      comicShape([[-900, -6], [900, -6], [900, 6], [-900, 6]], '#ff2b2b', 4);
      ctx.restore();
    }
    comicFigure(900, 880, 1.55 * pop, '#1c7dff', 'run', t);
    comicBolt(420, 320, 0.85, '#ffe600', -0.25);
    comicBolt(1540, 760, 0.75, '#ffe600', 0.2);
  },

  timer(beat, lt, st, shot, t, cp, pop) {
    star(960, 590, 560 * pop, 400 * pop, 16, '#ffe600', t * 0.2, 16);
    comicStopwatch(820, 580, 290 * pop, t, -0.1);
    comicFigure(1390, 880, 1.35 * pop, '#ff2b2b', 'flex', t);
    comicBolt(360, 360, 0.85, '#ffe600', -0.2);
    for (let i = 0; i < 4; i++) {
      ctx.save(); ctx.translate(1420 + i * 78, 300 + i * 18); ctx.rotate(0.2);
      comicShape([[-36, -16], [36, -16], [36, 16], [-36, 16]], i % 2 ? '#ff2b2b' : '#ffffff', 7);
      ctx.restore();
    }
  },
};

export function drawComic(beat, lt, shot, st, t, calm = false) {
  const cp = CP[beat.palette] || CP.yellow;
  comicBg(cp, t, shot, beat.id);
  const pop = (!calm && shot) ? back(clamp(st / 0.24), 1.7) : 1;
  const fn = scenes[beat.scene] || scenes.arena;
  ctx.save();
  if (!calm) {
    const sh = st < 0.2 ? (1 - st / 0.2) : 0;
    ctx.translate(Math.sin(st * 90) * 14 * sh, Math.cos(st * 74) * 10 * sh);
  }
  fn(beat, lt, st, shot, t, cp, clamp(pop, 0.4, 1.2));
  ctx.restore();
  ctx.setTransform(S, 0, 0, S, 0, 0);
}

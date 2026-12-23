// MrBeast-style canvas film — entry point for the lemo-opuscar renderer.
// Exposes window.DUR, window.READY and window.render(t). Canvas is rendered at
// 1280x720 while every drawing routine works in 1920x1080 design pixels.
import {
  ctx, W, H, DW, DH, S, clamp, TAU,
  drawCallout, drawCutFX, drawVignette, applyTiltShift,
} from './core.js';
import { drawMiniature } from './miniature.js';
import { drawNeon } from './neon.js';
import { drawComic } from './comic.js';
import { drawHost } from './host.js';

const TL = await (await fetch('./timeline.json', { cache: 'no-store' })).json();
const BEATS = TL.beats || [];
let acc = 0;
for (const b of BEATS) {
  b.dur = Number(b.dur) || 3;
  b.start = Number.isFinite(b.start) ? b.start : acc;
  b.end = b.start + b.dur;
  acc = b.end;
}
const DUR = Number(TL.duration) || acc || 3;
// Chunked rendering: video.mjs appends ?start=<canvas seconds>&dur=<chunk seconds>
// so a 20-40+ minute film can be rendered one low-RAM chapter chunk at a time.
const Q = new URLSearchParams(location.search);
const BASE_START = Math.max(0, Number(Q.get('start')) || 0);
const qdur = Q.get('dur');
const BASE_DUR = qdur !== null && Number.isFinite(Number(qdur)) ? Math.max(0, Number(qdur)) : null;
window.DUR = BASE_DUR !== null ? BASE_DUR : DUR;
// calm mode: slow, eased Ken Burns camera and no flashy 1.5s punch cuts
const CALM = TL.calm === true || Q.get('calm') === '1';

await document.fonts.load('120px LilitaOne');
await document.fonts.load('120px "Lilita One"').catch(() => {});
try { await document.fonts.ready; } catch {}
window.READY = true;

let cur = 0;

function extraOverlays(beat, lt, shot, st) {
  // soft dark band so burned-in captions stay readable over the busy diorama
  const g = ctx.createLinearGradient(0, 800, 0, 1080);
  g.addColorStop(0, 'rgba(4,6,12,0)');
  g.addColorStop(0.45, 'rgba(4,6,12,0.26)');
  g.addColorStop(1, 'rgba(4,6,12,0.58)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 800, DW, 280);

  // small persistent bug: day / engine tag, kept out of the way of the callout
  if (beat.badge) {
    ctx.save();
    ctx.font = '46px LilitaOne';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    const label = String(beat.badge).toUpperCase();
    const tw = ctx.measureText(label).width + 54;
    const x = 48, y = 44;
    ctx.fillStyle = 'rgba(8,9,13,0.78)';
    ctx.beginPath();
    ctx.moveTo(x + 14, y);
    ctx.lineTo(x + tw + 14, y);
    ctx.lineTo(x + tw, y + 58);
    ctx.lineTo(x, y + 58);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = beat.visual === 'neon' ? '#00f0ff' : beat.visual === 'comic' ? '#ffe600' : '#ffd21f';
    ctx.lineWidth = 5;
    ctx.stroke();
    ctx.fillStyle = '#ffffff';
    ctx.fillText(label, x + 24, y + 32);
    ctx.restore();
  }

  // shot-1 corner stinger ribbon (pattern-interrupt marker)
  if (shot === 1 && st < 0.95) {
    const k = Math.min(1, st / 0.16);
    const off = (1 - k) * 260;
    ctx.save();
    ctx.translate(1920 - off, 54);
    ctx.rotate(0.03);
    const col = beat.visual === 'neon' ? '#ff2bd6' : beat.visual === 'comic' ? '#ffe600' : '#ffd21f';
    const ink = '#08090d';
    ctx.fillStyle = col;
    ctx.strokeStyle = ink;
    ctx.lineWidth = 6;
    ctx.beginPath();
    ctx.moveTo(-190, -27);
    ctx.lineTo(80, -27);
    ctx.lineTo(54, 27);
    ctx.lineTo(-216, 27);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.font = '42px LilitaOne';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = ink;
    ctx.fillText('CUT!', -68, 1);
    ctx.restore();
  }
}

window.render = function render(t) {
  const localT = clamp(Number(t) || 0, 0, Math.max(0, (BASE_DUR !== null ? BASE_DUR : DUR) - 1e-4));
  const time = clamp(BASE_START + localT, 0, Math.max(0, DUR - 1e-4));
  if (!BEATS.length) {
    ctx.setTransform(S, 0, 0, S, 0, 0);
    ctx.fillStyle = '#08090d';
    ctx.fillRect(0, 0, DW, DH);
    return;
  }
  if (time < BEATS[cur].start) cur = 0;
  while (cur < BEATS.length - 1 && time >= BEATS[cur].end) cur++;
  const beat = BEATS[cur];
  const lt = clamp(time - beat.start, 0, beat.dur);
  const shot = CALM ? 0 : (lt < 1.5 ? 0 : 1);
  const st = shot ? lt - 1.5 : lt;
  // stretch the 3s visual choreography smoothly across a calm beat
  const visLt = CALM ? lt * (3.0 / Math.max(0.4, beat.dur)) : lt;
  const visSt = CALM ? visLt : st;

  // reset any leftover transforms/alpha from the previous frame
  ctx.setTransform(S, 0, 0, S, 0, 0);
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = 'source-over';
  ctx.shadowBlur = 0;
  ctx.shadowColor = 'transparent';

  const visual = beat.visual || 'miniature';
  let zoom;
  if (CALM) {
    // subtle ease-out Ken Burns push + gentle pan, no punch/wobble
    const p = clamp(lt / Math.max(0.001, beat.dur), 0, 1);
    const e = 1 - Math.pow(1 - p, 2.2);
    zoom = 1.018 + 0.032 * e;
    const dir = (Number(beat.id) || 0) % 2 === 0 ? 1 : -1;
    ctx.save();
    ctx.translate(960 + dir * 10 * (p - 0.5), 610 - 6 * e);
    ctx.scale(zoom, zoom);
    ctx.translate(-960, -610);
  } else {
    // dramatic zoom-in punch on every beat and on the 1.5s pattern-interrupt
    const punchIn = shot
      ? 1.10 - 0.10 * clamp(st / 0.34, 0, 1)
      : 1.065 - 0.065 * clamp(lt / 0.32, 0, 1);
    zoom = punchIn * (1 + 0.010 * Math.sin(time * 1.7 + Number(beat.id || 0) * 0.7));
    ctx.save();
    ctx.translate(960, 610);
    ctx.scale(zoom, zoom);
    ctx.translate(-960, -610);
  }
  if (visual === 'miniature') {
    drawMiniature(beat, visLt, shot, visSt, time, CALM);
    applyTiltShift(0.92);
  } else if (visual === 'neon') {
    drawNeon(beat, visLt, shot, visSt, time, CALM);
  } else {
    drawComic(beat, visLt, shot, visSt, time, CALM);
  }
  ctx.restore();

  ctx.setTransform(S, 0, 0, S, 0, 0);
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = 'source-over';
  drawVignette();
  extraOverlays(beat, lt, shot, st);
  drawHost(beat, lt, shot, st, time, CALM);
  drawCutFX(lt, beat, CALM);
  drawCallout(beat, lt, CALM);

  // keep a tiny white-hot edge glint at the exact 1.5s sub-cut (normal mode only)
  if (!CALM && lt >= 1.5 && lt < 1.58) {
    ctx.save();
    ctx.globalAlpha = (1 - (lt - 1.5) / 0.08) * 0.25;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, DW, DH);
    ctx.restore();
  }
};

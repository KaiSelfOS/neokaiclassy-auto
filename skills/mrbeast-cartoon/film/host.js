// MrBeast-style animated host — the central blue-hoodie hero spotlight.
// Drawn over every canvas diorama so the host reacts to every beat with
// exaggerated shock / hype / smirk faces, cash briefcases, timers and bills.
import {
  ctx, clamp, lerp, back, TAU, rgba, boldText, INK, FONT, S,
} from './core.js';

const SKIN = '#f2b27f';
const SKIN_D = '#d98f5f';
const HAIR = '#4a2c1a';
const BEARD = '#382214';
const BEARD_HI = '#5d3b25';
const BLUE = '#1c7dff';
const BLUE_D = '#0b43c9';
const BLUE_L = '#54a6ff';
const YELLOW = '#ffe600';
const WHITE = '#ffffff';
const OUT = '#08090d';
const EXPR = new Set(['shock', 'hype', 'grin', 'serious', 'smirk']);
const PROPS = new Set(['briefcase', 'timer', 'cash', 'mic', 'none']);

export function inferHostExpr(beat) {
  const txt = `${beat.host_expr || ''} ${beat.callout || ''} ${beat.narration || ''}`.toUpperCase();
  if (beat.host_expr && EXPR.has(beat.host_expr)) return beat.host_expr;
  if (/FAKE|TWIST|WAIT|WHAT|NO WAY|IMPOSSIBLE|SHOCK|WRONG|STUCK|DISASTER|OOPS|CANCEL|OVERLOAD|SMOKE|GLITCH|BROKE/.test(txt)) return 'shock';
  if (/WIN|SWISH|INSANE|CRAZY|HYPE|LET'S GO|BOOM|CROWD|GOES WILD|CASH RAIN|UNBELIEVABLE|DUNK|BEEP|VICTORY|CONFETTI|YES!/.test(txt)) return 'hype';
  if (/HMM|EASY|TOO EASY|SMIRK|PRO|SKILL|RULE|SECRET|PLAN|GENIUS/.test(txt)) return 'smirk';
  if (/ROUND|SCORE|TIE|FINAL|WARNING|MUST|NEED/.test(txt)) return 'serious';
  return 'grin';
}

export function inferHostProp(beat) {
  if (beat.host_prop && PROPS.has(beat.host_prop)) return beat.host_prop;
  const txt = `${beat.callout || ''} ${beat.narration || ''}`.toUpperCase();
  if (/TIMER|SECOND|COUNTDOWN|CLOCK|MINUTE|TIME/.test(txt)) return 'timer';
  if (/CASH|PRIZE|MONEY|\$|DOLLAR|GRAND|BRIEFCASE|STACK/.test(txt)) return 'briefcase';
  if (/ROBOT|ANNOUNCE|SAY|SHOUT|CALL/.test(txt)) return 'mic';
  if (/SPLIT|BILL|COIN|RAIN|PAY|KEEP/.test(txt)) return 'cash';
  return ['briefcase', 'timer', 'cash', 'mic', 'none'][Math.abs(Number(beat.id) || 0) % 5];
}

function strokePath(pts, fill, stroke = OUT, lw = 11, close = true) {
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
  if (close) ctx.closePath();
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lw;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.stroke();
  }
}

function curvedBlob(buildPath, fill, stroke = OUT, lw = 11) {
  ctx.beginPath();
  buildPath();
  if (fill) { ctx.fillStyle = fill; ctx.fill(); }
  if (stroke) {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lw;
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    ctx.stroke();
  }
}

function drawSpotlight(t, expr) {
  // hero glow + stage wedge behind the host (design coords)
  const pulse = 1 + 0.035 * Math.sin(t * 4.2);
  const g = ctx.createRadialGradient(255, 760, 40, 255, 760, 470 * pulse);
  g.addColorStop(0, 'rgba(255,230,0,0.30)');
  g.addColorStop(0.42, 'rgba(255,170,40,0.13)');
  g.addColorStop(1, 'rgba(255,230,0,0)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 250, 780, 830);
  // sweeping spotlight beam from the top
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  const bx = Math.sin(t * 0.9) * 28;
  const beam = ctx.createLinearGradient(140, 0, 390 + bx, 1080);
  beam.addColorStop(0, 'rgba(255,255,255,0.16)');
  beam.addColorStop(0.5, 'rgba(255,230,100,0.07)');
  beam.addColorStop(1, 'rgba(255,230,0,0)');
  ctx.fillStyle = beam;
  ctx.beginPath();
  ctx.moveTo(90 + bx, 0);
  ctx.lineTo(360 + bx, 0);
  ctx.lineTo(600, 1080);
  ctx.lineTo(-80, 1080);
  ctx.closePath();
  ctx.fill();
  ctx.restore();
  // stage disc / shadow plate
  ctx.save();
  ctx.beginPath();
  ctx.ellipse(255, 1008, 262, 68, 0, 0, TAU);
  ctx.fillStyle = 'rgba(6,9,18,0.62)';
  ctx.fill();
  ctx.strokeStyle = rgba(expr === 'shock' ? '#ff3b3b' : YELLOW, 0.62);
  ctx.lineWidth = 6;
  ctx.stroke();
  ctx.restore();
  // skewed accent bars hugging the left edge
  ctx.save();
  ctx.translate(34, 360);
  ctx.rotate(-0.10);
  ctx.fillStyle = 'rgba(255,43,43,0.9)';
  ctx.fillRect(0, 0, 26, 250);
  ctx.fillStyle = 'rgba(255,230,0,0.9)';
  ctx.fillRect(36, 22, 16, 228);
  ctx.restore();
  // HOST name plate
  ctx.save();
  ctx.translate(84, 434);
  ctx.rotate(-0.08);
  ctx.fillStyle = INK;
  ctx.strokeStyle = YELLOW;
  ctx.lineWidth = 5;
  ctx.beginPath();
  ctx.moveTo(0, 0); ctx.lineTo(196, 0); ctx.lineTo(180, 50); ctx.lineTo(-16, 50); ctx.closePath();
  ctx.fill(); ctx.stroke();
  ctx.fillStyle = YELLOW;
  ctx.font = `38px ${FONT}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText('HOST CAM', 90, 25);
  ctx.fillStyle = expr === 'shock' ? '#ff2b2b' : '#19d05a';
  ctx.beginPath(); ctx.arc(-2, 25, 10 + 2 * Math.sin(t * 8), 0, TAU); ctx.fill();
  ctx.restore();
}

function drawBody(t, expr) {
  // hoodie torso
  const torso = () => {
    ctx.moveTo(-200, 335);
    ctx.bezierCurveTo(-208, 170, -178, 26, -92, -28);
    ctx.bezierCurveTo(-46, -58, 46, -58, 92, -28);
    ctx.bezierCurveTo(178, 26, 208, 170, 200, 335);
    ctx.closePath();
  };
  const bg = ctx.createLinearGradient(-200, -40, 210, 320);
  bg.addColorStop(0, BLUE_L);
  bg.addColorStop(0.35, BLUE);
  bg.addColorStop(1, BLUE_D);
  curvedBlob(torso, bg, OUT, 13);
  // hood behind neck
  curvedBlob(() => {
    ctx.moveTo(-106, -34);
    ctx.bezierCurveTo(-128, 28, -86, 80, -46, 70);
    ctx.bezierCurveTo(-28, 18, -28, -18, -34, -46);
    ctx.closePath();
  }, BLUE_D, OUT, 10);
  curvedBlob(() => {
    ctx.moveTo(106, -34);
    ctx.bezierCurveTo(128, 28, 86, 80, 46, 70);
    ctx.bezierCurveTo(28, 18, 28, -18, 34, -46);
    ctx.closePath();
  }, BLUE_D, OUT, 10);
  // pocket seam
  curvedBlob(() => {
    ctx.moveTo(-122, 235);
    ctx.lineTo(122, 235);
    ctx.lineTo(156, 318);
    ctx.lineTo(-156, 318);
    ctx.closePath();
  }, 'rgba(5,26,92,0.36)', OUT, 8);
  // chest badge
  ctx.save();
  ctx.translate(0, 118);
  ctx.beginPath(); ctx.arc(0, 0, 55, 0, TAU);
  ctx.fillStyle = YELLOW; ctx.fill();
  ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
  ctx.fillStyle = INK;
  ctx.font = `86px ${FONT}`;
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.fillText('$', 0, 5);
  ctx.restore();
  // drawstrings
  for (const [x0, x1, len] of [[-32, -42, 132], [32, 42, 118]]) {
    ctx.strokeStyle = OUT; ctx.lineWidth = 12; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(x0, -18); ctx.lineTo(x1, len); ctx.stroke();
    ctx.strokeStyle = WHITE; ctx.lineWidth = 6;
    ctx.beginPath(); ctx.moveTo(x0, -18); ctx.lineTo(x1, len); ctx.stroke();
    ctx.fillStyle = YELLOW;
    ctx.beginPath(); ctx.arc(x1, len + 6, 9, 0, TAU); ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 4; ctx.stroke();
  }
  // shoulder highlight
  ctx.strokeStyle = 'rgba(160,215,255,0.65)';
  ctx.lineWidth = 9; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(-168, 58); ctx.quadraticCurveTo(-118, -2, -48, -32); ctx.stroke();
  // rim light right edge of hoodie
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  ctx.strokeStyle = 'rgba(255,230,0,0.78)';
  ctx.lineWidth = 11; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(186, 80); ctx.quadraticCurveTo(204, 180, 196, 325); ctx.stroke();
  ctx.restore();
}

function drawHead(t, expr, lt, shockT) {
  // neck
  curvedBlob(() => {
    ctx.roundRect ? ctx.roundRect(-38, -58, 76, 78, 22) : ctx.rect(-38, -58, 76, 78);
  }, SKIN_D, OUT, 11);
  // ears
  for (const sx of [-1, 1]) {
    ctx.beginPath();
    ctx.ellipse(sx * 116, -166, 24, 36, sx * 0.12, 0, TAU);
    ctx.fillStyle = SKIN; ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 11; ctx.stroke();
    ctx.strokeStyle = SKIN_D; ctx.lineWidth = 6;
    ctx.beginPath(); ctx.arc(sx * 118, -164, 12, sx > 0 ? -1.4 : 1.7, sx > 0 ? 1.4 : 4.7); ctx.stroke();
  }
  // head shape
  const hg = ctx.createRadialGradient(-42, -236, 20, 0, -170, 188);
  hg.addColorStop(0, '#ffd0a4');
  hg.addColorStop(0.55, SKIN);
  hg.addColorStop(1, '#e29565');
  curvedBlob(() => {
    ctx.ellipse(0, -178, 112, 132, 0, 0, TAU);
  }, hg, OUT, 13);
  // hair mass
  curvedBlob(() => {
    ctx.moveTo(-112, -196);
    ctx.bezierCurveTo(-122, -270, -72, -328, -6, -324);
    ctx.bezierCurveTo(44, -336, 104, -302, 114, -220);
    ctx.bezierCurveTo(118, -196, 108, -180, 100, -188);
    ctx.bezierCurveTo(92, -238, 62, -258, 32, -264);
    ctx.bezierCurveTo(6, -238, -20, -252, -42, -262);
    ctx.bezierCurveTo(-70, -248, -96, -226, -100, -186);
    ctx.closePath();
  }, HAIR, OUT, 12);
  // hair swoop highlight
  ctx.strokeStyle = '#8a5a34'; ctx.lineWidth = 12; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(-52, -296); ctx.quadraticCurveTo(10, -322, 68, -286); ctx.stroke();
  ctx.lineWidth = 7;
  ctx.beginPath(); ctx.moveTo(-86, -258); ctx.quadraticCurveTo(-40, -292, 8, -286); ctx.stroke();

  // beard (full jaw + chin)
  const beard = () => {
    ctx.moveTo(-112, -184);
    ctx.bezierCurveTo(-122, -108, -104, -24, -44, 4);
    ctx.bezierCurveTo(-16, 18, 16, 18, 44, 4);
    ctx.bezierCurveTo(104, -24, 122, -108, 112, -184);
    ctx.bezierCurveTo(108, -142, 96, -102, 74, -84);
    ctx.bezierCurveTo(44, -58, -44, -58, -74, -84);
    ctx.bezierCurveTo(-96, -102, -108, -142, -112, -184);
    ctx.closePath();
  };
  const bgg = ctx.createLinearGradient(0, -100, 0, 20);
  bgg.addColorStop(0, '#4a2c1b');
  bgg.addColorStop(0.6, BEARD);
  bgg.addColorStop(1, '#28160d');
  curvedBlob(beard, bgg, OUT, 12);
  // beard texture strands
  ctx.strokeStyle = BEARD_HI; ctx.lineWidth = 6; ctx.lineCap = 'round';
  for (const [x0, y0, x1, y1] of [[-80, -66, -62, -22], [-48, -40, -36, -6], [0, -30, 0, -4], [46, -42, 36, -8], [80, -68, 62, -24]]) {
    ctx.beginPath(); ctx.moveTo(x0, y0); ctx.quadraticCurveTo((x0 + x1) / 2 + 4, (y0 + y1) / 2, x1, y1); ctx.stroke();
  }
  // cheek lit sides
  ctx.fillStyle = 'rgba(255,180,130,0.35)';
  ctx.beginPath(); ctx.ellipse(-66, -150, 24, 16, -0.3, 0, TAU); ctx.fill();
  ctx.beginPath(); ctx.ellipse(66, -150, 24, 16, 0.3, 0, TAU); ctx.fill();

  // eyes / brows
  const eyeY = -198;
  const brows = {
    shock: { y: -252, rot: [-0.16, 0.16], arch: 24 },
    hype: { y: -238, rot: [-0.30, 0.30], arch: -10 },
    grin: { y: -236, rot: [-0.12, 0.12], arch: 12 },
    smirk: { y: -234, rot: [-0.06, 0.24], arch: -4 },
    serious: { y: -224, rot: [0.24, -0.24], arch: -16 },
  }[expr] || { y: -236, rot: [-0.1, 0.1], arch: 8 };
  for (const side of [-1, 1]) {
    const ex = side * 43;
    const eyeR = expr === 'shock' ? [34, 40] : expr === 'hype' ? [30, 25] : expr === 'serious' ? [28, 21] : [29, 29];
    // eye white
    ctx.beginPath(); ctx.ellipse(ex, eyeY, eyeR[0], eyeR[1], 0, 0, TAU);
    ctx.fillStyle = WHITE; ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 9; ctx.stroke();
    // iris/pupil
    const jx = expr === 'shock' ? Math.sin(t * 17) * 3 : 0;
    const jy = expr === 'shock' ? -2 : 2;
    const pr = expr === 'shock' ? 11 : 13;
    ctx.beginPath(); ctx.arc(ex + jx + side * 2, eyeY + jy, pr, 0, TAU);
    ctx.fillStyle = '#1b2236'; ctx.fill();
    ctx.beginPath(); ctx.arc(ex + jx + side * 2 - 4, eyeY + jy - 5, 4.5, 0, TAU);
    ctx.fillStyle = WHITE; ctx.fill();
    // upper lid for hype/serious
    if (expr === 'hype' || expr === 'serious') {
      ctx.strokeStyle = OUT; ctx.lineWidth = 8; ctx.lineCap = 'round';
      ctx.beginPath(); ctx.moveTo(ex - eyeR[0] + 2, eyeY - 4); ctx.quadraticCurveTo(ex, eyeY - eyeR[1] - 3, ex + eyeR[0] - 2, eyeY - 4); ctx.stroke();
    }
    // eyebrow
    ctx.save();
    ctx.translate(ex, brows.y);
    ctx.rotate(side * brows.rot[side < 0 ? 0 : 1]);
    ctx.strokeStyle = '#2d1a10'; ctx.lineWidth = 16; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(-26, brows.arch * 0.45); ctx.quadraticCurveTo(0, -brows.arch * 0.5 - 4, 26, brows.arch * 0.45); ctx.stroke();
    ctx.restore();
  }
  // nose
  ctx.strokeStyle = '#a35f3e'; ctx.lineWidth = 8; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.beginPath(); ctx.moveTo(-4, -190); ctx.quadraticCurveTo(-12, -152, -18, -136); ctx.quadraticCurveTo(0, -125, 20, -136); ctx.stroke();
  ctx.fillStyle = 'rgba(255,255,255,0.34)';
  ctx.beginPath(); ctx.ellipse(-4, -172, 7, 14, -0.2, 0, TAU); ctx.fill();
  // moustache
  curvedBlob(() => {
    ctx.moveTo(-62, -116);
    ctx.quadraticCurveTo(-26, -138, 0, -126);
    ctx.quadraticCurveTo(26, -138, 62, -116);
    ctx.quadraticCurveTo(30, -104, 0, -112);
    ctx.quadraticCurveTo(-30, -104, -62, -116);
    ctx.closePath();
  }, '#302016', OUT, 9);

  // mouth / expression
  if (expr === 'shock') {
    const o = 1 + 0.07 * Math.sin(t * 20);
    ctx.beginPath(); ctx.ellipse(0, -72, 42 * o, 48 * o, 0, 0, TAU);
    ctx.fillStyle = '#2a0c12'; ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 11; ctx.stroke();
    // upper teeth
    curvedBlob(() => {
      ctx.moveTo(-30, -108); ctx.quadraticCurveTo(0, -116, 30, -108);
      ctx.lineTo(26, -90); ctx.quadraticCurveTo(0, -82, -26, -90); ctx.closePath();
    }, WHITE, OUT, 6);
    // tongue
    ctx.beginPath(); ctx.ellipse(0, -38, 24, 14, 0, 0, TAU);
    ctx.fillStyle = '#ff6d7d'; ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 5; ctx.stroke();
  } else if (expr === 'hype') {
    curvedBlob(() => {
      ctx.moveTo(-64, -104);
      ctx.quadraticCurveTo(0, -92, 64, -104);
      ctx.bezierCurveTo(58, -30, 26, -2, 0, -2);
      ctx.bezierCurveTo(-26, -2, -58, -30, -64, -104);
      ctx.closePath();
    }, '#2a0c12', OUT, 10);
    // big upper teeth
    curvedBlob(() => {
      ctx.moveTo(-52, -97); ctx.quadraticCurveTo(0, -88, 52, -97);
      ctx.lineTo(46, -66); ctx.quadraticCurveTo(0, -57, -46, -66); ctx.closePath();
    }, WHITE, OUT, 5);
    // tongue
    ctx.beginPath(); ctx.ellipse(0, -28, 34, 18, 0, 0, TAU);
    ctx.fillStyle = '#ff6d7d'; ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 6; ctx.stroke();
  } else if (expr === 'grin') {
    ctx.strokeStyle = OUT; ctx.lineWidth = 12; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(-44, -82); ctx.quadraticCurveTo(0, -48, 44, -82); ctx.stroke();
    ctx.strokeStyle = WHITE; ctx.lineWidth = 6;
    ctx.beginPath(); ctx.moveTo(-32, -78); ctx.quadraticCurveTo(0, -55, 32, -78); ctx.stroke();
  } else if (expr === 'smirk') {
    ctx.strokeStyle = OUT; ctx.lineWidth = 12; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(-34, -74); ctx.quadraticCurveTo(12, -54, 48, -86); ctx.stroke();
    ctx.strokeStyle = WHITE; ctx.lineWidth = 5;
    ctx.beginPath(); ctx.moveTo(-20, -72); ctx.quadraticCurveTo(10, -60, 34, -80); ctx.stroke();
  } else {
    ctx.strokeStyle = OUT; ctx.lineWidth = 12; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(-38, -72); ctx.quadraticCurveTo(0, -64, 38, -72); ctx.stroke();
  }
  // cheek creases for hype/shock
  if (expr === 'hype' || expr === 'shock') {
    ctx.strokeStyle = rgba('#a35f3e', 0.75); ctx.lineWidth = 6; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(-86, -118); ctx.quadraticCurveTo(-98, -102, -92, -88); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(86, -118); ctx.quadraticCurveTo(98, -102, 92, -88); ctx.stroke();
  }
  // sweat drops when shocked
  if (expr === 'shock') {
    for (const [sx, ph] of [[-122, 0], [118, 1.7]]) {
      const drop = ((t * 1.6 + ph) % 1);
      const x = sx + Math.sin(t * 7 + ph) * 7;
      const y = -258 + drop * 74;
      ctx.save();
      ctx.globalAlpha = 1 - drop * 0.7;
      ctx.translate(x, y);
      ctx.rotate(sx < 0 ? -0.35 : 0.35);
      ctx.beginPath(); ctx.moveTo(0, -16); ctx.quadraticCurveTo(13, 4, 0, 15); ctx.quadraticCurveTo(-13, 4, 0, -16); ctx.closePath();
      ctx.fillStyle = '#a8ecff'; ctx.fill();
      ctx.strokeStyle = '#2e7fb5'; ctx.lineWidth = 5; ctx.stroke();
      ctx.restore();
    }
  }
  // rim light on right side of face + hair (signature animated contrast)
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  ctx.strokeStyle = 'rgba(255,214,90,0.92)';
  ctx.lineWidth = 13; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.ellipse(0, -178, 111, 131, 0, -0.72, 0.48); ctx.stroke();
  ctx.strokeStyle = 'rgba(0,240,255,0.42)';
  ctx.lineWidth = 8;
  ctx.beginPath(); ctx.ellipse(0, -178, 111, 131, 0, 2.36, 3.66); ctx.stroke();
  ctx.restore();
}

function drawProp(prop, t, lt, expr) {
  if (prop === 'briefcase') {
    // arm + sleeve reaching right
    ctx.strokeStyle = OUT; ctx.lineWidth = 46; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(146, 68); ctx.lineTo(192, 170); ctx.stroke();
    ctx.strokeStyle = BLUE; ctx.lineWidth = 32;
    ctx.beginPath(); ctx.moveTo(146, 68); ctx.lineTo(192, 170); ctx.stroke();
    ctx.save();
    ctx.translate(165, 118);
    ctx.rotate(0.12 + Math.sin(t * 6) * 0.05);
    // handle
    ctx.strokeStyle = OUT; ctx.lineWidth = 15; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.arc(58, -2, 34, Math.PI, 0); ctx.stroke();
    ctx.strokeStyle = YELLOW; ctx.lineWidth = 7;
    ctx.beginPath(); ctx.arc(58, -2, 34, Math.PI, 0); ctx.stroke();
    // case body
    ctx.beginPath(); ctx.roundRect(0, 8, 154, 112, 18);
    const bg = ctx.createLinearGradient(0, 0, 154, 120);
    bg.addColorStop(0, '#2be070'); bg.addColorStop(0.6, '#19b85a'); bg.addColorStop(1, '#0d7a3a');
    ctx.fillStyle = bg; ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 11; ctx.stroke();
    // bands
    ctx.fillStyle = YELLOW;
    ctx.fillRect(40, 8, 16, 112); ctx.fillRect(96, 8, 16, 112);
    ctx.strokeStyle = OUT; ctx.lineWidth = 5;
    ctx.strokeRect(40, 8, 16, 112); ctx.strokeRect(96, 8, 16, 112);
    // clasp + dollar
    ctx.fillStyle = WHITE; ctx.beginPath(); ctx.arc(76, 22, 12, 0, TAU); ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 5; ctx.stroke();
    boldText('$', 76, 74, 74, { fill: YELLOW, stroke: OUT, strokeW: 9, shadow: false });
    ctx.restore();
    // hand holding handle
    ctx.beginPath(); ctx.arc(214, 154, 27, 0, TAU);
    ctx.fillStyle = SKIN; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
  } else if (prop === 'timer') {
    ctx.strokeStyle = OUT; ctx.lineWidth = 46; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(146, 72); ctx.lineTo(196, 150); ctx.stroke();
    ctx.strokeStyle = BLUE; ctx.lineWidth = 32;
    ctx.beginPath(); ctx.moveTo(146, 72); ctx.lineTo(196, 150); ctx.stroke();
    ctx.save();
    ctx.translate(160, 78);
    ctx.rotate(0.08 + Math.sin(t * 9) * 0.04);
    // stopwatch
    ctx.beginPath(); ctx.arc(0, 0, 74, 0, TAU);
    ctx.fillStyle = '#f8fbff'; ctx.fill();
    ctx.strokeStyle = OUT; ctx.lineWidth = 14; ctx.stroke();
    ctx.beginPath(); ctx.arc(0, 0, 59, 0, TAU);
    ctx.strokeStyle = '#ff2b2b'; ctx.lineWidth = 9; ctx.stroke();
    ctx.fillStyle = YELLOW; ctx.fillRect(-18, -96, 36, 24);
    ctx.strokeStyle = OUT; ctx.lineWidth = 9; ctx.strokeRect(-18, -96, 36, 24);
    // ticks
    ctx.strokeStyle = OUT;
    for (let i = 0; i < 12; i++) {
      const a = i * TAU / 12;
      ctx.lineWidth = i % 3 === 0 ? 6 : 3;
      ctx.beginPath(); ctx.moveTo(Math.cos(a) * 44, Math.sin(a) * 44); ctx.lineTo(Math.cos(a) * 54, Math.sin(a) * 54); ctx.stroke();
    }
    // hand
    const ha = t * 2.4;
    ctx.strokeStyle = '#ff2b2b'; ctx.lineWidth = 9; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(Math.cos(ha) * 40, Math.sin(ha) * 40); ctx.stroke();
    ctx.fillStyle = OUT; ctx.beginPath(); ctx.arc(0, 0, 10, 0, TAU); ctx.fill();
    // countdown text plate
    const secs = Math.max(0, 10 - Math.floor(lt * 3.1));
    ctx.translate(0, 108);
    ctx.beginPath(); ctx.roundRect(-64, -25, 128, 50, 12);
    ctx.fillStyle = INK; ctx.fill(); ctx.strokeStyle = YELLOW; ctx.lineWidth = 6; ctx.stroke();
    ctx.fillStyle = YELLOW; ctx.font = `40px ${FONT}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(`00:${String(secs).padStart(2, '0')}`, 0, 3);
    ctx.restore();
    ctx.beginPath(); ctx.arc(222, 146, 27, 0, TAU);
    ctx.fillStyle = SKIN; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
  } else if (prop === 'cash') {
    ctx.strokeStyle = OUT; ctx.lineWidth = 46; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(150, 92); ctx.lineTo(205, 138); ctx.stroke();
    ctx.strokeStyle = BLUE; ctx.lineWidth = 30;
    ctx.beginPath(); ctx.moveTo(150, 92); ctx.lineTo(205, 138); ctx.stroke();
    ctx.save();
    ctx.translate(154, 104);
    for (let i = -2; i <= 2; i++) {
      ctx.save();
      ctx.translate(38, 22);
      ctx.rotate(i * 0.24 + Math.sin(t * 4 + i) * 0.03);
      ctx.beginPath(); ctx.roundRect(0, -24, 118, 52, 12);
      const bg = ctx.createLinearGradient(0, -24, 118, 28);
      bg.addColorStop(0, '#38e07a'); bg.addColorStop(1, '#12934a');
      ctx.fillStyle = bg; ctx.fill();
      ctx.strokeStyle = OUT; ctx.lineWidth = 8; ctx.stroke();
      ctx.strokeStyle = 'rgba(255,255,255,0.75)'; ctx.lineWidth = 4;
      ctx.strokeRect(10, -15, 98, 34);
      ctx.fillStyle = YELLOW; ctx.font = `36px ${FONT}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('$', 62, 4);
      ctx.restore();
    }
    ctx.beginPath(); ctx.arc(44, 46, 28, 0, TAU);
    ctx.fillStyle = SKIN; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
    ctx.restore();
  } else if (prop === 'mic') {
    ctx.strokeStyle = OUT; ctx.lineWidth = 44; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(146, 85); ctx.lineTo(192, 126); ctx.stroke();
    ctx.strokeStyle = BLUE; ctx.lineWidth = 30;
    ctx.beginPath(); ctx.moveTo(146, 85); ctx.lineTo(192, 126); ctx.stroke();
    ctx.save();
    ctx.translate(186, 118);
    ctx.rotate(-0.55);
    ctx.beginPath(); ctx.roundRect(-20, -26, 42, 112, 18);
    ctx.fillStyle = '#2b3550'; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
    ctx.beginPath(); ctx.arc(1, -30, 42, 0, TAU);
    ctx.fillStyle = '#d7deee'; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
    ctx.strokeStyle = '#8793ad'; ctx.lineWidth = 4;
    for (let y = -56; y <= -6; y += 16) { ctx.beginPath(); ctx.moveTo(-32, y); ctx.lineTo(34, y); ctx.stroke(); }
    ctx.fillStyle = YELLOW; ctx.fillRect(-22, 20, 46, 16);
    ctx.restore();
    ctx.beginPath(); ctx.arc(202, 138, 27, 0, TAU);
    ctx.fillStyle = SKIN; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
  } else {
    // free hand giving a thumbs-up / open gesture
    ctx.strokeStyle = OUT; ctx.lineWidth = 44; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(150, 86); ctx.lineTo(190, 156); ctx.stroke();
    ctx.strokeStyle = BLUE; ctx.lineWidth = 30;
    ctx.beginPath(); ctx.moveTo(150, 86); ctx.lineTo(190, 156); ctx.stroke();
    ctx.beginPath(); ctx.ellipse(202, 180, 30, 34, 0.2, 0, TAU);
    ctx.fillStyle = SKIN; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
    ctx.beginPath(); ctx.roundRect(206, 128, 26, 56, 13);
    ctx.fillStyle = SKIN; ctx.fill(); ctx.strokeStyle = OUT; ctx.lineWidth = 10; ctx.stroke();
  }
}

export function drawHost(beat, lt, shot, st, time, calm = false) {
  const expr = inferHostExpr(beat);
  const prop = inferHostProp(beat);
  // bounce / zoom punch on every 1.5s sub-cut (calm: gentle idle only)
  const hopBase = calm
    ? (expr === 'hype' ? Math.sin(time * 4.2) * 5 : expr === 'shock' ? Math.sin(time * 9) * 1.4 : Math.sin(time * 2.4) * 2.5)
    : (expr === 'hype' ? Math.abs(Math.sin(time * 8.5)) * 14 : expr === 'shock' ? Math.sin(time * 26) * 2.4 : Math.sin(time * 3.2) * 4);
  const pop = (!calm && shot) ? lerp(1.16, 1.0, back(clamp(st / 0.30), 1.8)) : 1;
  const pulse = 1 + (calm ? 0.006 : 0.012) * Math.sin(time * (calm ? 4.5 : 9));
  const sc = pop * pulse * (expr === 'shock' && !calm ? 1.035 : 1.0);
  const shake = calm ? 0 : (expr === 'shock' ? Math.sin(time * 47) * 3.2 : st < 0.22 ? Math.sin(st * 96) * 6 * (1 - st / 0.22) : 0);

  drawSpotlight(time, expr);

  ctx.save();
  ctx.translate(255 + shake, 795 - hopBase);
  ctx.scale(sc, sc);
  ctx.rotate(calm ? Math.sin(time * 2.1) * 0.006 : (expr === 'hype' ? Math.sin(time * 7.5) * 0.018 : expr === 'shock' ? Math.sin(time * 30) * 0.008 : 0));

  // subtle contact shadow under the host
  ctx.beginPath();
  ctx.ellipse(0, 232, 190, 26, 0, 0, TAU);
  ctx.fillStyle = 'rgba(0,0,0,0.25)';
  ctx.fill();

  drawBody(time, expr);
  drawHead(time, expr, lt, 0);
  drawProp(prop, time, lt, expr);

  // extra shock burst lines around the head
  if (!calm && expr === 'shock' && (lt < 0.35 || (st < 0.3 && shot))) {
    ctx.save();
    ctx.translate(0, -190);
    ctx.strokeStyle = 'rgba(255,230,0,0.9)';
    ctx.lineWidth = 12; ctx.lineCap = 'round';
    for (let i = 0; i < 10; i++) {
      const a = i * TAU / 10 + Math.sin(time * 5) * 0.12;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * 176, Math.sin(a) * 188);
      ctx.lineTo(Math.cos(a) * 230, Math.sin(a) * 246);
      ctx.stroke();
    }
    ctx.restore();
  }
  ctx.restore();

  // reset transform before the next overlay (callouts, flash, etc.)
  ctx.setTransform(S, 0, 0, S, 0, 0);
  ctx.globalAlpha = 1;
  ctx.globalCompositeOperation = 'source-over';
}

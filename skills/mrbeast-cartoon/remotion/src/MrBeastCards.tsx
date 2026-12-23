import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';
import { CARDS, FPS } from './cards.generated';

export type Card = {
  type: string;
  title: string;
  sub?: string;
  tag?: string;
  kicker?: string;
  accent?: string;
  frames?: number;
};

export type CardsFile = {
  fps: number;
  cards: Card[];
};

const FONT = "'LilitaOne', 'DejaVu Sans', 'Liberation Sans', sans-serif";
const INK = '#08090d';
const YELLOW = '#ffe600';
const RED = '#ff2b2b';
const GREEN = '#19d05a';
const BLUE = '#1c7dff';
const WHITE = '#ffffff';
const CYAN = '#00f0ff';

const clamp = (x: number, a = 0, b = 1) => Math.max(a, Math.min(b, x));
const frac = (x: number) => x - Math.floor(x);
const rnd = (i: number, salt = 0) => frac(Math.sin(i * 127.1 + salt * 311.7) * 43758.5453);

const outlineText = (
  text: string,
  size: number,
  color: string,
  stroke = 16,
  extra: React.CSSProperties = {},
  shadow = true,
): React.ReactNode => (
  <div
    style={{
      position: 'relative',
      display: 'inline-block',
      fontFamily: FONT,
      fontSize: size,
      lineHeight: 0.92,
      letterSpacing: '-0.025em',
      whiteSpace: 'nowrap',
      textAlign: 'center',
      ...extra,
    }}
  >
    {stroke > 0 ? (
      <span
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          color: INK,
          WebkitTextStroke: `${stroke}px ${INK}`,
          zIndex: 0,
        }}
      >
        {text}
      </span>
    ) : null}
    <span
      style={{
        position: 'relative',
        zIndex: 1,
        color,
        textShadow: shadow ? '0px 12px 0px rgba(0,0,0,0.55)' : undefined,
      }}
    >
      {text}
    </span>
  </div>
);

const fitSize = (title: string, max = 260): number => {
  const n = Math.max(5, title.length);
  return Math.min(max, Math.max(104, Math.floor((1540 / n) * 1.62)));
};

const HostAvatar: React.FC<{ expr?: 'shock' | 'hype' | 'grin' | 'smirk'; size?: number; style?: React.CSSProperties }> = ({
  expr = 'hype',
  size = 420,
  style,
}) => {
  const mouth =
    expr === 'shock' ? (
      <ellipse cx={130} cy={282} rx={32} ry={38} fill="#2a0c12" stroke={INK} strokeWidth={9} />
    ) : expr === 'hype' ? (
      <>
        <path d="M78 262 Q130 274 182 262 Q170 330 130 334 Q90 330 78 262Z" fill="#2a0c12" stroke={INK} strokeWidth={9} />
        <path d="M92 270 Q130 278 168 270 L162 294 Q130 300 98 294Z" fill={WHITE} stroke={INK} strokeWidth={4} />
        <ellipse cx={130} cy={318} rx={22} ry={11} fill="#ff6d7d" stroke={INK} strokeWidth={4} />
      </>
    ) : (
      <path d="M92 276 Q130 304 168 276" fill="none" stroke={INK} strokeWidth={10} strokeLinecap="round" />
    );
  return (
    <svg width={size} height={size * 1.06} viewBox="0 0 260 276" style={style}>
      {/* blue hoodie shoulders */}
      <path d="M18 276 Q10 196 48 168 Q82 146 130 146 Q178 146 212 168 Q250 196 242 276Z" fill={BLUE} stroke={INK} strokeWidth={11} />
      <path d="M200 182 Q230 210 232 276" fill="none" stroke={YELLOW} strokeWidth={9} strokeLinecap="round" opacity={0.9} />
      <path d="M92 150 Q130 186 168 150" fill="none" stroke="#0b43c9" strokeWidth={12} />
      {/* neck + head */}
      <rect x={108} y={128} width={44} height={46} rx={15} fill="#d98f5f" stroke={INK} strokeWidth={9} />
      <ellipse cx={130} cy={96} rx={74} ry={84} fill="#f2b27f" stroke={INK} strokeWidth={10} />
      {/* hair */}
      <path d="M56 84 Q48 20 92 6 Q132 -10 172 10 Q204 28 204 88 Q194 56 170 48 Q132 60 104 44 Q74 56 56 84Z" fill="#4a2c1a" stroke={INK} strokeWidth={10} />
      {/* ears */}
      <ellipse cx={54} cy={98} rx={15} ry={22} fill="#f2b27f" stroke={INK} strokeWidth={9} />
      <ellipse cx={206} cy={98} rx={15} ry={22} fill="#f2b27f" stroke={INK} strokeWidth={9} />
      {/* beard */}
      <path d="M56 96 Q54 168 94 182 Q130 194 166 182 Q206 168 204 96 Q192 138 166 148 Q130 164 94 148 Q68 138 56 96Z" fill="#382214" stroke={INK} strokeWidth={10} />
      {/* eyes */}
      <ellipse cx={102} cy={86} rx={20} ry={expr === 'shock' ? 25 : 19} fill={WHITE} stroke={INK} strokeWidth={8} />
      <ellipse cx={158} cy={86} rx={20} ry={expr === 'shock' ? 25 : 19} fill={WHITE} stroke={INK} strokeWidth={8} />
      <circle cx={102 + (expr === 'shock' ? 2 : 0)} cy={expr === 'shock' ? 84 : 89} r={expr === 'shock' ? 7 : 9} fill="#1b2236" />
      <circle cx={158 + (expr === 'shock' ? 2 : 0)} cy={expr === 'shock' ? 84 : 89} r={expr === 'shock' ? 7 : 9} fill="#1b2236" />
      <circle cx={99} cy={expr === 'shock' ? 80 : 85} r={3} fill={WHITE} />
      <circle cx={155} cy={expr === 'shock' ? 80 : 85} r={3} fill={WHITE} />
      {/* brows */}
      <path d={expr === 'shock' ? 'M78 50 Q100 36 122 50' : 'M78 60 Q100 46 122 56'} fill="none" stroke="#2d1a10" strokeWidth={10} strokeLinecap="round" />
      <path d={expr === 'shock' ? 'M138 50 Q160 36 182 50' : 'M138 56 Q160 46 182 60'} fill="none" stroke="#2d1a10" strokeWidth={10} strokeLinecap="round" />
      {/* nose + moustache */}
      <path d="M126 110 Q120 126 134 126" fill="none" stroke="#a35f3e" strokeWidth={6} strokeLinecap="round" />
      <path d="M86 160 Q108 144 130 152 Q152 144 174 160 Q150 170 130 162 Q110 170 86 160Z" fill="#302016" stroke={INK} strokeWidth={7} />
      {mouth}
      {/* rim light */}
      <path d="M198 52 Q206 98 196 146" fill="none" stroke={YELLOW} strokeWidth={8} strokeLinecap="round" opacity={0.95} />
      <path d="M62 58 Q54 92 60 128" fill="none" stroke={CYAN} strokeWidth={5} strokeLinecap="round" opacity={0.6} />
      {/* chest $ badge */}
      <circle cx={130} cy={224} r={28} fill={YELLOW} stroke={INK} strokeWidth={7} />
      <text x={130} y={238} textAnchor="middle" fontFamily={FONT} fontSize={46} fill={INK}>$</text>
    </svg>
  );
};

const Corners: React.FC<{ color?: string }> = ({ color = YELLOW }) => (
  <>
    <div style={{ position: 'absolute', left: 26, top: 24, width: 170, height: 14, background: color, transform: 'skewX(-18deg)' }} />
    <div style={{ position: 'absolute', right: 26, bottom: 24, width: 170, height: 14, background: color, transform: 'skewX(-18deg)' }} />
    <div style={{ position: 'absolute', left: 26, top: 24, width: 14, height: 86, background: color, transform: 'skewY(-18deg)' }} />
    <div style={{ position: 'absolute', right: 26, bottom: 24, width: 14, height: 86, background: color, transform: 'skewY(-18deg)' }} />
  </>
);

const TopBar: React.FC<{ card: Card; pulse?: number }> = ({ card, pulse = 1 }) => (
  <>
    <div
      style={{
        position: 'absolute',
        left: 70,
        top: 56,
        background: RED,
        color: WHITE,
        fontFamily: FONT,
        fontSize: 42,
        letterSpacing: '0.04em',
        padding: '12px 34px 10px',
        transform: `skewX(-10deg) scale(${pulse})`,
        boxShadow: `10px 8px 0 ${INK}`,
        border: `5px solid ${INK}`,
      }}
    >
      {card.kicker || 'MRBEAST STYLE'}
    </div>
    <div
      style={{
        position: 'absolute',
        right: 70,
        top: 56,
        background: YELLOW,
        color: INK,
        fontFamily: FONT,
        fontSize: 46,
        padding: '10px 32px 8px',
        transform: 'skewX(10deg)',
        boxShadow: `10px 8px 0 ${INK}`,
        border: `5px solid ${INK}`,
      }}
    >
      {card.tag || 'DAY 3'}
    </div>
  </>
);

const Confetti: React.FC<{ frame: number; count?: number; colors?: string[]; seed?: number }> = ({
  frame,
  count = 34,
  colors = [YELLOW, RED, WHITE, GREEN, BLUE],
  seed = 1,
}) => {
  const items: React.ReactNode[] = [];
  for (let i = 0; i < count; i++) {
    const start = Math.floor(rnd(i, seed) * 16);
    const t = (frame - start) / 46;
    if (t < 0 || t > 1.25) continue;
    const x = rnd(i, seed + 1) * 100;
    const drift = (rnd(i, seed + 2) - 0.5) * 360 * t;
    const y = -80 + t * 1220;
    const rot = rnd(i, seed + 3) * 720 * t + 18 * t;
    const w = 16 + rnd(i, seed + 4) * 26;
    const col = colors[i % colors.length];
    items.push(
      <div
        key={i}
        style={{
          position: 'absolute',
          left: `${x}%`,
          top: y,
          width: w,
          height: w * (0.3 + rnd(i, seed + 5) * 0.5),
          background: col,
          border: `3px solid ${INK}`,
          transform: `translateX(${drift}px) rotate(${rot}deg)`,
          opacity: t > 1.05 ? Math.max(0, 1.25 - t) * 4 : 1,
        }}
      />,
    );
  }
  return <AbsoluteFill style={{ overflow: 'hidden', pointerEvents: 'none' }}>{items}</AbsoluteFill>;
};

const CashSlam: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const slam = spring({ frame: f, fps, config: { damping: 11, stiffness: 170, mass: 0.75 } });
  const subIn = spring({ frame: Math.max(0, f - 10), fps, config: { damping: 13, stiffness: 160, mass: 0.8 } });
  const scale = interpolate(slam, [0, 1], [3.4, 1]);
  const rot = interpolate(slam, [0, 1], [-12, -1.8]);
  const shake = f < 16 ? Math.sin(f * 2.9) * 22 * (1 - f / 16) : 0;
  const ring = interpolate(f, [0, 28], [0.1, 2.6], { extrapolateRight: 'clamp' });
  const ringOp = interpolate(f, [0, 8, 28], [0, 0.9, 0], { extrapolateRight: 'clamp' });
  const billWave = Math.sin(f * 0.28) * 7;
  const titleSize = fitSize(card.title, 285);
  const sub = (card.sub || 'LAST ONE STANDING KEEPS IT').toUpperCase();
  return (
    <AbsoluteFill style={{ background: 'radial-gradient(circle at 50% 44%, #145c31 0%, #082817 48%, #03110a 100%)', overflow: 'hidden' }}>
      {/* diagonal money stripes */}
      {Array.from({ length: 18 }).map((_, i) => (
        <div
          key={i}
          style={{
            position: 'absolute',
            left: -400 + i * 180 + ((f * 3.2) % 180),
            top: -260,
            width: 58,
            height: 1700,
            background: i % 2 ? 'rgba(25,208,90,0.10)' : 'rgba(255,230,0,0.06)',
            transform: 'rotate(22deg)',
          }}
        />
      ))}
      <div
        style={{
          position: 'absolute',
          left: '50%',
          top: '46%',
          width: 900,
          height: 900,
          marginLeft: -450,
          marginTop: -450,
          borderRadius: '50%',
          border: `26px solid ${YELLOW}`,
          transform: `scale(${ring})`,
          opacity: ringOp,
          boxShadow: `0 0 80px ${YELLOW}`,
        }}
      />
      {/* flying cash stacks at both sides */}
      {[-1, 1].map((side) =>
        Array.from({ length: 4 }).map((_, i) => (
          <div
            key={`${side}-${i}`}
            style={{
              position: 'absolute',
              left: side < 0 ? 60 + i * 34 : 1860 - i * 34 - 320,
              top: 540 + i * 52 + billWave * (i % 2 ? 1 : -1),
              width: 320,
              height: 150,
              background: `linear-gradient(135deg, #1fbb5a 0%, #148b40 100%)`,
              border: `12px solid ${INK}`,
              borderRadius: 16,
              transform: `rotate(${side * (8 + i * 3)}deg)`,
              boxShadow: `12px 14px 0 rgba(0,0,0,0.5)`,
            }}
          >
            <div style={{ position: 'absolute', inset: 18, border: '5px dashed rgba(255,255,255,0.55)', borderRadius: 8 }} />
            <div
              style={{
                position: 'absolute',
                inset: 0,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#ffef9a',
                fontFamily: FONT,
                fontSize: 76,
              }}
            >
              $
            </div>
          </div>
        )),
      )}
      <TopBar card={card} pulse={1 + 0.04 * Math.sin(f * 0.4)} />
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', transform: `translate(${shake}px, ${-36 + shake * 0.4}px)` }}>
        <div style={{ transform: `scale(${scale}) rotate(${rot}deg)` }}>
          {outlineText(card.title.toUpperCase(), titleSize, YELLOW, Math.round(titleSize * 0.085), {}, true)}
        </div>
        <div
          style={{
            marginTop: 44,
            transform: `translateY(${(1 - subIn) * 90}px) scale(${0.8 + 0.2 * subIn})`,
            opacity: subIn,
            background: INK,
            color: WHITE,
            border: `8px solid ${YELLOW}`,
            padding: '20px 52px 14px',
            fontFamily: FONT,
            fontSize: 58,
            letterSpacing: '0.02em',
            boxShadow: `12px 12px 0 ${RED}`,
            maxWidth: 1580,
            textAlign: 'center',
          }}
        >
          {sub}
        </div>
      </AbsoluteFill>
      <div
        style={{
          position: 'absolute',
          left: 0,
          right: 0,
          bottom: 0,
          height: 76,
          background: `repeating-linear-gradient(-45deg, ${YELLOW} 0 44px, ${INK} 44px 88px)`,
          backgroundPositionX: f * 5,
          borderTop: `8px solid ${INK}`,
        }}
      />
      <Confetti frame={f} count={42} colors={[YELLOW, GREEN, WHITE, '#b6ff5c', '#ffd75e']} seed={11} />
      <Corners />
    </AbsoluteFill>
  );
};

const VsSplit: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const left = spring({ frame: f, fps, config: { damping: 13, stiffness: 170, mass: 0.75 } });
  const right = spring({ frame: Math.max(0, f - 2), fps, config: { damping: 13, stiffness: 170, mass: 0.75 } });
  const vs = spring({ frame: Math.max(0, f - 7), fps, config: { damping: 9, stiffness: 190, mass: 0.6 } });
  const parts = card.title.split(/\s+vs\s+|\s+VS\s+/i);
  const leftT = (parts[0] || '$1').trim().toUpperCase();
  const rightT = (parts[1] || '$250,000').trim().toUpperCase();
  // each fighter title must stay inside its ~900px panel (no edge clipping)
  const fitVs = (t: string) => Math.min(212, Math.max(92, Math.floor(720 / (Math.max(2, t.length) * 0.56))));
  const sizeL = fitVs(leftT);
  const sizeR = fitVs(rightT);
  const pulse = 1 + 0.02 * Math.sin(f * 0.35);
  return (
    <AbsoluteFill style={{ background: '#0b0d14', overflow: 'hidden' }}>
      {/* left red panel */}
      <div
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          width: 1010,
          height: 1080,
          background: `linear-gradient(135deg, #ff3b3b 0%, #d40d22 100%)`,
          transform: `translateX(${(left - 1) * 1120}px)`,
          borderRight: `18px solid ${INK}`,
        }}
      >
        <div
          style={{
            position: 'absolute',
            inset: 0,
            opacity: 0.22,
            backgroundImage: `radial-gradient(circle, ${INK} 22%, transparent 24%)`,
            backgroundSize: '30px 30px',
          }}
        />
        <div style={{ position: 'absolute', left: 50, top: 330, width: 790, textAlign: 'center' }}>
          {outlineText(leftT, sizeL, WHITE, Math.round(sizeL * 0.085), { transform: `rotate(-4deg) scale(${pulse})`, whiteSpace: 'nowrap' as const })}
        </div>
        <div style={{ position: 'absolute', left: 120, bottom: 116, fontFamily: FONT, fontSize: 68, color: YELLOW, WebkitTextStroke: `6px ${INK}`, transform: 'rotate(-3deg)' }}>
          {card.sub ? card.sub.split('|')[0].trim() : 'THE BEGINNER'}
        </div>
      </div>
      {/* right blue panel */}
      <div
        style={{
          position: 'absolute',
          right: 0,
          top: 0,
          width: 1010,
          height: 1080,
          background: `linear-gradient(135deg, #2a8cff 0%, #0b43c9 100%)`,
          transform: `translateX(${(1 - right) * 1120}px)`,
          borderLeft: `18px solid ${INK}`,
        }}
      >
        <div
          style={{
            position: 'absolute',
            inset: 0,
            opacity: 0.22,
            backgroundImage: `radial-gradient(circle, ${INK} 22%, transparent 24%)`,
            backgroundSize: '30px 30px',
          }}
        />
        <div style={{ position: 'absolute', left: 210, top: 330, width: 750, textAlign: 'center' }}>
          {outlineText(rightT, sizeR, YELLOW, Math.round(sizeR * 0.085), { transform: `rotate(4deg) scale(${pulse})`, whiteSpace: 'nowrap' as const })}
        </div>
        <div style={{ position: 'absolute', right: 120, bottom: 116, fontFamily: FONT, fontSize: 68, color: WHITE, WebkitTextStroke: `6px ${INK}`, transform: 'rotate(3deg)' }}>
          {card.sub ? (card.sub.split('|')[1] || 'THE WINNER').trim() : 'THE WINNER'}
        </div>
      </div>
      {/* white diagonal slash */}
      <div
        style={{
          position: 'absolute',
          left: 880,
          top: -140,
          width: 150,
          height: 1400,
          background: WHITE,
          transform: 'rotate(8deg)',
          borderLeft: `16px solid ${INK}`,
          borderRight: `16px solid ${INK}`,
        }}
      />
      {/* VS badge */}
      <div
        style={{
          position: 'absolute',
          left: '50%',
          top: '47%',
          transform: `translate(-50%, -50%) rotate(${-8 + Math.sin(f * 0.3) * 2}deg) scale(${0.2 + 0.8 * vs})`,
          background: YELLOW,
          border: `16px solid ${INK}`,
          borderRadius: '50%',
          width: 300,
          height: 300,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          boxShadow: `16px 18px 0 ${INK}, 0 0 60px rgba(255,230,0,0.6)`,
        }}
      >
        <div style={{ fontFamily: FONT, fontSize: 178, color: INK, marginTop: -10 }}>VS</div>
      </div>
      <TopBar card={card} />
      <Confetti frame={f} count={26} colors={[WHITE, YELLOW, RED, BLUE]} seed={23} />
    </AbsoluteFill>
  );
};

const NumberRoll: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const targetMatch = card.title.replace(/,/g, '').match(/\d+(?:\.\d+)?/);
  const target = targetMatch ? Number(targetMatch[0]) : 10;
  const progress = interpolate(f, [3, 26], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const eased = 1 - Math.pow(1 - progress, 3);
  const current = Math.round(target * eased);
  const locked = f >= 26;
  const lockPulse = locked ? 1 + 0.08 * Math.max(0, 1 - (f - 26) / 7) : 1;
  const bar = spring({ frame: Math.max(0, f - 2), fps, config: { damping: 14, stiffness: 140, mass: 0.8 } });
  const display = card.title.replace(/\d[\d,]*(?:\.\d+)?/, current.toLocaleString('en-US'));
  const size = fitSize(display, 280);
  const shake = f >= 26 && f < 34 ? Math.sin(f * 3.4) * 12 * (1 - (f - 26) / 8) : 0;
  const roll = !locked ? (rnd(current + f, 4) - 0.5) * 5 : 0;
  return (
    <AbsoluteFill style={{ background: `linear-gradient(180deg, #10131d 0%, #05070c 100%)`, overflow: 'hidden' }}>
      {/* caution bands */}
      <div
        style={{
          position: 'absolute',
          left: -100,
          right: -100,
          top: 0,
          height: 150,
          background: `repeating-linear-gradient(-45deg, ${YELLOW} 0 62px, ${INK} 62px 124px)`,
          backgroundPositionX: f * 6,
          borderBottom: `12px solid ${INK}`,
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: -100,
          right: -100,
          bottom: 0,
          height: 150,
          background: `repeating-linear-gradient(-45deg, ${YELLOW} 0 62px, ${INK} 62px 124px)`,
          backgroundPositionX: -f * 6,
          borderTop: `12px solid ${INK}`,
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: 120,
          right: 120,
          top: 250,
          height: 420,
          borderRadius: 36,
          border: `12px solid ${locked ? GREEN : '#3b4256'}`,
          background: 'rgba(255,255,255,0.04)',
          boxShadow: locked ? `0 0 80px rgba(25,208,90,0.45)` : undefined,
        }}
      />
      <div style={{ position: 'absolute', left: 0, right: 0, top: 300, textAlign: 'center' }}>
        <div style={{ transform: `translateX(${shake}px) rotate(${roll}deg) scale(${lockPulse})` }}>
          {outlineText(display, size, locked ? YELLOW : WHITE, Math.round(size * 0.075), {}, true)}
        </div>
      </div>
      {/* progress bar */}
      <div style={{ position: 'absolute', left: 160, right: 160, top: 760, height: 58, background: '#1a1f2e', border: `8px solid ${INK}`, boxShadow: `10px 10px 0 ${INK}`, overflow: 'hidden' }}>
        <div style={{ width: `${Math.min(100, (current / Math.max(1, target)) * 100)}%`, height: '100%', background: `linear-gradient(90deg, ${GREEN}, ${YELLOW})` }} />
      </div>
      <div
        style={{
          position: 'absolute',
          left: 0,
          right: 0,
          top: 852,
          textAlign: 'center',
          transform: `scale(${0.7 + 0.3 * bar})`,
          opacity: clamp(bar * 1.6),
        }}
      >
        <span
          style={{
            display: 'inline-block',
            background: locked ? GREEN : RED,
            color: locked ? INK : WHITE,
            border: `8px solid ${INK}`,
            boxShadow: `12px 12px 0 ${INK}`,
            padding: '18px 54px 12px',
            fontFamily: FONT,
            fontSize: 64,
            transform: 'skewX(-8deg)',
          }}
        >
          {(card.sub || 'GET READY...').toUpperCase()}
        </span>
      </div>
      <TopBar card={card} />
    </AbsoluteFill>
  );
};

const ComicBurst: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const pop = spring({ frame: f, fps, config: { damping: 8, stiffness: 190, mass: 0.7 } });
  const subPop = spring({ frame: Math.max(0, f - 9), fps, config: { damping: 12, stiffness: 170, mass: 0.7 } });
  const scale = interpolate(pop, [0, 1], [0.2, 1]);
  const rot = interpolate(pop, [0, 1], [-28, -5]);
  const raysAng = f * 0.55;
  const titleSize = fitSize(card.title, 250);
  const burstPts = 24;
  const star = [];
  for (let i = 0; i < burstPts * 2; i++) {
    const a = (i / (burstPts * 2)) * Math.PI * 2;
    const r = i % 2 === 0 ? 470 : 330;
    star.push(`${Math.cos(a) * r},${Math.sin(a) * r}`);
  }
  return (
    <AbsoluteFill style={{ background: YELLOW, overflow: 'hidden' }}>
      <AbsoluteFill
        style={{
          background: `repeating-conic-gradient(from ${raysAng}deg at 50% 50%, ${RED} 0deg 11deg, ${YELLOW} 11deg 22deg, ${BLUE} 22deg 33deg, ${YELLOW} 33deg 44deg)`,
          opacity: 0.9,
        }}
      />
      <AbsoluteFill
        style={{
          backgroundImage: `radial-gradient(circle, ${INK} 21%, transparent 23%)`,
          backgroundSize: '26px 26px',
          opacity: 0.18,
        }}
      />
      {/* speed lines */}
      {Array.from({ length: 28 }).map((_, i) => {
        const a = (i / 28) * Math.PI * 2 + rnd(i, 5) * 0.1;
        const r0 = 300 + rnd(i, 6) * 120;
        const r1 = 760 + rnd(i, 7) * 260;
        return (
          <div
            key={i}
            style={{
              position: 'absolute',
              left: 960 + Math.cos(a) * (r0 + (f * 40) % 90),
              top: 540 + Math.sin(a) * (r0 + (f * 40) % 90),
              width: r1 - r0,
              height: 10 + rnd(i, 8) * 14,
              background: INK,
              transform: `rotate(${(a * 180) / Math.PI}deg)`,
              transformOrigin: 'left center',
              opacity: 0.75,
            }}
          />
        );
      })}
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center' }}>
        <svg width={1120} height={1120} viewBox="-560 -560 1120 1120" style={{ position: 'absolute', transform: `rotate(${f * 0.8}deg) scale(${0.7 + 0.3 * pop})` }}>
          <polygon points={star.join(' ')} fill={WHITE} stroke={INK} strokeWidth={22} />
          <polygon points={star.join(' ')} fill="none" stroke={RED} strokeWidth={7} transform="scale(0.9)" />
        </svg>
        <div style={{ transform: `rotate(${rot}deg) scale(${scale}) translateY(-10px)` }}>
          {outlineText(card.title.toUpperCase(), titleSize, RED, Math.round(titleSize * 0.1), { fontStyle: 'italic' }, true)}
        </div>
      </AbsoluteFill>
      {/* comic caption box */}
      <div
        style={{
          position: 'absolute',
          right: 90,
          top: 200,
          background: WHITE,
          border: `10px solid ${INK}`,
          boxShadow: `14px 14px 0 ${INK}`,
          padding: '18px 34px 12px',
          fontFamily: FONT,
          fontSize: 54,
          color: INK,
          transform: `rotate(5deg) scale(${subPop})`,
          opacity: subPop,
          maxWidth: 560,
          textAlign: 'center',
        }}
      >
        {(card.sub || 'KA-CHING!').toUpperCase()}
      </div>
      <div
        style={{
          position: 'absolute',
          left: 70,
          bottom: 110,
          background: BLUE,
          color: WHITE,
          border: `10px solid ${INK}`,
          boxShadow: `12px 12px 0 ${INK}`,
          padding: '16px 38px 10px',
          fontFamily: FONT,
          fontSize: 66,
          transform: `rotate(${-6 + Math.sin(f * 0.35) * 2}deg) scale(${0.85 + 0.15 * subPop})`,
          WebkitTextStroke: `3px ${INK}`,
        }}
      >
        {(card.kicker || 'BOOM!').toUpperCase()}
      </div>
      <TopBar card={card} />
      <Corners color={INK} />
    </AbsoluteFill>
  );
};

const WarningCard: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const pop = spring({ frame: f, fps, config: { damping: 10, stiffness: 180, mass: 0.75 } });
  const subPop = spring({ frame: Math.max(0, f - 10), fps, config: { damping: 12, stiffness: 160, mass: 0.8 } });
  const flash = f < 5 ? (f % 2 === 0 ? 0.85 : 0) : 0;
  const pulse = 1 + 0.025 * Math.sin(f * 0.45);
  const size = fitSize(card.title, 240);
  const shift = (f * 7) % 180;
  return (
    <AbsoluteFill style={{ background: '#0a0a0c', overflow: 'hidden' }}>
      <div
        style={{
          position: 'absolute',
          left: -200,
          right: -200,
          top: -150,
          height: 1400,
          background: `repeating-linear-gradient(-45deg, ${YELLOW} 0 78px, ${INK} 78px 156px)`,
          backgroundPositionX: shift,
          opacity: 0.95,
        }}
      />
      <AbsoluteFill style={{ background: 'radial-gradient(circle at 50% 50%, rgba(0,0,0,0.12) 0%, rgba(0,0,0,0.72) 78%)' }} />
      <div
        style={{
          position: 'absolute',
          left: 110,
          right: 110,
          top: 190,
          bottom: 150,
          background: INK,
          border: `18px solid ${YELLOW}`,
          boxShadow: `0 0 0 14px ${INK}, 0 0 100px rgba(255,230,0,0.35)`,
          transform: `scale(${pulse}) rotate(${-0.6}deg)`,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          overflow: 'hidden',
        }}
      >
        {/* hazard strip inside top/bottom */}
        <div style={{ position: 'absolute', left: 0, right: 0, top: 0, height: 46, background: `repeating-linear-gradient(-45deg, ${YELLOW} 0 34px, ${INK} 34px 68px)`, backgroundPositionX: -shift }} />
        <div style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 46, background: `repeating-linear-gradient(-45deg, ${YELLOW} 0 34px, ${INK} 34px 68px)`, backgroundPositionX: shift }} />
        <div style={{ position: 'absolute', left: 0, right: 0, top: 90, textAlign: 'center', color: WHITE, fontFamily: FONT, fontSize: 56, letterSpacing: '0.14em', opacity: 0.85 }}>
          {(card.kicker || 'WARNING').toUpperCase()}
        </div>
        <div style={{ transform: `scale(${interpolate(pop, [0, 1], [1.9, 1])}) rotate(-2deg)`, marginTop: 40 }}>
          {outlineText(card.title.toUpperCase(), size, YELLOW, Math.round(size * 0.075), {}, true)}
        </div>
        <div
          style={{
            marginTop: 42,
            transform: `scale(${subPop})`,
            opacity: subPop,
            background: RED,
            color: WHITE,
            border: `8px solid ${WHITE}`,
            padding: '18px 54px 12px',
            fontFamily: FONT,
            fontSize: 62,
            transformOrigin: 'center',
            boxShadow: `0 10px 0 rgba(0,0,0,0.5)`,
            textAlign: 'center',
            maxWidth: 1350,
          }}
        >
          {(card.sub || 'LAST ONE WINS $100,000').toUpperCase()}
        </div>
      </div>
      {flash > 0 ? <AbsoluteFill style={{ background: WHITE, opacity: flash }} /> : null}
      <TopBar card={card} />
    </AbsoluteFill>
  );
};

const CtaCard: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const pop = spring({ frame: f, fps, config: { damping: 10, stiffness: 180, mass: 0.75 } });
  const arrow = Math.sin(f * 0.5) * 22;
  const pul = 1 + 0.04 * Math.sin(f * 0.42);
  const size = fitSize(card.title || 'SUBSCRIBE', 250);
  return (
    <AbsoluteFill style={{ background: 'radial-gradient(circle at 50% 45%, #2b0c0c 0%, #100507 52%, #040203 100%)', overflow: 'hidden' }}>
      {Array.from({ length: 12 }).map((_, i) => (
        <div
          key={i}
          style={{
            position: 'absolute',
            left: '50%',
            top: '50%',
            width: 1600,
            height: 10,
            background: i % 2 ? 'rgba(255,43,43,0.28)' : 'rgba(255,230,0,0.16)',
            transform: `rotate(${i * 15 + f * 0.5}deg)`,
            transformOrigin: '0 50%',
          }}
        />
      ))}
      <TopBar card={card} />
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', transform: 'translateY(-20px)' }}>
        <div style={{ transform: `scale(${interpolate(pop, [0, 1], [2.3, 1]) * pul}) rotate(-2deg)` }}>
          {outlineText((card.title || 'SUBSCRIBE').toUpperCase(), size, YELLOW, Math.round(size * 0.08), {}, true)}
        </div>
        <div
          style={{
            marginTop: 44,
            display: 'flex',
            alignItems: 'center',
            gap: 28,
            background: RED,
            border: `10px solid ${WHITE}`,
            boxShadow: `14px 16px 0 ${INK}, 0 0 55px rgba(255,43,43,0.55)`,
            padding: '20px 58px 14px',
            transform: 'rotate(-1.5deg)',
          }}
        >
          <div style={{ fontFamily: FONT, fontSize: 72, color: WHITE }}>{(card.sub || 'TAG @MRBEAST').toUpperCase()}</div>
          <div style={{ fontFamily: FONT, fontSize: 86, color: YELLOW, transform: `translateX(${arrow}px)` }}>➜</div>
        </div>
        <div style={{ marginTop: 42, fontFamily: FONT, fontSize: 46, color: WHITE, letterSpacing: '0.08em', opacity: 0.85 }}>
          {(card.kicker || 'NEW CHALLENGE EVERY DAY').toUpperCase()}
        </div>
      </AbsoluteFill>
      <Confetti frame={f} count={30} colors={[RED, YELLOW, WHITE]} seed={37} />
      <Corners color={RED} />
    </AbsoluteFill>
  );
};

const ScoreboardCard: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const pop = spring({ frame: f, fps, config: { damping: 12, stiffness: 175, mass: 0.75 } });
  const hostIn = spring({ frame: Math.max(0, f - 8), fps, config: { damping: 10, stiffness: 160, mass: 0.8 } });
  const nums = (card.title.match(/\d+/g) || ['0', '0']).slice(0, 2);
  const leftScore = nums[0] ?? '0';
  const rightScore = nums[1] ?? '0';
  const subs = (card.sub || 'THE PRO|THE CHALLENGERS').split('|');
  const leftName = (subs[0] || 'THE PRO').trim().toUpperCase();
  const rightName = (subs[1] || 'THE CHALLENGERS').trim().toUpperCase();
  const leadLeft = Number(leftScore) >= Number(rightScore);
  const pulse = 1 + 0.035 * Math.sin(f * 0.45);
  return (
    <AbsoluteFill style={{ background: 'linear-gradient(160deg, #10162a 0%, #070a13 58%, #180a0c 100%)', overflow: 'hidden' }}>
      {Array.from({ length: 18 }).map((_, i) => (
        <div key={i} style={{ position: 'absolute', left: '50%', top: '46%', width: 1900, height: 12, background: i % 2 ? 'rgba(255,230,0,0.16)' : 'rgba(255,43,43,0.14)', transform: `rotate(${i * 10 + f * 0.35}deg)`, transformOrigin: '0 50%' }} />
      ))}
      <div style={{ position: 'absolute', left: 70, top: 132, width: 1780, height: 600, display: 'flex', alignItems: 'stretch', gap: 24, transform: `scale(${0.82 + 0.18 * pop})` }}>
        {[
          { name: leftName, score: leftScore, col: '#ff2b2b', dark: '#9e0c18', left: true, lead: leadLeft },
          { name: rightName, score: rightScore, col: BLUE, dark: '#0b43c9', left: false, lead: !leadLeft },
        ].map((side, idx) => (
          <div key={idx} style={{ position: 'relative', flex: 1, background: `linear-gradient(150deg, ${side.col} 0%, ${side.dark} 100%)`, border: `12px solid ${INK}`, boxShadow: `16px 18px 0 ${INK}`, overflow: 'hidden', transform: `translateX(${(side.left ? -1 : 1) * (1 - pop) * 320}px)` }}>
            <div style={{ position: 'absolute', inset: 0, backgroundImage: `radial-gradient(circle, rgba(8,9,13,0.26) 22%, transparent 24%)`, backgroundSize: '30px 30px' }} />
            <div style={{ position: 'absolute', left: 0, right: 0, top: 34, textAlign: 'center', fontFamily: FONT, fontSize: 62, color: side.lead ? YELLOW : WHITE, WebkitTextStroke: `6px ${INK}`, letterSpacing: '0.03em' }}>
              {side.name}
            </div>
            <div style={{ position: 'absolute', left: 0, right: 0, top: 122, textAlign: 'center', fontFamily: FONT, fontSize: 330, lineHeight: 0.9, color: side.lead ? YELLOW : WHITE, WebkitTextStroke: `20px ${INK}`, transform: `scale(${side.lead ? pulse : 1})` }}>
              {side.score}
            </div>
            {side.lead ? <div style={{ position: 'absolute', right: 26, bottom: 24, background: YELLOW, color: INK, fontFamily: FONT, fontSize: 52, padding: '12px 34px 8px', border: `8px solid ${INK}`, transform: 'rotate(-4deg)', boxShadow: `8px 8px 0 ${INK}` }}>LEADING!</div> : null}
          </div>
        ))}
      </div>
      <div style={{ position: 'absolute', left: '50%', top: 430, transform: `translate(-50%, -50%) scale(${0.25 + 0.75 * pop}) rotate(${Math.sin(f * 0.28) * 4}deg)`, width: 230, height: 230, borderRadius: '50%', background: YELLOW, border: `14px solid ${INK}`, boxShadow: `14px 16px 0 ${INK}`, display: 'flex', alignItems: 'center', justifyContent: 'center', fontFamily: FONT, fontSize: 122, color: INK }}>
        VS
      </div>
      <div style={{ position: 'absolute', left: 70, bottom: 30, transform: `translateY(${(1 - hostIn) * 380}px) scale(${0.8 + 0.2 * hostIn}) rotate(-3deg)` }}>
        <HostAvatar expr={leadLeft ? 'smirk' : 'shock'} size={350} />
      </div>
      <div style={{ position: 'absolute', right: 90, bottom: 92, background: INK, border: `10px solid ${YELLOW}`, boxShadow: `12px 14px 0 ${INK}`, padding: '22px 48px 14px', transform: `rotate(2deg) scale(${0.8 + 0.2 * hostIn})`, fontFamily: FONT, fontSize: 72, color: YELLOW }}>
        {(card.kicker || 'SCOREBOARD').toUpperCase()}
      </div>
      <TopBar card={card} />
      <Confetti frame={f} count={28} colors={[YELLOW, RED, BLUE, WHITE]} seed={51} />
    </AbsoluteFill>
  );
};

const CashCounterCard: React.FC<{ card: Card; f: number; fps: number }> = ({ card, f, fps }) => {
  const targetMatch = card.title.replace(/,/g, '').match(/\d+(?:\.\d+)?/);
  const target = targetMatch ? Number(targetMatch[0]) : 100000;
  const progress = interpolate(f, [3, 27], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const eased = 1 - Math.pow(1 - progress, 3);
  const current = Math.round(target * eased);
  const locked = f >= 27;
  const lockPulse = locked ? 1 + 0.08 * Math.max(0, 1 - (f - 27) / 8) : 1;
  const topIn = spring({ frame: f, fps, config: { damping: 11, stiffness: 170, mass: 0.7 } });
  const labelIn = spring({ frame: Math.max(0, f - 8), fps, config: { damping: 11, stiffness: 165, mass: 0.75 } });
  const prefix = card.title.trim().startsWith('$') ? '$' : '';
  const display = prefix + current.toLocaleString('en-US');
  const displaySize = fitSize(display, 255);
  const wobble = !locked ? (rnd(current + f, 9) - 0.5) * 6 : 0;
  return (
    <AbsoluteFill style={{ background: 'radial-gradient(circle at 68% 45%, #0f5c32 0%, #072515 48%, #030d08 100%)', overflow: 'hidden' }}>
      {Array.from({ length: 22 }).map((_, i) => {
        const t = ((f * 0.035 + i * 0.137) % 1);
        const x = 280 + rnd(i, 4) * 1560;
        const y = -120 + t * 1320;
        return (
          <div key={i} style={{ position: 'absolute', left: x, top: y, width: 150, height: 74, borderRadius: 10, background: 'linear-gradient(135deg, #2ee078 0%, #108b46 100%)', border: `6px solid ${INK}`, transform: `rotate(${rnd(i, 7) * 360 + f * 5}deg)`, opacity: 0.85, boxShadow: `6px 8px 0 rgba(0,0,0,0.4)` }}>
            <div style={{ position: 'absolute', inset: 8, border: '3px dashed rgba(255,255,255,0.55)', borderRadius: 6 }} />
          </div>
        );
      })}
      <div style={{ position: 'absolute', inset: 0, backgroundImage: `radial-gradient(circle, rgba(255,230,0,0.16) 2px, transparent 3px)`, backgroundSize: '30px 30px', opacity: 0.5 }} />
      <div style={{ position: 'absolute', left: 600, top: 248, width: 1240, height: 470, borderRadius: 40, border: `14px solid ${locked ? YELLOW : '#4f6b5c'}`, background: 'rgba(3,12,8,0.72)', boxShadow: locked ? `0 0 100px rgba(255,230,0,0.45), 18px 20px 0 ${INK}` : `18px 20px 0 ${INK}`, transform: `scale(${0.82 + 0.18 * topIn})` }} />
      <div style={{ position: 'absolute', left: 610, top: 318, width: 1220, textAlign: 'center', transform: `scale(${lockPulse}) rotate(${wobble * 0.4}deg)` }}>
        {outlineText(display, displaySize, locked ? YELLOW : WHITE, Math.round(displaySize * 0.08), {}, true)}
      </div>
      <div style={{ position: 'absolute', left: 640, top: 570, width: 1160, height: 56, border: `8px solid ${INK}`, background: '#0a1c12', boxShadow: `10px 10px 0 ${INK}`, overflow: 'hidden' }}>
        <div style={{ width: `${Math.min(100, (current / Math.max(1, target)) * 100)}%`, height: '100%', background: `linear-gradient(90deg, #19d05a, ${YELLOW})` }} />
      </div>
      <div style={{ position: 'absolute', left: 420, top: 745, transform: `scale(${0.8 + 0.2 * labelIn})`, transformOrigin: 'left top' }}>
        <span style={{ display: 'inline-block', background: locked ? YELLOW : RED, color: INK, fontFamily: FONT, fontSize: 76, border: `10px solid ${INK}`, boxShadow: `14px 14px 0 ${INK}`, padding: '20px 56px 13px', transform: 'skewX(-8deg)' }}>
          {(card.sub || 'CASH PRIZE').toUpperCase()}
        </span>
      </div>
      <div style={{ position: 'absolute', left: 40, bottom: 10, transform: `translateY(${(1 - topIn) * 420}px) rotate(-3deg)` }}>
        <HostAvatar expr={locked ? 'hype' : 'shock'} size={430} />
      </div>
      <TopBar card={card} />
    </AbsoluteFill>
  );
};

const cardFor = (card: Card, f: number, fps: number) => {
  switch (card.type) {
    case 'vs-split':
      return <VsSplit card={card} f={f} fps={fps} />;
    case 'number-roll':
      return <NumberRoll card={card} f={f} fps={fps} />;
    case 'comic-burst':
      return <ComicBurst card={card} f={f} fps={fps} />;
    case 'warning':
      return <WarningCard card={card} f={f} fps={fps} />;
    case 'cta':
      return <CtaCard card={card} f={f} fps={fps} />;
    case 'scoreboard':
      return <ScoreboardCard card={card} f={f} fps={fps} />;
    case 'cash-counter':
      return <CashCounterCard card={card} f={f} fps={fps} />;
    case 'cash-slam':
    default:
      return <CashSlam card={card} f={f} fps={fps} />;
  }
};

export const MrBeastCards: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const { cards } = useCardsData();

  let acc = 0;
  let active = cards[0];
  let local = frame;
  let activeIndex = 0;
  for (let i = 0; i < cards.length; i++) {
    const len = cards[i].frames ?? fps * 2;
    if (frame < acc + len) {
      active = cards[i];
      local = frame - acc;
      activeIndex = i;
      break;
    }
    acc += len;
    if (i === cards.length - 1) {
      active = cards[i];
      local = Math.min(len - 1, Math.max(0, frame - (acc - len)));
      activeIndex = i;
    }
  }
  const len = active.frames ?? fps * 2;
  const clamped = clamp(local, 0, Math.max(0, len - 1));
  return (
    <AbsoluteFill style={{ backgroundColor: '#000' }}>
      {cardFor(active, clamped, fps)}
      {/* cut flash on card entry */}
      {clamped < 3 ? <AbsoluteFill style={{ background: '#fff', opacity: [0.9, 0.45, 0.2][clamped] ?? 0 }} /> : null}
      <div style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 12, background: `linear-gradient(90deg, ${RED} 0%, ${YELLOW} 50%, ${GREEN} 100%)`, opacity: 0.9 }} />
      <div style={{ display: 'none' }}>{activeIndex}-{durationInFrames}</div>
    </AbsoluteFill>
  );
};

function useCardsData(): CardsFile {
  return { fps: FPS, cards: CARDS as Card[] };
}

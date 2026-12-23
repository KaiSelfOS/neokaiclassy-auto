import { useState, useEffect } from 'react';
import { Composition, continueRender, delayRender, staticFile } from 'remotion';
import { CARDS, FPS } from './cards.generated';
import { MrBeastCards, type Card } from './MrBeastCards';

const cards = CARDS as Card[];
const totalFrames = cards.reduce((sum, card) => sum + (card.frames ?? FPS * 2), 0);

const Root: React.FC = () => {
  const [handle] = useState(() => delayRender('load-lilita'));
  useEffect(() => {
    let alive = true;
    const face = new FontFace('LilitaOne', `url(${staticFile('LilitaOne.woff2')}) format('woff2')`);
    face
      .load()
      .then((loaded) => {
        document.fonts.add(loaded);
        if (alive) continueRender(handle);
      })
      .catch(() => {
        if (alive) continueRender(handle);
      });
    return () => {
      alive = false;
    };
  }, [handle]);

  return (
    <Composition
      id="MrBeastCards"
      component={MrBeastCards}
      durationInFrames={Math.max(1, totalFrames)}
      fps={FPS}
      width={1920}
      height={1080}
    />
  );
};

export { Root };

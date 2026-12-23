import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { Config } from '@remotion/cli/config';

// Linux proot / low-RAM rendering: use the Playwright Chromium already cached in
// ~/.cache/ms-playwright, one browser tab only (--concurrency=1), and software GL.
// Remotion always launches Chromium with --no-sandbox and --disable-setuid-sandbox.
const findPlaywrightChrome = (): string | null => {
  if (process.env.REMOTION_BROWSER_EXECUTABLE) return process.env.REMOTION_BROWSER_EXECUTABLE;
  if (process.env.PLAYWRIGHT_CHROME) return process.env.PLAYWRIGHT_CHROME;
  const base = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.homedir(), '.cache', 'ms-playwright');
  let dirs: string[] = [];
  try {
    dirs = fs.readdirSync(base).filter((n) => /^chromium/.test(n)).sort().reverse();
  } catch {
    return null;
  }
  const walk = (dir: string, depth: number): string[] => {
    let found: string[] = [];
    let entries: fs.Dirent[] = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return found;
    }
    for (const entry of entries) {
      const p = path.join(dir, entry.name);
      if (entry.isDirectory() && depth > 0) found = found.concat(walk(p, depth - 1));
      else if (entry.isFile() && (entry.name === 'chrome-headless-shell' || entry.name === 'chrome')) found.push(p);
    }
    return found;
  };
  for (const dir of dirs) {
    const found = walk(path.join(base, dir), 3);
    const hit = found.find((p) => p.includes('headless-shell')) || found.find((p) => path.basename(p) === 'chrome');
    if (hit) return hit;
  }
  return null;
};

const browserExecutable = findPlaywrightChrome();

Config.setVideoImageFormat('jpeg');
Config.setOverwriteOutput(true);
Config.setChromiumOpenGlRenderer('swangle');
Config.setConcurrency(1);
if (browserExecutable) Config.setBrowserExecutable(browserExecutable);

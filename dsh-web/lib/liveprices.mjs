// Live auction-house prices of the watchlist items, read in game by DSHChat's "DSH 买卖" button (AuctionPanel.lua:
// Blizzard's favorites search, lowest buyout and quantity per item) and sent up with the question. index.js keeps the
// latest in <dataDir>/ah-live.json; wow_flip_market (foreverah.js) compares them with the online reference prices
// when they are fresh and from the same server and faction. No DSH imports.
import fs from 'node:fs';
import path from 'node:path';

export const LIVE_FILE = 'ah-live.json';
export const LIVE_MAX_AGE_MS = 15 * 60 * 1000;   // the question reaches the tool within a minute or two
const MAX_ITEMS = 200;

// the request's live block, checked (it comes from the game: untrusted), or null. `at` is this PC's clock.
export function liveFromRequest(req, now = Date.now()) {
  const l = req?.live;
  if (!l || typeof l !== 'object' || !Array.isArray(l.items)) return null;
  const items = [];
  const seen = new Set();
  for (const it of l.items.slice(0, MAX_ITEMS)) {
    if (!Array.isArray(it) || it.length < 2) continue;
    const id = Number(it[0]), price = Number(it[1]), qty = Number(it[2] ?? 0);
    if (!(Number.isInteger(id) && id > 0 && id < 1e7) || seen.has(id)) continue;
    if (!(Number.isFinite(price) && price > 0 && price < 1e12) || !(Number.isFinite(qty) && qty >= 0 && qty < 1e9)) continue;
    seen.add(id);
    items.push([id, Math.round(price), Math.round(qty)]);
  }
  if (!items.length) return null;
  const listed = Number(l.listed);
  return { at: now, items, ...(Number.isInteger(listed) && listed > 0 && listed <= MAX_ITEMS ? { listed } : {}) };
}

export function writeLive(dataDir, live) {
  const file = path.join(dataDir, LIVE_FILE);
  fs.mkdirSync(dataDir, { recursive: true });
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(live));
  fs.renameSync(tmp, file);
}

// the stored prices when fresh and for this server key and faction ('horde' | 'alliance'), else null; never throws
export function readLive(dataDir, { server, faction }, now = Date.now()) {
  try {
    const j = JSON.parse(fs.readFileSync(path.join(dataDir, LIVE_FILE), 'utf8'));
    if (!j || !Array.isArray(j.items) || !Number.isFinite(j.at)) return null;
    if (now - j.at > LIVE_MAX_AGE_MS || j.at > now + 60000) return null;
    if (j.server !== server || j.faction !== faction) return null;
    return j;
  } catch { return null; }
}

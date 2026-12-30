// Umbral Market reader: the first price source of the market tools (wowf-market-tools.js) and of the addon's AH watch
// (the "DSH 盯盘" button, addon/DSHChat/Scanner.lua). No DSH imports, so it can be unit-tested.
// umbralmarket.com publishes a free, read-only JSON API (no key; https://umbralmarket.com/forever/developers): hourly
// snapshots of every EU and US house from Blizzard's API. Its rules: a visible credit "Data by Umbral Market" with a
// link wherever its prices are shown (CREDIT; index.js adds it to an answer that lacks it, the watch panel and the
// README have it), a whole house at a time instead of item by item, at most once an hour per house, a User-Agent that
// names the tool, no re-publishing. So one house = two requests an hour, shared by everything in this process
// (sharedUmbral), and only the boiled-down numbers are kept (the raw answers are 4 to 6 MB of JSON).
//   GET /houses?region=eu                            the sets (rulesets) of a region and how many auctions each house has
//   GET /items?region=eu&set=A&faction=horde         every item's latest prices, TSM's real sales
//   GET /history?region=eu&house=113                 every item's daily values, up to 90 days, today included
//   GET /recipes                                     every profession recipe
// Checked 2026-12-29 for EU PvP Horde, same snapshot: lowest price and quantity identical to Forever AH for 40 of 40
// items and to wowauctions for 3 of 3. What the other two lack is TSM's REAL sales: their "sold per day" counts every
// auction that vanished, cancelled ones too, and came out 5 to 30 times higher (Arcanite Bar: 1918 against 153).
// The reference price, back-tested 2026-12-29 on 30 days of hourly prices of 29 items: the LOWEST of the 14-day
// average, yesterday and today. Prices at or under the 30% line then reached the resale price within 3 days in 58 of
// 60 cases (against the 14-day average alone: 110 of 163; an item that is falling only looks cheap).
// Errors reach the callers as rejections; watchReply never throws (dsh web exits on uncaught errors).
import {
  HOUSE_IDS, AH_CUT, ROI_NEAR, FALLING_PCT, MIN_SOLD, MIN_DAYS, IDS_MAX, netOf, assess, houseKey, housesUrl, watchUrl, retryAfterMs,
} from './foreverah.js';
import { WATCH_IDS } from './watchlist.js';
import { CONSUMABLE_IDS, WATCH_SKIP } from './consumables.js';
import { marketIndex, indexPacket } from './marketindex.js';

const BASE = 'https://umbralmarket.com/api/forever/v1';
export const HOME = 'https://umbralmarket.com/forever';
export const CREDIT = `Data by Umbral Market: ${HOME}`;
export const itemPage = (id) => `${HOME}/item/${id}`;
export const UA = 'deepseek-harness/0.0.1 (+https://github.com/deepseek-ai) dsh-wow-bridge';
const SETS = { pvp: 'pvp', pve: 'normal', rp: 'rp', 'rp-pvp': 'rppvp' };   // our ruleset -> theirs
const CACHE_MS = 60 * 60 * 1000;          // "one request per house per hour is enough"
const SLOW_CACHE_MS = 12 * 60 * 60 * 1000;   // the list of houses, the recipes
const DOWN_MS = 2 * 60 * 1000;            // after a failure: answer from the other sources at once for this long
const BUSY_MS = 10 * 60 * 1000;           // after "too many requests" (429) at least this long
const MAX_BYTES = 40 * 1024 * 1024;
const OLD_MS = 6 * 60 * 60 * 1000;        // an older snapshot is no reference: use the fallback
const INDEX_OLD_MS = 24 * 60 * 60 * 1000; // the market index has one value a day and no other source
const WAIT_MS = 12000;                    // the watch and the curve window wait this long for a read: the player's questions wait behind them
const FA_WAIT_MS = 30000;                 // and this long for all of Forever AH
const EXTRA_MAX = 20;                     // the player's own additions to the watch
const WATCH_BYTES = 12000;                // the watch answer stays in three mailbox slots (lib/fontmail.mjs: 4096 each with its head)
const DAY = 86400;
const WEEKS = 14;                         // days of daily prices behind a craft's trend
// Forever AH counts every auction that vanished as sold, cancelled ones too: 5 to 30 times TSM's real sales for the 40
// watched items (2026-12-29). A lot from its numbers is therefore a tenth of a "day", not half of one.
const FA_LOT = 10;

const num = (x) => (typeof x === 'number' && Number.isFinite(x) ? x : undefined);
const pos = (x) => (num(x) > 0 ? x : undefined);
const mean = (a) => a.reduce((n, x) => n + x, 0) / a.length;
const median = (a) => { const s = [...a].sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const change = (now, then) => (pos(now) && pos(then) ? (now / then - 1) * 100 : undefined);

export const setsUrl = (region) => `${BASE}/houses?region=${region}`;
export const itemsUrl = (region, set, faction) => `${BASE}/items?region=${region}&set=${set}&faction=${faction}`;
export const historyUrl = (region, house) => `${BASE}/history?region=${region}&house=${house}`;
export const recipesUrl = () => `${BASE}/recipes`;

// how much larger this house is than the region's average one (by auctions): TSM's sales are that average
export function houseScale(sets, house) {
  const all = (sets?.sets ?? []).filter((s) => !s.empty).flatMap((s) => ['alliance', 'horde'].map((f) => [s.houses?.[f], num(s.listings?.[f]) ?? 0])).filter(([, n]) => n > 0);
  const own = all.find(([h]) => h === house)?.[1];
  return own ? own / mean(all.map(([, n]) => n)) : 1;
}

// One item's daily values -> what the tools need. cells: one [minp, mkt, med, qty] or null per day in `days`; `mkt` is
// the average price of the cheapest 15% of units. ref: the reference price above (needs a week of prices).
export function dailyStats(cells, days, fields, now) {
  const mkt = fields.indexOf('mkt'), qty = fields.indexOf('qty');
  if (!Array.isArray(cells) || mkt < 0) return {};
  const today = Math.floor(now / 86400000) * DAY;
  const byDay = new Map(days.map((d, i) => [d, cells[i]]));
  const price = (ago) => pos(byDay.get(today - ago * DAY)?.[mkt]);
  const past = [], month = [], all = [];
  for (const [d, c] of byDay) {
    const v = pos(c?.[mkt]);
    if (!v || d > today) continue;
    const ago = (today - d) / DAY;
    if (ago >= 1 && ago <= 14) past.push(v);
    if (ago < 30) month.push(v);
    if (ago >= 1) all.push(v);
  }
  const avg14 = past.length ? mean(past) : undefined;
  const recent = [price(0), price(1)].filter(Boolean);
  return {
    seen: past.length, days: month.length, avg14, long: all.length ? mean(all) : undefined,
    ref: past.length >= MIN_DAYS ? Math.min(avg14, ...recent) : undefined,
    trend: recent.length ? change(mean(recent), avg14) : undefined,
    med30: month.length ? median(month) : undefined, min30: month.length ? Math.min(...month) : undefined, max30: month.length ? Math.max(...month) : undefined,
    byAgo: Array.from({ length: WEEKS + 1 }, (_, ago) => price(ago)),   // [today, yesterday, ...]
    chg1: change(price(0), price(1)), chg7: change(price(0), price(7)), qtyWas: qty < 0 ? undefined : num(byDay.get(today - 7 * DAY)?.[qty]),
  };
}

// The two big answers of one house -> { asOf (unix s), items: Map(id -> { id, name, minp, mkt, qty, n, variants,
// tsm, rate, avgSale, sold, ...dailyStats }) }; makeUmbral adds index (./marketindex.js). tsm: TSM's sales a day in the region's average house; sold: the same
// for a house of this size (an estimate). An item that is only listed as variants ("of the Bear") has the cheapest
// one's prices, how many there are, and no history.
export function digest(items, history, now = Date.now(), scale = 1) {
  const f = Object.fromEntries((items?.fields ?? []).map((k, i) => [k, i]));
  const out = new Map();
  for (const r of items?.rows ?? []) {
    const id = r[f.id], plain = r[f.bkey] === '', old = out.get(id);
    const e = { id, name: r[f.name], minp: pos(r[f.minp]), mkt: pos(r[f.mkt]), qty: num(r[f.qty]) ?? 0, n: num(r[f.n]) ?? 0, tsm: num(r[f.sold_per_day]), rate: num(r[f.sale_rate]), avgSale: pos(r[f.avg_sale]) };
    if (plain) out.set(id, e);
    else if (!old) out.set(id, { ...e, variants: 1 });
    else if (old.variants) {
      const low = (e.minp ?? Infinity) < (old.minp ?? Infinity) ? e : old;
      out.set(id, { ...old, minp: low.minp, mkt: low.mkt, qty: old.qty + e.qty, n: old.n + e.n, variants: old.variants + 1 });
    }
  }
  const days = history?.days ?? [], fields = history?.fields ?? [];
  for (const [id, e] of out) {
    e.sold = e.tsm === undefined ? undefined : e.tsm * scale;
    if (!e.variants) Object.assign(e, dailyStats(history?.items?.[id], days, fields, now));
    e.qty7 = change(e.qty, e.qtyWas);        // what is listed now against that day's average, as wowauctions does it
  }
  return { asOf: num(items?.ts), items: out };
}

// one reference price -> a line: ref (what it sells for), ceiling (the most to pay for ROI_NEAR), cap (units to take)
const line = (id, ref, cap) => ({ id, ref: Math.floor(ref), ceiling: Math.floor(netOf(ref) / (1 + ROI_NEAR)), cap: Math.max(1, Math.floor(cap)) });
// an item's line, or undefined: less than a week of prices, or too few sales to resell. A lot is half a day's sales.
export const lineOf = (e) => (e?.ref && e.sold >= MIN_SOLD ? line(e.id, e.ref, e.sold / 2) : undefined);

// the same from Forever AH's market rows: its 14-day value against the long-run one, without the falling items
export const foreverAhLines = (market) => (Array.isArray(market?.rows) ? market.rows : []).map(assess)
  .filter((a) => a && !(a.trend !== undefined && a.trend <= FALLING_PCT))
  .map((a) => ({ ...line(a.id, a.buyRef, a.sold / FA_LOT), more: [undefined, a.value, a.sellRef] }));   // its sales are no real ones

// `ids` of one house as Forever AH's market answer, for foreverah.js flipMarketText. buy_ref: the reference is already
// the careful one, so assess() takes it as it is and falling items need no rule of their own.
export function flipMarket(house, ids) {
  const rows = [];
  for (const id of ids) {
    const e = house.items.get(id);
    if (!e || e.variants) continue;
    rows.push({ item: { item_id: id, name: e.name }, current: { min_unit: e.minp, quantity: e.qty },
      stats: { market_value: e.avg14, historical_value: e.long, buy_ref: e.ref, sold_per_day: e.sold, days_seen: e.seen, trend_pct: e.trend } });
  }
  return { source: 'umbral', as_of: new Date(house.asOf * 1000).toISOString(), rows };
}

// ---- in the shape of wowauctions' pages, for wowauctions.js itemMarketText (when that site is down) and
// craftProfitText (always: wowauctions lists only the 40 recipes that sell best by its own inflated count; on
// 2026-12-29 five of the ten best tailoring crafts by real sales, and every flask, were not among them) ----
export function itemPageOf(house, id) {
  const e = house.items.get(id);
  return {
    site: 'umbral',
    item: { item_info: { entry: id, name: e?.name } },
    v2: { row: e?.minp ? {
      seen_at: new Date(house.asOf * 1000).toISOString(), min_buyout: e.minp, market_value: e.mkt, quantity: e.qty, auctions: e.n, variants: e.variants,
      stats: { median_30d: e.med30, min_30d: e.min30, max_30d: e.max30, days: e.days, change_1d_pct: e.chg1, change_7d_pct: e.chg7, quantity_change_7d_pct: e.qty7 },
    } : null },
  };
}

// recipes: the /recipes answer; profession: our slug (the same words). What the product sells for is the lower of its
// price now and the 14-day average (a single dear auction is no price). A reagent costs what it costs to buy, also when
// crafting it would be cheaper: the text calls it the auction price and the shopping list buys it. trend: on how many
// of the last 14 days the same sum was a profit.
export function craftPageOf(house, recipes, profession) {
  const list = (recipes?.recipes ?? []).filter((r) => r.profession === profession && r.product && Array.isArray(r.reagents));
  if (!list.length) throw new Error('Umbral Market 上没有这个专业的配方。');
  const trendOf = (r, count) => {
    let days = 0, good = 0;
    for (let ago = 1; ago <= WEEKS; ago++) {
      const price = (id) => house.items.get(id)?.byAgo?.[ago];
      const value = price(r.product), cost = r.reagents.reduce((n, [i, q]) => n + (price(i) ?? Infinity) * q, 0);
      if (!value || !Number.isFinite(cost)) continue;
      days++;
      if (value * count * (1 - AH_CUT) > cost) good++;
    }
    return { profitable_days: good, days_with_data: days, label: days < MIN_DAYS ? 'new' : good >= days * 0.8 ? 'steady' : good < days / 2 ? 'recently_profitable' : 'volatile' };
  };
  const out = [];
  for (const r of list) {
    const e = house.items.get(r.product);
    if (!e?.mkt || e.variants) continue;
    const reagents = r.reagents.map(([id, count]) => ({ item_id: id, name: house.items.get(id)?.name ?? `item:${id}`, count, unit_price: house.items.get(id)?.mkt ?? Infinity }));
    const cost = reagents.reduce((n, m) => n + m.unit_price * m.count, 0);
    if (!Number.isFinite(cost)) continue;            // a reagent nobody sells right now
    const count = r.qty || 1, value = Math.min(e.mkt, e.avg14 ?? e.mkt) * count, profit = value * (1 - AH_CUT) - cost;
    out.push({ spell_id: r.spell, name: r.name, output: { item_id: r.product, name: e.name, count_min: count, count_max: count }, reagents, cost, value, profit, trend: profit > 0 ? trendOf(r, count) : undefined });
  }
  return { site: 'umbral', professionName: recipes.professions?.[profession], initial: { recipes: out } };
}

// ---- the watch (addon) ----
// what the addon reads: "W1;<source U|F>;<snapshot unix s>;<house, for the player>" and one "id,ref,ceiling,cap" per item, then for the panel
// ",sold a day,usual price,sell reference,7-day %,% of auctions sold,30-day low,30-day high" (empty: not known), or
// "E1;<why>" (not now), "E2;<why>" (never for this server: the addon drops the lines it has). sell reference: the higher of the 14-day and the long-run average, as in wow_flip_market.
export function watchText(source, asOf, lines, house = '') {
  const head = `W1;${source};${Math.floor(asOf)};${house}`;
  const plain = lines.map((l) => `${l.id},${l.ref},${l.ceiling},${l.cap}`);
  const out = plain.map((p, i) => (lines[i].more ? [p, ...lines[i].more.map((v) => (num(v) === undefined ? '' : Math.round(v)))].join(',') : p));
  let size = [head, ...out].join('\n').length;
  for (let i = out.length - 1; i >= 0 && size > WATCH_BYTES; i--) { size -= out[i].length - plain[i].length; out[i] = plain[i]; }
  return [head, ...out].join('\n');
}
const moreOf = (e) => [e.sold, e.avg14, Math.max(e.avg14, e.long ?? 0), e.chg7, e.rate === undefined ? undefined : e.rate * 100, e.min30, e.max30];
const fail = (why) => `E1;${why}`;
// the errors in the language of the addon's windows (`lang`: "en", else Chinese)
const say = (lang, zh, en) => fail(lang === 'en' ? en : zh);
const ascii = (s) => (/^[\x20-\x7e]+$/.test(s) ? ` (${s})` : '');
const houseName = (server) => `${server.label ?? ''} ${server.faction === 'Alliance' ? '联盟' : '部落'}`.trim();

// what the watch reads: the common items but the cheapest, the consumables and the player's own (untrusted: from the game)
export function watchIds(extra) {
  const more = (Array.isArray(extra) ? extra : []).filter((x) => Number.isInteger(x) && x > 0 && x < 10000000).slice(0, EXTRA_MAX);
  return [...new Set([...WATCH_IDS.filter((id) => !WATCH_SKIP.includes(id)), ...CONSUMABLE_IDS, ...more])];
}

// The answer to a "watch" request. server: serverInfo() (lib/settings.mjs); umbral: makeUmbral(); foreverAh: makeApi().
export async function watchReply(server, extra, { umbral, foreverAh, log = () => {}, now = Date.now(), lang }) {
  const { region, ruleset } = server, faction = server.faction === 'Alliance' ? 'alliance' : 'horde';
  if (region === 'cn' || !HOUSE_IDS[ruleset]) return lang === 'en' ? 'E2;The watch works for EU and US servers only: there is no source of reference prices for China.' : 'E2;盯盘只支持欧服和美服：国服没有能用的参考价来源。';
  const ids = watchIds(extra);
  try {
    const house = await within(umbral.house({ region, ruleset, faction }, now), WAIT_MS);
    const lines = ids.map((id) => house.items.get(id)).filter(lineOf).map((e) => ({ ...lineOf(e), more: moreOf(e) }));
    if (!lines.length) throw new Error('no lines');
    return watchText('U', house.asOf, lines, houseName(server));
  } catch (e) { try { log(`盯盘参考价：Umbral Market 读不到（${e?.message}），改用 Forever AH`); } catch { /* ignore */ } }
  const slow = AbortSignal.timeout(FA_WAIT_MS);
  try {
    const key = houseKey(await foreverAh(housesUrl(), slow), region, ruleset, faction);
    let asOf;
    const lines = [];
    for (let i = 0; i < ids.length; i += IDS_MAX) {
      const market = await foreverAh(watchUrl(key, ids.slice(i, i + IDS_MAX)), slow);
      asOf ??= market?.as_of;
      lines.push(...foreverAhLines(market));
    }
    if (!lines.length) throw new Error('没有够数据的物品');
    return watchText('F', Date.parse(asOf) / 1000 || now / 1000, lines, houseName(server));
  } catch (e) {
    const why = String(e?.message ?? e).slice(0, 80);
    return say(lang, `两个参考价来源现在都读不到，过几分钟再试。（${slow.aborted ? 'Forever AH 太慢' : why}）`,
      `Neither source of reference prices can be read now, try again in a few minutes.${slow.aborted ? ' (Forever AH is too slow)' : ascii(why)}`);
  }
}

// The answer to an "index" request: the curves and the weekdays for the addon's window (./marketindex.js). Never throws.
export async function indexReply(server, { umbral, log = () => {}, now = Date.now(), lang }) {
  const { region, ruleset } = server, faction = server.faction === 'Alliance' ? 'alliance' : 'horde';
  const name = houseName(server);
  if (region === 'cn' || !HOUSE_IDS[ruleset]) return say(lang, '大盘曲线只支持欧服和美服：国服没有每日价格的来源。', 'The market curves work for EU and US servers only: there is no source of daily prices for China.');
  const where = { region, ruleset, faction };
  let index = null, down = false;
  try { index = (await within(umbral.house(where, now), WAIT_MS)).index; } catch (e) {
    down = true;
    try { log(`大盘曲线：Umbral Market 读不到（${e?.message}）`); } catch { /* ignore */ }
  }
  index ??= umbral.lastIndex?.(where, now) ?? null;
  if (index) return indexPacket(index, name, now, lang);
  return down ? say(lang, 'Umbral Market 现在读不到，过几分钟再打开。', 'Umbral Market cannot be read now, open this again in a few minutes.')
    : say(lang, 'Umbral Market 的每日价格还不够两周，画不出曲线。', 'Umbral Market has less than two weeks of daily prices: not enough for a curve.');
}

// ---- fetch ----
// makeUmbral() -> { house({ region, ruleset, faction }, now), recipes(now) }: promises, cached, one read at a time per
// house however many ask. After a failure the house fails at once for DOWN_MS. A read is not tied to one question's
// abort signal: the next question uses it (callers bound their own wait, see `within`).
export function makeUmbral(fetchImpl = (...a) => globalThis.fetch(...a), { timeoutMs = 15000, waitMs = 2000 } = {}) {
  const indexes = new Map(); // house -> its last index: when a read fails, the daily curve of an hour ago is still good
  const kept = new Map();   // key -> { t, value } | { t, error } | { reading: promise }
  async function get(url) {
    for (let i = 1; ; i++) {
      try {
        const r = await fetchImpl(url, { headers: { 'user-agent': UA, accept: 'application/json' }, signal: AbortSignal.timeout(timeoutMs) });
        if (r.status === 429) throw Object.assign(new Error('HTTP 429'), { quietMs: Math.min(Math.max(retryAfterMs(r) ?? 0, BUSY_MS), CACHE_MS) });
        if (r.status !== 200) throw new Error(`HTTP ${r.status}`);
        const text = await r.text();
        if (text.length > MAX_BYTES) throw new Error('answer too large');
        return JSON.parse(text);
      } catch (e) {
        if (i >= 2 || e.quietMs) throw e;
        await new Promise((ok) => setTimeout(ok, waitMs));
      }
    }
  }
  async function keep(key, ttl, now, read) {
    const hit = kept.get(key);
    if (hit?.reading) return hit.reading;
    if (hit && 'value' in hit && now - hit.t < ttl) return hit.value;
    if (hit?.error && now - hit.t < (hit.error.quietMs ?? DOWN_MS)) throw hit.error;
    const reading = read();
    kept.set(key, { reading });
    try {
      const value = await reading;
      kept.set(key, { t: now, value });
      return value;
    } catch (error) {
      kept.set(key, { t: now, error });
      throw error;
    }
  }
  return {
    house({ region, ruleset, faction }, now = Date.now()) {
      const id = HOUSE_IDS[ruleset]?.[faction];
      return keep(`${region}:${id}`, CACHE_MS, now, async () => {
        const sets = await keep(`sets:${region}`, SLOW_CACHE_MS, now, () => get(setsUrl(region)));
        const set = id && sets?.sets?.find((s) => s.ruleset === SETS[ruleset] && s.houses?.[faction] === id)?.set;
        if (!set) throw new Error(`Umbral Market 上找不到 ${region} ${ruleset} ${faction} 的拍卖行`);
        const [items, history] = await Promise.all([get(itemsUrl(region, set, faction)), get(historyUrl(region, id))]);
        const house = digest(items, history, now, houseScale(sets, id));
        if (!(now - house.asOf * 1000 < OLD_MS)) throw new Error('Umbral Market 的快照太旧');
        if (!house.items.size) throw new Error('Umbral Market 的回答里没有物品');
        try { house.index = marketIndex(history, now, house.asOf); } catch { house.index = null; }   // the prices are good without it
        if (house.index) indexes.set(`${region}:${id}`, house.index);
        return house;
      });
    },
    lastIndex({ region, ruleset, faction }, now = Date.now()) {
      const index = indexes.get(`${region}:${HOUSE_IDS[ruleset]?.[faction]}`);
      return index && now - index.asOf * 1000 < INDEX_OLD_MS ? index : null;
    },
    recipes: (now = Date.now()) => keep('recipes', SLOW_CACHE_MS, now, () => get(recipesUrl())),
  };
}

// one reader for everything in this process: the watch (index.js) and the market tools
let shared;
export const sharedUmbral = () => (shared ??= makeUmbral());

// `promise`, waited for at most `ms` and only while the question lives; it is left to finish for the next question
export function within(promise, ms, signal) {
  promise.catch(() => {});
  return new Promise((resolve, reject) => {
    const done = (f) => (v) => { clearTimeout(t); signal?.removeEventListener('abort', stop); f(v); };
    const t = setTimeout(done(() => reject(new Error(`Umbral Market 等了 ${Math.round(ms / 1000)} 秒没回`))), ms);
    const stop = done(() => reject(signal.reason));
    if (signal?.aborted) return stop();
    signal?.addEventListener('abort', stop, { once: true });
    promise.then(done(resolve), done(reject));
  });
}

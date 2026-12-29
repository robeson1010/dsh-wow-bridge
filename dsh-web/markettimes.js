// When to buy and when to sell: hour-of-day price patterns of the watchlist items, from Forever AH's hourly price
// history (see ./foreverah.js for the API and its terms). The weekdays come from ./marketindex.js. No DSH imports.
//   GET /v1/houses/{key}/items/{id}/history?resolution=hour&from=…&to=…   hourly points, up to 62 days back
// One request per item, a second apart: a full run over the list takes about a minute and a half, so the result is
// kept in a file (<dataDir>/market-times.json, one entry per auction house) and answers read that file; a question
// that finds the file missing or old starts a run in the background and says so.
// Method, per item: every hourly price (the 10th-percentile unit price: steadier than the single cheapest auction) is
// divided by the median of its own local day, which removes the day-to-day trend; per hour of the day the median of
// those ratios over the days is taken; the cheapest and the dearest 3-hour blocks are reported with how many days the order held.
// All items together (overall): the same from their averages, and whether it repeats: the blocks found in the first half
// of the days are looked up in the second half, and the other way round. On 2026-12-29 the day's swing was about 2% and
// did not repeat, while the number of auctions did (most from 20:00 to midnight): the text says so instead of naming hours.
import fs from 'node:fs';
import path from 'node:path';
import { AH_CUT, HAGGLE, ROI_NEAR } from './foreverah.js';

const BASE = 'https://forever-ah.com/v1';
export const HISTORY_DAYS = 30;
export const FRESH_MS = 26 * 60 * 60 * 1000;      // a question starts a new run when the file is older than this
const MIN_DAY_POINTS = 12;                        // hourly points a day needs to count
export const MIN_DAYS = 7;                        // days an item needs for an hour pattern
const MIN_HOUR_DAYS = 5;                          // days behind one hour's average
const MIN_HALF_DAYS = 3;                          // the same in one half of the days
const REPEAT_MIN = 0.01;                          // all items: the swing one half's blocks must still have in the other
export const STATS_V = 2;                         // of the stored numbers: older files are computed again
const BLOCK = 3;                                  // hours in a block
export const SWING_MIN = 0.04;                    // a pattern worth telling: dearest block this far above the cheapest
export const HOLD_MIN = 0.7;                      // ... on this share of the days
const SHOW = 8;
// the intraday swing a same-day flip would need for ROI_NEAR: (1 + ROI) / ((1 - haggle) * (1 - cut)) - 1
export const SWING_FOR_FLIP = (1 + ROI_NEAR) / ((1 - HAGGLE) * (1 - AH_CUT)) - 1;

export const historyUrl = (key, id, now = Date.now(), days = HISTORY_DAYS) =>
  `${BASE}/houses/${key}/items/${id}/history?${new URLSearchParams({ resolution: 'hour', from: new Date(now - days * 864e5).toISOString(), to: new Date(now).toISOString() })}`;

const num = (x) => (typeof x === 'number' && Number.isFinite(x) ? x : undefined);
const median = (a) => { const s = [...a].sort((x, y) => x - y); const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const mean = (a) => a.reduce((n, x) => n + x, 0) / a.length;
const pct = (r) => `${r >= 1 ? '+' : ''}${Math.round((r - 1) * 100)}%`;
const hh = (h) => String(((h % 24) + 24) % 24).padStart(2, '0');
const span = (start) => `${hh(start)}–${hh(start + BLOCK)} 点`;

export const localZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch { return 'UTC'; } };

// local { day: 'YYYY-MM-DD', hour: 0-23 } of a timestamp
function localParts(fmt, t) {
  const p = {};
  for (const x of fmt.formatToParts(t)) p[x.type] = x.value;
  return { day: `${p.year}-${p.month}-${p.day}`, hour: Number(p.hour) % 24 };
}

// the 3-hour block (wrapping past midnight) with the lowest / highest average; null when no block is complete
function blocks(hours) {
  let cheap = null, dear = null;
  for (let s = 0; s < 24; s++) {
    const v = [];
    for (let i = 0; i < BLOCK; i++) v.push(hours[(s + i) % 24]);
    if (v.some((x) => x === null)) continue;
    const m = mean(v);
    if (!cheap || m < cheap.ratio) cheap = { start: s, ratio: m };
    if (!dear || m > dear.ratio) dear = { start: s, ratio: m };
  }
  return cheap && dear ? { cheap, dear } : null;
}
const inBlock = (hour, start) => ((hour - start + 24) % 24) < BLOCK;
const blockMean = (hours, start) => { const v = Array.from({ length: BLOCK }, (_, i) => hours[(start + i) % 24]); return v.some((x) => typeof x !== 'number') ? null : mean(v); };

// per hour of the day the median over `days` of `field` (an hour scanned twice in a day counts once: its average); the
// median, so that one thin-stock spike does not make an hour dear
function hourly(days, field, min) {
  const byHour = Array.from({ length: 24 }, () => []);
  for (const d of days) {
    const seen = new Map();
    for (const r of d.rows) if (typeof r[field] === 'number') seen.set(r.hour, [...(seen.get(r.hour) ?? []), r[field]]);
    for (const [hour, v] of seen) byHour[hour].push(mean(v));
  }
  return byHour.map((v) => (v.length >= min ? median(v) : null));
}

// hourly points of one item -> its pattern, or null with too little history
export function timeProfile(points, timeZone = localZone()) {
  const fmt = new Intl.DateTimeFormat('en-GB', { timeZone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit' });
  const days = new Map();   // day -> { rows: [{ hour, price, lots }] }
  for (const p of Array.isArray(points) ? points : []) {
    const t = Date.parse(p?.ts), price = num(p?.p10_unit) ?? num(p?.min_unit);
    if (!Number.isFinite(t) || !(price > 0)) continue;
    const lp = localParts(fmt, t);
    if (!days.has(lp.day)) days.set(lp.day, { rows: [] });
    days.get(lp.day).rows.push({ hour: lp.hour, price, lots: num(p.listings) });
  }
  const full = [...days].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([, d]) => d).filter((d) => d.rows.length >= MIN_DAY_POINTS);
  if (full.length < MIN_DAYS) return null;
  for (const d of full) {
    d.median = median(d.rows.map((r) => r.price));
    const lots = d.rows.map((r) => r.lots).filter((x) => x > 0), usual = lots.length ? median(lots) : 0;
    for (const r of d.rows) { r.ratio = r.price / d.median; r.stock = usual && r.lots !== undefined ? r.lots / usual : undefined; }
  }
  const hours = hourly(full, 'ratio', MIN_HOUR_DAYS), half = full.length >> 1;
  const b = blocks(hours);
  if (!b) return null;
  // on how many days was the dear block really dearer than the cheap one
  let both = 0, held = 0;
  for (const d of full) {
    const c = d.rows.filter((r) => inBlock(r.hour, b.cheap.start)).map((r) => r.ratio);
    const e = d.rows.filter((r) => inBlock(r.hour, b.dear.start)).map((r) => r.ratio);
    if (!c.length || !e.length) continue;
    both++;
    if (mean(e) > mean(c)) held++;
  }
  const round = (x) => (x === null ? null : Math.round(x * 1000) / 1000);
  return {
    days: full.length, hours: hours.map(round),
    cheap: { start: b.cheap.start, ratio: round(b.cheap.ratio) }, dear: { start: b.dear.start, ratio: round(b.dear.ratio) },
    swing: round(b.dear.ratio / b.cheap.ratio - 1), held, both,
    halves: [full.slice(0, half), full.slice(half)].map((part) => hourly(part, 'ratio', MIN_HALF_DAYS).map(round)),
    stock: hourly(full, 'stock', MIN_HOUR_DAYS).map(round),
  };
}

export const steady = (p) => !!p && p.swing >= SWING_MIN && p.both > 0 && p.held / p.both >= HOLD_MIN;

// all items together: the average of their hour profiles; repeats: the swing that the blocks of one half of the days
// still have in the other half, the smaller of the two; most / least: the blocks with the most and the fewest auctions
export function overall(items) {
  const average = (of) => Array.from({ length: 24 }, (_, h) => {
    const v = items.map((x) => of(x)?.[h]).filter((x) => typeof x === 'number');
    return v.length >= Math.max(1, Math.ceil(items.length / 2)) ? mean(v) : null;
  });
  const hours = average((x) => x.hours), b = blocks(hours), s = blocks(average((x) => x.stock));
  const parts = [average((x) => x.halves?.[0]), average((x) => x.halves?.[1])];
  const again = [[0, 1], [1, 0]].map(([from, to]) => {
    const own = blocks(parts[from]), c = own && blockMean(parts[to], own.cheap.start), d = own && blockMean(parts[to], own.dear.start);
    return c && d ? d / c - 1 : null;
  });
  return {
    hours, cheap: b?.cheap ?? null, dear: b?.dear ?? null, swing: b ? b.dear.ratio / b.cheap.ratio - 1 : null,
    repeats: again.includes(null) ? null : Math.min(...again), most: s?.dear ?? null, least: s?.cheap ?? null,
  };
}

// Reads the history of every id (one request at a time through `api`, which spaces them) and returns the stats object
// that is stored. A failed item is skipped; with nothing read at all the run fails.
export async function collectTimes(api, key, ids, { timeZone = localZone(), signal, now = Date.now(), days = HISTORY_DAYS } = {}) {
  const items = [];
  let failed = 0, thin = 0;
  for (const id of ids) {
    if (signal?.aborted) throw new Error('统计被中止了。');
    let h;
    try { h = await api(historyUrl(key, id, now, days), signal); } catch { failed++; continue; }
    const p = timeProfile(h?.points, timeZone);
    if (!p) { thin++; continue; }
    items.push({ id, name: h?.item?.name ?? `item ${id}`, ...p });
  }
  if (!items.length) throw new Error(failed ? 'Forever AH 的历史价格这次读不到。' : '历史价格还不够一周，暂时算不出时段规律。');
  return { v: STATS_V, builtAt: new Date(now).toISOString(), key, timeZone, asked: ids.length, failed, thin, days: Math.max(...items.map((x) => x.days)), items };
}

// ---- the stored file: { [house key]: stats } ----
export const TIMES_FILE = 'market-times.json';
export function readTimes(dataDir, key) {
  try {
    const j = JSON.parse(fs.readFileSync(path.join(dataDir, TIMES_FILE), 'utf8'));
    const s = j && typeof j === 'object' ? j[String(key)] : null;
    return s && Array.isArray(s.items) && Number.isFinite(Date.parse(s.builtAt)) ? s : null;
  } catch { return null; }
}
export function writeTimes(dataDir, key, stats) {
  const file = path.join(dataDir, TIMES_FILE);
  let all = {};
  try { const j = JSON.parse(fs.readFileSync(file, 'utf8')); if (j && typeof j === 'object' && !Array.isArray(j)) all = j; } catch { /* a new file */ }
  all[String(key)] = stats;
  fs.mkdirSync(dataDir, { recursive: true });
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(all));
  fs.renameSync(tmp, file);
}

function ageText(builtAt, now) {
  const min = Math.max(0, Math.round((now - Date.parse(builtAt)) / 60000));
  return min < 90 ? `${min} 分钟前算的` : min < 48 * 60 ? `${Math.round(min / 60)} 小时前算的` : `${Math.round(min / 1440)} 天前算的`;
}

// stats: what collectTimes returned (or readTimes read); note: an extra first-paragraph line (e.g. "being updated");
// week: the weekday lines of ./marketindex.js, their credit last
export function timesText({ stats, faction, server = '欧服 PvP', now = Date.now(), note, week }) {
  const side = faction === 'alliance' ? '联盟' : '部落';
  const items = stats.items ?? [];
  const o = overall(items);
  const lines = [
    `买卖时段统计 · ${server} ${side}拍卖行（Forever AH forever-ah.com 的逐小时快照，数据来自暴雪 Battle.net API；清单里 ${items.length} 种物品、近 ${stats.days} 天；`
      + `时间是这台电脑的时区 ${stats.timeZone}；${ageText(stats.builtAt, now)}）`,
  ];
  if (note) lines.push(note);
  lines.push('算法：每个小时的价格（挂单里第 10 百分位的单价）除以当天的中位价，再按一天里的钟点取各天的中位数；比较的是连续 3 小时的时段。');
  if (o.cheap && o.dear && stats.v === STATS_V) {       // an older file lacks what the check needs; it is being replaced
    const two = `${span(o.cheap.start)}和${span(o.dear.start)}`, swing = `${Math.round(o.swing * 1000) / 10}%`;
    lines.push(o.swing < SWING_MIN ? `整体：几点买卖差别不大，${two}只差约 ${swing}。`
      : o.repeats === null ? `整体：${two}相差约 ${swing}，但天数还不够，分不清是不是规律。`
      : o.repeats < REPEAT_MIN ? `整体：${two}相差约 ${swing}，但前一半日子和后一半日子对不上，不能当规律。`
      : `整体：一天里 ${span(o.cheap.start)}最便宜（比当天中位价 ${pct(o.cheap.ratio)}），${span(o.dear.start)}最贵（${pct(o.dear.ratio)}）。想买就挑便宜的时段去看，想卖就在贵的时段前挂上。`);
  }
  if (o.most && o.least && o.most.ratio / o.least.ratio >= 1.2) {
    lines.push(`挂单：${span(o.most.start)}最多（比当天中位数 ${pct(o.most.ratio)}），${span(o.least.start)}最少（${pct(o.least.ratio)}）；挂单多的时候更容易碰到低价货。`);
  }
  const good = items.filter(steady).sort((a, b) => b.swing - a.swing);
  lines.push(`【哪些物品的时段差最明显】日内价差 ${Math.round(SWING_MIN * 100)}% 以上、而且七成以上的日子都成立的有 ${good.length} 种${good.length > SHOW ? `，列前 ${SHOW}` : ''}：`);
  for (const p of good.slice(0, SHOW)) {
    lines.push(`- ${p.name}（item:${p.id}）${p.swing >= SWING_FOR_FLIP ? '【价差够倒卖】' : ''}：${span(p.cheap.start)}最便宜（${pct(p.cheap.ratio)}），${span(p.dear.start)}最贵（${pct(p.dear.ratio)}），`
      + `日内价差约 ${Math.round(p.swing * 100)}%，${p.both} 天里 ${p.held} 天成立`);
  }
  if (!good.length) lines.push('这些物品一天里的价格都差不多，没有稳定的便宜时段或贵的时段。');
  if (!week) lines.push('星期几：每日价格（Umbral Market）现在读不到，过几分钟再问。');
  const flips = good.filter((p) => p.swing >= SWING_FOR_FLIP).length;
  lines.push(`说明：同一天里低买高卖要有 ${Math.round(ROI_NEAR * 100)}% 净利，日内价差得到 ${Math.round(SWING_FOR_FLIP * 100)}% 左右（让价 ${HAGGLE * 100}%、手续费 ${AH_CUT * 100}%），`
    + `${flips ? `这次有 ${flips} 种到了这个水平` : '这次没有哪种到这个水平'}；其余的用处是选时间：在便宜的时段进货，在贵的时段出货。`
    + '这些是挂单价不是成交价，贵的时段挂得出去不等于卖得掉；规律是过去的统计，不保证明天还成立。');
  lines.push('https://forever-ah.com/', ...(week ?? []));
  return lines.join('\n');
}

// One run at a time per auction house; a question never waits for a run.
export function makeTimes(api, { dataDir, log = () => {}, ids, signal: life } = {}) {
  const running = new Map();   // key -> Promise<stats>
  const dir = () => (typeof dataDir === 'function' ? dataDir() : dataDir);
  const start = (key) => {
    if (running.has(key)) return running.get(key);
    const t0 = Date.now();
    const p = (async () => {
      const stats = await collectTimes(api, key, ids, { signal: life });
      writeTimes(dir(), key, stats);
      log(`买卖时段统计：${stats.items.length} 种物品、${stats.days} 天，用时 ${Math.round((Date.now() - t0) / 1000)} 秒`);
      return stats;
    })();
    running.set(key, p);
    p.catch((e) => log(`买卖时段统计失败：${e?.message}`)).finally(() => running.delete(key));
    return p;
  };
  return {
    read: (key) => readTimes(dir(), key),
    fresh: (stats, now = Date.now()) => !!stats && stats.v === STATS_V && now - Date.parse(stats.builtAt) < FRESH_MS,
    busy: (key) => running.has(key),
    refresh: start,
  };
}

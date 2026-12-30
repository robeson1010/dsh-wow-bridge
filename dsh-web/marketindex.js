// The market index ("大盘"): one price curve for a whole group of items, and which weekday it is cheap or dear, from
// Umbral Market's daily prices of one auction house (./umbral.js reads them; up to 90 days). No DSH imports, no requests.
//   curve (levels): how far the items are from their own usual price that day (logarithms), averaged with a tenth of the
//     items cut off on each side. Adding up daily changes instead (chain) drifts: sudden
//     jumps are cut away on their day, the slow way back is not (2026-12-29: consumables -5% in 42 days, really +10%).
//   weekday: the chained daily changes against the average of the seven days around it (three before, three after),
//     which takes the trend and the drift out; per weekday the mean of that over the weeks.
//   Is it a pattern or luck? For every week the cheapest and the dearest weekday are picked from the OTHER weeks, then
//     looked up in this one. And the weeks are turned against each other (every week's days moved on by a random number
//     of places) SHUFFLES times: how often are the weekdays then as uneven (sum of squares) as they really are? Told as a
//     pattern only when the first held in HOLD_MIN of at least MIN_WEEKS weeks, the second came out under LUCK_MAX, and
//     the cheapest and the dearest day are GAP_MIN apart. (Without the second one random price walk in four passed. The
//     gap instead of the squares changed its mind from one day to the next.) First run (EU PvP Horde, 2026-12-29, seven
//     weeks): Saturday cheap, Wednesday/Thursday dear; the flasks alone did not pass.
// A day is a UTC day (Umbral's daily values are), which for Europe and the evening is also the player's day.
import { WATCH_IDS } from './watchlist.js';
import { CONSUMABLES } from './consumables.js';
import { AH_CUT, HAGGLE } from './foreverah.js';

const DAY = 86400;
const CUT = 10;                       // one in ten items is cut off on each side
const MIN_ITEMS = 3;                  // fewer items with a price: no value that day (chain: no change)
const MIN_DAYS = 7;                   // an item needs a price on this many days to have a usual level
const TURNS = 50;                     // at most; a few are enough
export const SHOW_DAYS = 42;          // days on the curve
export const MIN_WEEKS = 4;
export const GAP_MIN = 0.03;
export const HOLD_MIN = 0.7;
export const LUCK_MAX = 0.05;
const SHUFFLES = 20000;               // about 0.1 s for all groups, once an hour
export const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

const kinds = (...k) => CONSUMABLES.filter(([, , kind]) => k.includes(kind)).map(([id]) => id);
// the first two are the curves in the game window
export const GROUPS = [
  { key: 'common', name: '常用物品', ids: WATCH_IDS },
  { key: 'use', name: '消耗品', ids: CONSUMABLES.map(([id]) => id) },
  { key: 'elixir', name: '药剂和药水', ids: kinds('药剂', '药水') },
  { key: 'flask', name: '合剂', ids: kinds('合剂') },
];

const mean = (a) => a.reduce((n, x) => n + x, 0) / a.length;
const median = (a) => { const s = [...a].sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const ratio = (x) => Math.exp(x) - 1;
export const weekdayOf = (day) => (Math.floor(day / DAY) + 3) % 7;      // 0 = Monday; 1 January 1970 was a Thursday

const trimmed = (a) => { const x = [...a].sort((p, q) => p - q), k = Math.floor(x.length / CUT); return mean(x.slice(k, x.length - k)); };

// rows: one array of daily prices per item (undefined: none that day) -> the curve as logarithms (undefined: no value).
// Every price is taken as the item's own usual level plus the day's level; the two are found in turns, so an item that
// came on the market halfway counts from its first week on without lifting or lowering the curve.
export const usable = (row) => row.filter((p) => p > 0).length >= MIN_DAYS;
export function levels(rows, length) {
  const logs = rows.filter(usable).map((r) => r.map((p) => (p > 0 ? Math.log(p) : undefined)));
  const perDay = Array.from({ length }, (_, i) => logs.map((r, k) => [k, r[i]]).filter(([, x]) => x !== undefined));
  let day = Array(length).fill(0);
  for (let turn = 0; turn < TURNS; turn++) {
    const own = logs.map((r) => { let s = 0, n = 0; for (let i = 0; i < length; i++) if (r[i] !== undefined && day[i] !== undefined) { s += r[i] - day[i]; n++; } return n ? s / n : 0; });
    const raw = perDay.map((list) => (list.length >= MIN_ITEMS ? trimmed(list.map(([k, x]) => x - own[k])) : undefined));
    const some = raw.filter((x) => x !== undefined), middle = some.length ? mean(some) : 0;      // only the differences between days mean anything
    const next = raw.map((x) => (x === undefined ? undefined : x - middle));
    const moved = Math.max(0, ...next.map((x, i) => (x === undefined ? 0 : Math.abs(x - (day[i] ?? 0)))));
    day = next;
    if (moved < 1e-4) break;                // a hundredth of a percent
  }
  return day;
}

// the same rows -> the daily changes added up, 0 on the first day: only for comparing days close together
export function chain(rows, length) {
  const out = [0];
  for (let i = 1; i < length; i++) {
    const x = [];
    for (const r of rows) if (r[i] > 0 && r[i - 1] > 0) x.push(Math.log(r[i] / r[i - 1]));
    out.push(out[i - 1] + (x.length >= MIN_ITEMS ? trimmed(x) : 0));
  }
  return out;
}

// off: { week, wd, x } per day -> how often weeks turned at random against each other make the weekdays as uneven as they are
// (always the same random numbers: the answer must not change from one question to the next)
function luckOf(off) {
  const weeks = new Map(), sum = new Float64Array(7), n = new Float64Array(7);
  for (const o of off) (weeks.get(o.week) ?? weeks.set(o.week, []).get(o.week)).push(o);
  const lists = [...weeks.values()];
  const uneven = (turn) => {
    sum.fill(0); n.fill(0);
    for (const list of lists) { const by = turn(); for (const o of list) { const d = (o.wd + by) % 7; sum[d] += o.x; n[d]++; } }
    let s = 0;
    for (let d = 0; d < 7; d++) if (n[d]) s += sum[d] * sum[d] / n[d];
    return s;
  };
  const real = uneven(() => 0) - 1e-12;
  let seed = 1, as = 0;
  const random = () => (seed = (seed * 48271) % 2147483647) % 7;
  for (let k = 0; k < SHUFFLES; k++) if (uneven(random) >= real) as++;
  return as / SHUFFLES;
}

// days: unix seconds of each day; level: chain(); curve: levels(), for what a trade really brought. null with too few
// weeks for every weekday.
export function weekdayPattern(days, level, curve = level) {
  const off = [];                     // { week, wd, x }: a day against the seven around it
  for (let i = 3; i + 3 < days.length; i++) {
    if (days[i + 3] - days[i - 3] !== 6 * DAY) continue;        // a day is missing in between
    const wd = weekdayOf(days[i]);
    off.push({ week: Math.floor(days[i] / DAY) - wd, wd, x: level[i] - mean(level.slice(i - 3, i + 4)) });
  }
  const byDay = (list) => WEEKDAYS.map((_, d) => list.filter((o) => o.wd === d).map((o) => o.x));
  const extremes = (list) => {
    const m = byDay(list).map((v) => (v.length ? mean(v) : NaN));
    if (m.some(Number.isNaN)) return null;
    return { means: m, cheap: m.indexOf(Math.min(...m)), dear: m.indexOf(Math.max(...m)) };
  };
  if (byDay(off).some((v) => v.length < MIN_WEEKS)) return null;
  const all = extremes(off);
  let weeks = 0, held = 0;
  for (const week of new Set(off.map((o) => o.week))) {
    const others = extremes(off.filter((o) => o.week !== week)), own = off.filter((o) => o.week === week);
    const a = own.find((o) => o.wd === others?.cheap), b = own.find((o) => o.wd === others?.dear);
    if (!a || !b) continue;
    weeks++;
    if (a.x < b.x) held++;
  }
  const gap = ratio(all.means[all.dear] - all.means[all.cheap]), luck = luckOf(off);
  // what the player is told: in how many weeks (Monday to Sunday) the cheap day really was cheaper than the dear one
  let pairs = 0, lower = 0;
  for (let i = 0; i < days.length; i++) {
    if (weekdayOf(days[i]) !== all.cheap) continue;
    const j = days.indexOf(days[i] + (all.dear - all.cheap) * DAY);
    if (j >= 0 && curve[i] !== undefined && curve[j] !== undefined) { pairs++; if (curve[i] < curve[j]) lower++; }
  }
  // bought on the cheap day, sold on the next dear one: the index's change, the trend included
  const trips = [];
  for (let i = 0; i < days.length; i++) {
    if (weekdayOf(days[i]) !== all.cheap) continue;
    const j = days.indexOf(days[i] + ((all.dear - all.cheap + 7) % 7) * DAY);
    if (j > i && curve[i] !== undefined && curve[j] !== undefined) trips.push(curve[j] - curve[i]);
  }
  return {
    days: all.means.map(ratio), cheap: all.cheap, dear: all.dear, gap, held, weeks, pairs, lower, trip: trips.length ? ratio(median(trips)) : undefined, trips: trips.length,
    luck, steady: weeks >= MIN_WEEKS && held / weeks >= HOLD_MIN && luck < LUCK_MAX && gap >= GAP_MIN,
  };
}

// The /history answer of one house -> { asOf, days, groups: [{ key, name, n, levels (first shown day = 100; null: none), change7,
// span (days, at most 30), low, high: { day, away } within them, week }] }, or null when it has less than two weeks.
export function marketIndex(history, now = Date.now(), asOf = now / 1000) {
  const mkt = (history?.fields ?? []).indexOf('mkt'), today = Math.floor(now / 1000 / DAY) * DAY;
  const at = (Array.isArray(history?.days) ? history.days : []).map((d, i) => [d, i]).filter(([d]) => Number.isInteger(d) && d % DAY === 0 && d <= today).sort((a, b) => a[0] - b[0]);
  if (mkt < 0 || at.length < 14) return null;
  const days = at.map(([d]) => d), groups = [];
  for (const g of GROUPS) {
    const rows = g.ids.map((id) => history.items?.[id]).filter(Array.isArray)
      .map((cells) => at.map(([, i]) => { const v = cells[i]?.[mkt]; return typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : undefined; }));
    const last = rows.filter((r) => usable(r) && (r.at(-1) || r.at(-2))).length;
    if (last < MIN_ITEMS) continue;
    const level = levels(rows, days.length), end = level.findLastIndex((x) => x !== undefined);
    const month = [];                                                       // the last day and the 29 before
    for (let i = 0; i <= end; i++) if (level[i] !== undefined && days[i] > days[end] - 30 * DAY) month.push(i);
    if (month.length < 2) continue;
    const lowAt = month.reduce((a, b) => (level[b] < level[a] ? b : a)), highAt = month.reduce((a, b) => (level[b] > level[a] ? b : a));
    const weekAgo = days.indexOf(days[end] - 7 * DAY), shown = level.slice(-SHOW_DAYS), first = shown.find((x) => x !== undefined);
    groups.push({
      key: g.key, name: g.name, n: last,
      levels: shown.map((x) => (x === undefined ? null : 100 * Math.exp(x - first))),
      change7: level[weekAgo] === undefined ? undefined : ratio(level[end] - level[weekAgo]),
      span: (days[end] - days[month[0]]) / DAY + 1,
      low: { day: days[lowAt], away: ratio(level[end] - level[lowAt]) }, high: { day: days[highAt], away: ratio(level[end] - level[highAt]) },
      week: weekdayPattern(days, chain(rows, days.length), level),
    });
  }
  return groups.length ? { asOf, days: days.slice(-SHOW_DAYS), groups } : null;
}

// ---- texts ----
const pct = (x) => { const v = Math.abs(x) < 0.0995 ? (Math.round(x * 1000) / 10).toFixed(1) : String(Math.round(x * 100)); return `${Number(v) > 0 ? '+' : ''}${Number(v) === 0 ? '0' : v}%`; };
const by = (x) => `${Math.abs(x) < 0.0095 ? (Math.abs(x) * 100).toFixed(1) : Math.round(Math.abs(x) * 100)}%`;
export const dateText = (day) => { const d = new Date(day * 1000); return `${d.getUTCMonth() + 1} 月 ${d.getUTCDate()} 日`; };
const agoText = (asOf, now) => { const m = Math.max(0, Math.round((now / 1000 - asOf) / 60)); return m < 90 ? `${m} 分钟前的快照` : `${Math.round(m / 60)} 小时前的快照`; };

// what the game window says, in its two languages (the chat only speaks Chinese). No ";" in them: it splits the packet
const NAMES_EN = { common: 'common items', use: 'consumables', elixir: 'elixirs and potions', flask: 'flasks' };
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const cut = `${HAGGLE * 100}%`, fee = `${AH_CUT * 100}%`;
const PHRASES = {
  zh: {
    weekdays: WEEKDAYS, date: dateText, name: (g) => g.name, list: (names) => names.join('、'), days: (d) => d.join('、'),
    lowest: (n) => `就是近 ${n} 天的最低点`, highest: (n) => `就是近 ${n} 天的最高点`,
    between: (n, low, up, high, down) => `比近 ${n} 天的最低点（${low}）高 ${up}，比最高点（${high}）低 ${down}`,
    now: (who, week, where) => `${who}：${week ? `7 天 ${week}，` : ''}${where}`, stop: '。',
    noDay: '现在看不出哪个星期几更便宜，按价格买就行，不用等日子。',
    today: (date, utc, day) => `今天（${date}${utc ? '，按 UTC 日期' : ''}）是${day}`,
    buyNow: (today, who, dear) => `${today}，${who}通常今天最便宜，要囤货可以今天买；要卖，等${dear}前后。`,
    wait: (today, who, day, date, dear) => `${today}。${who}不急用的，等${day}（${date}）再买；要卖，挑${dear}前后挂上。`,
    other: (who, day, date, dear) => `${who}是${day}（${date}）最便宜，${dear}最贵。`,
    rest: (who) => `${who}看不出这样的规律，按价格买。`,
    trip: (net, buy, sell, who, n, lost, x, left) => `只靠日子倒卖${net < 0.05 ? '不划算' : '赚得不多'}：${buy}买、下个${sell}卖，${who}最近 ${n} 次的中位数是${lost ? '跌' : '涨'} ${x}，扣掉让价 ${cut} 和手续费 ${fee} ${net < 0 ? '还亏' : '只赚'} ${left}。`,
    end: '这只是最近几周的统计，节日、新团本会打乱它。',
  },
  en: {
    weekdays: ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'],
    date: (day) => { const d = new Date(day * 1000); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; },
    name: (g) => NAMES_EN[g.key] ?? g.name, list: (names) => names.join(' and '), days: (d) => d.join(' or '),
    lowest: (n) => `at the low of the last ${n} days`, highest: (n) => `at the high of the last ${n} days`,
    between: (n, low, up, high, down) => `${up} above the low (${low}) and ${down} below the high (${high}) of the last ${n} days`,
    now: (who, week, where) => `${cap(who)}: ${week ? `${week} in 7 days, ` : ''}${where}`, stop: '.',
    noDay: 'No weekday is clearly cheaper now: go by the price, there is no day worth waiting for.',
    today: (date, utc, day) => `Today (${date}${utc ? ', UTC' : ''}) is ${day}`,
    buyNow: (today, who, dear) => `${today}, usually the cheapest day for ${who}: a good day to stock up. To sell, wait for ${dear}.`,
    wait: (today, who, day, date, dear) => `${today}. For ${who} you do not need yet, wait for ${day} (${date}). To sell, post around ${dear}.`,
    other: (who, day, date, dear) => `${cap(who)}: cheapest on ${day} (${date}), dearest on ${dear}.`,
    rest: (who) => `${cap(who)}: no such pattern, go by the price.`,
    trip: (net, buy, sell, who, n, lost, x, left) => `Flipping by weekday alone ${net < 0.05 ? 'does not pay' : 'pays little'}: bought on ${buy} and sold the next ${sell}, ${who} ${lost ? 'lost' : 'gained'} ${x} (median of the last ${n} times). After undercutting by ${cut} and the ${fee} fee that is ${net < 0 ? 'a loss' : 'only a gain'} of ${left}.`,
    end: 'This is only what the last few weeks show. Holidays and new raids upset it.',
  },
};

const nowLine = (g, P = PHRASES.zh) => P.now(P.name(g), g.change7 === undefined ? '' : pct(g.change7),
  g.low.away < 0.005 ? P.lowest(g.span) : g.high.away > -0.005 ? P.highest(g.span)
    : P.between(g.span, P.date(g.low.day), by(g.low.away), P.date(g.high.day), by(g.high.away)));
const weekLine = (g) => {
  const w = g.week;
  if (!w) return `${g.name}：能用的天数还不够，看不出星期规律`;
  if (w.gap < GAP_MIN) return `${g.name}：星期几差别不大（最便宜和最贵的一天只差 ${by(w.gap)}）`;
  if (!w.steady) return `${g.name}：没有稳定的星期规律（平均最便宜和最贵的一天差 ${by(w.gap)}，几周的数据还分不清是规律还是巧合）`;
  return `${g.name}：${WEEKDAYS[w.cheap]}最便宜（比前后一周的平均 ${pct(w.days[w.cheap])}），${WEEKDAYS[w.dear]}最贵（${pct(w.days[w.dear])}），${w.pairs} 周里有 ${w.lower} 周${WEEKDAYS[w.cheap]}比${WEEKDAYS[w.dear]}便宜`;
};

// What to do with it, for the groups given: a few sentences, also shown in the game window. The days are UTC days
// as the prices are; where this computer's calendar says otherwise, the sentence says so.
export function advice(groups, now = Date.now(), lang = 'zh') {
  const P = lang === 'en' ? PHRASES.en : PHRASES.zh, day = (i) => P.weekdays[i], names = (list) => P.list(list.map(P.name));
  const today = Math.floor(now / 1000 / DAY) * DAY, wd = weekdayOf(today), out = [];
  const g = groups.find((x) => x.week?.steady);
  if (!g) return [P.noDay];
  const w = g.week, wait = (w.cheap - wd + 7) % 7, same = groups.filter((x) => x.week?.steady && x.week.cheap === w.cheap);
  const dear = P.days([...new Set(same.map((x) => x.week.dear))].sort().map(day));
  const date = P.today(P.date(today), (new Date(now).getDay() + 6) % 7 !== wd, day(wd));
  out.push(wait === 0 ? P.buyNow(date, names(same), dear) : P.wait(date, names(same), day(w.cheap), P.date(today + wait * DAY), dear));
  for (const x of groups) if (x.week?.steady && !same.includes(x)) out.push(P.other(P.name(x), day(x.week.cheap), P.date(today + ((x.week.cheap - wd + 7) % 7) * DAY), day(x.week.dear)));
  const rest = groups.filter((x) => !x.week?.steady);
  if (rest.length) out.push(P.rest(names(rest)));
  if (w.trip !== undefined) {
    const net = (1 + w.trip) * (1 - HAGGLE) * (1 - AH_CUT) - 1;      // resold as foreverah.js netOf counts it
    out.push(P.trip(net, day(w.cheap), day(w.dear), P.name(g), w.trips, w.trip < 0, by(w.trip), by(net)));
  }
  out.push(P.end);
  return out;
}

export const INDEX_HEAD = '大盘指数 · ';
export const WEEK_HEAD = '【星期几】每天的指数和前后一周平均比';
export const weekLines = (index) => [`${WEEK_HEAD}（按 UTC 日期，Umbral Market 的每日价格）：`, ...index.groups.map((g) => `- ${weekLine(g)}`)];
export function indexText({ index, faction, server = '欧服 PvP', credit, now = Date.now() }) {
  return [
    `${INDEX_HEAD}${server} ${faction === 'alliance' ? '联盟' : '部落'}拍卖行（Umbral Market，${agoText(index.asOf, now)}）`,
    `算法：一组物品每天的价格和它们各自平时的价格比，取平均，连成一条线。${index.groups.map((g) => `${g.name} ${g.n} 种`).join('、')}。`,
    '【现在】', ...index.groups.map((g) => `- ${nowLine(g)}`),
    ...weekLines(index),
    '【建议】', ...advice(index.groups, now).map((t) => `- ${t}`),
    ...(credit ? [credit] : []),
  ].join('\n');
}

// what the addon's window draws (addon/DSHChat/MarketIndex.lua): "I1;<snapshot>;<first day>", "H;<auction house>", then per
// curve "G;<name>;<items>;<index x10 per day, empty: no value>", "W;<name>;<steady 0|1>;<seven weekdays, tenths of a
// percent>", and "T;<sentence>". Errors: "E1;<why>". The sentences are about the two curves only. lang "en": names and
// sentences in English; the house stays as it is (the addon says it in its language, Core.House).
const plain = (s) => String(s).replace(/[;\r\n]/g, ' ');
export function indexPacket(index, house = '', now = Date.now(), lang = 'zh') {
  const P = lang === 'en' ? PHRASES.en : PHRASES.zh, name = (g) => plain(cap(P.name(g)));
  const first = index.days[0], n = Math.round((index.days.at(-1) - first) / DAY) + 1, groups = index.groups.slice(0, 2);
  const lines = [`I1;${Math.floor(index.asOf)};${first}`, `H;${plain(house)}`];
  for (const g of groups) {
    const v = Array.from({ length: n }, (_, i) => { const k = index.days.indexOf(first + i * DAY); return g.levels[k] ? Math.round(g.levels[k] * 10) : ''; });
    lines.push(`G;${name(g)};${g.n};${v.join(',')}`);
  }
  for (const g of groups) if (g.week) lines.push(`W;${name(g)};${g.week.steady ? 1 : 0};${g.week.days.map((x) => Math.round(x * 1000)).join(',')}`);
  for (const g of groups) lines.push(`T;${plain(nowLine(g, P))}${P.stop}`);
  for (const t of advice(groups, now, lang)) lines.push(`T;${plain(t)}`);
  return lines.join('\n');
}

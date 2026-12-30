// Offline test of the market index (dsh-web/marketindex.js): the curve, the weekdays, the texts, the addon's packet, and
// the two views of wow_flip_market that use it. Made-up prices, no requests. Run: node test/marketindex_offline.mjs
import assert from 'node:assert/strict';
import { register } from 'node:module';
import { chain, levels, weekdayPattern, weekdayOf, marketIndex, indexText, indexPacket, weekLines, advice, GROUPS, INDEX_HEAD, WEEK_HEAD, SHOW_DAYS } from '../dsh-web/marketindex.js';
import { indexReply } from '../dsh-web/umbral.js';
import { withCurve } from '../dsh-web/lib/answer.mjs';

// the tool module needs DSH's own package: a stand-in
register('data:text/javascript,' + encodeURIComponent("export async function resolve(s, c, n) { return s === '@deepseek-ai/dsh-tools' ? { url: 'data:text/javascript,export const defineTool = (t) => t;', shortCircuit: true } : n(s, c); }"));
const { tools } = await import('../dsh-web/wowf-market-tools.js');

const DAY = 86400, near = (a, b, e = 1e-9) => Math.abs(a - b) < e;
assert.equal(weekdayOf(Date.parse('2026-12-28T00:00:00Z') / 1000), 0, 'a Monday');
assert.equal(weekdayOf(Date.parse('2026-12-27T00:00:00Z') / 1000), 6, 'a Sunday');

// ---- the curve ----
const flat = (n, f) => Array.from({ length: n }, (_, i) => f(i));
{
  const rows = flat(10, (k) => flat(4, (i) => (k + 1) * 100 * [1, 1.1, 1.1, 0.99][i]));
  const c = chain(rows, 4);
  assert.ok(near(c[1], Math.log(1.1)) && near(c[2], c[1]) && near(c[3], Math.log(0.99)), 'the common change, whatever the items cost');
  rows[0][1] = 1e9;                             // one wild price: cut off, on the way up and on the way down
  assert.ok(near(chain(rows, 4)[1], Math.log(1.1)) && near(chain(rows, 4)[3], Math.log(0.99)));
  rows.push([undefined, undefined, 5, 5 * 0.9], [7, undefined, undefined, 7]);   // new and missing items do not move it
  assert.ok(near(chain(rows, 4)[2], c[2]));
  assert.deepEqual(chain([[1, 2], [1, 2]], 2), [0, 0], 'too few items: it stays');
  assert.deepEqual(chain([], 3), [0, 0, 0]);
  // every day a tenth of the items jumps up and comes back slowly: nothing has changed after a round, chain() drifts, levels() does not
  const jumpy = flat(40, (k) => flat(40, (i) => 1000 * Math.exp(Math.max(0, 1 - ((i + k) % 10) * 0.12))));
  const lv = levels(jumpy, 40), ch = chain(jumpy, 40);
  assert.ok(Math.abs(lv[39] - lv[9]) < 1e-9 && ch[39] - ch[9] < -0.5, `${lv[39] - lv[9]} ${ch[39] - ch[9]}`);
  // three items double in 20 days; three dear ones come on the market on day 10 and rise with them: no jump, no brake
  const late = flat(6, (k) => flat(20, (i) => (k > 2 && i < 10 ? undefined : (k > 2 ? 900 : 5) * (k + 1) * 2 ** (i / 19))));
  const ll = levels(late, 20);
  assert.ok(ll.every((x, i) => Math.abs(x - ll[0] - Math.log(2) * i / 19) < 2e-3), String(ll));
  late.push(flat(20, (i) => (i === 19 ? 1e9 : undefined)));        // priced on too few days: not used
  assert.deepEqual(levels(late, 20), ll);
  const hole = levels(flat(4, () => flat(9, (i) => (i === 1 ? undefined : 5))), 9);
  assert.ok(hole[1] === undefined && hole.filter((x) => Math.abs(x) < 1e-9).length === 8, 'a day without prices has no value');
}

// ---- the weekdays ----
const NOW = Date.parse('2026-12-29T19:00:00Z'), TODAY = Math.floor(NOW / 1000 / DAY) * DAY;
const daysOf = (n) => flat(n, (i) => TODAY - (n - 1 - i) * DAY);
const SHAPE = [0, 0.01, 0.05, 0.03, -0.02, -0.06, -0.02];             // Saturday cheap, Wednesday dear
{
  const days = daysOf(50), trend = (i) => 0.02 * i;
  const w = weekdayPattern(days, days.map((d, i) => trend(i) + SHAPE[weekdayOf(d)]));
  assert.ok(w.steady && w.cheap === 5 && w.dear === 2 && w.held === w.weeks && w.weeks >= 5 && w.lower === w.pairs && w.pairs >= 5 && w.luck < 0.001, JSON.stringify(w));
  const m = SHAPE.reduce((a, b) => a + b, 0) / 7;
  assert.ok(w.days.every((x, d) => near(x, Math.exp(SHAPE[d] - m) - 1)), 'a steady rise is not taken for a pattern');
  assert.ok(near(w.trip, Math.exp(0.11 + 0.08) - 1, 1e-6), 'Saturday to Wednesday: the pattern and four days of the trend');
  // told is what the prices did: rising 6% a day, Saturday is dearer than the Wednesday before it, pattern or not
  const steep = weekdayPattern(days, days.map((d, i) => 0.06 * i + SHAPE[weekdayOf(d)]));
  assert.ok(steep.steady && steep.lower === 0 && steep.pairs >= 6, JSON.stringify(steep));
  // a rise alone, one cheap Saturday alone, noise: nothing to tell
  assert.equal(weekdayPattern(days, days.map((_, i) => trend(i))).steady, false);
  assert.equal(weekdayPattern(days, days.map((d, i) => (i === 25 ? -1 : 0))).steady, false);
  let seed = 7, steady = 0;
  const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648 - 0.5; };
  for (let k = 0; k < 200; k++) { let x = 0; if (weekdayPattern(days, days.map(() => (x += rnd() * 0.15))).steady) steady++; }
  console.log(`   random walks taken for a pattern: ${steady} of 200`);
  assert.ok(steady < 20, String(steady));
  assert.equal(weekdayPattern(daysOf(30), flat(30, () => 0)), null, 'under four of every weekday');
  const hole = days.filter((_, i) => i !== 20);
  assert.ok(weekdayPattern(hole, hole.map((d) => SHAPE[weekdayOf(d)])).steady, 'a missing day');
}

// ---- the whole index ----
const FIELDS = ['minp', 'mkt', 'med', 'qty'];
const allIds = [...new Set(GROUPS.flatMap((g) => g.ids))];
const historyOf = (n, level) => {
  const days = daysOf(n);
  return { days, fields: FIELDS, items: Object.fromEntries(allIds.map((id, k) => [id, days.map((d, i) => (k % 9 === 4 && i % 11 === 3 ? null : [1, Math.round(1e6 * (k + 1) * Math.exp(level(i, d))), 1, 1]))])) };
};
const H = historyOf(50, (i, d) => SHAPE[weekdayOf(d)] + (i < 30 ? i * 0.01 : 0.3 - (i - 30) * 0.02));
const I = marketIndex(H, NOW, NOW / 1000 - 7200);
assert.deepEqual(I.groups.map((g) => g.key), ['common', 'use', 'elixir', 'flask']);
assert.ok(I.days.length === SHOW_DAYS && I.days.at(-1) === TODAY && I.groups.every((g) => g.levels.length === SHOW_DAYS && near(g.levels[0], 100) && g.week.steady));
{
  const g = I.groups[0], n = 49;                       // today, a Tuesday; the top was a Wednesday around day 30
  assert.ok(near(g.change7, Math.exp(-0.14) - 1, 2e-3), String(g.change7));
  assert.ok(I.days.includes(g.high.day) && weekdayOf(g.high.day) === 2 && g.high.away < -0.2 && g.low.away >= 0, JSON.stringify([g.low, g.high, n]));
}
assert.equal(marketIndex(historyOf(13, () => 0), NOW), null, 'under two weeks');
assert.equal(marketIndex(null, NOW), null);
assert.equal(marketIndex({}, NOW), null);
assert.equal(marketIndex({ days: H.days, fields: ['minp'], items: H.items }, NOW), null);
assert.equal(marketIndex({ ...H, items: {} }, NOW), null);
assert.equal(marketIndex({ ...H, items: { [allIds[0]]: 'x', [allIds[1]]: [1, 2] } }, NOW), null);
{ // days in another order, a day from the future, odd values
  const turn = (a) => [...a].reverse();
  const odd = { days: [...turn(H.days), TODAY + DAY], fields: FIELDS, items: Object.fromEntries(Object.entries(H.items).map(([id, c]) => [id, [...turn(c), [1, 9e9, 1, 1]]])) };
  odd.items[allIds[0]] = odd.items[allIds[0]].map(() => [1, 'x', null, -1]);
  const J = marketIndex(odd, NOW, I.asOf);
  assert.ok(J.days.at(-1) === TODAY && near(J.groups[2].levels.at(-1), I.groups[2].levels.at(-1), 1e-6) && J.groups[0].n === 39 && !odd.items[allIds[0]].some((c) => c[1] > 0));
}

// ---- the texts ----
const CREDIT = 'Data by Umbral Market: https://umbralmarket.com/forever';
const T = indexText({ index: I, faction: 'horde', credit: CREDIT, now: NOW });
assert.ok(T.startsWith(`${INDEX_HEAD}欧服 PvP 部落拍卖行（Umbral Market，2 小时前的快照）`) && T.endsWith(CREDIT), T);
assert.ok(T.includes(WEEK_HEAD) && /- 常用物品：周六最便宜（.*），周三最贵（.*），(\d) 周里有 \1 周周六比周三便宜/.test(T) && !/NaN|undefined|\{\{/.test(T), T);
assert.ok(T.includes('- 今天（12 月 29 日）是周二。常用物品、消耗品、药剂和药水、合剂不急用的，等周六（1 月 2 日）再买；要卖，挑周三前后挂上。'), T);
assert.equal(advice(I.groups.slice(0, 1), Date.parse('2027-01-02T12:00:00Z'))[0], '今天（1 月 2 日）是周六，常用物品通常今天最便宜，要囤货可以今天买；要卖，等周三前后。');
{ // only one group has a pattern; two with different dear days; a calendar that is already a day behind UTC
  const as = (g, week) => ({ ...g, week: { ...g.week, ...week } }), [a, b] = I.groups, tue = Date.parse('2026-12-29T19:00:00Z');
  const one = advice([as(a, { steady: false }), b], tue);
  assert.ok(one[0].includes('。消耗品不急用的') && one[1] === '常用物品看不出这样的规律，按价格买。', one.join('\n'));
  assert.ok(advice([a, as(b, { dear: 3 })], tue)[0].endsWith('要卖，挑周三、周四前后挂上。'));
  const sun = advice([a, as(b, { cheap: 6 }), as(I.groups[2], { steady: false })], tue);       // both steady, not the same day
  assert.ok(sun[0].includes('。常用物品不急用的') && sun[1] === '消耗品是周日（1 月 3 日）最便宜，周三最贵。' && sun[2] === '药剂和药水看不出这样的规律，按价格买。', sun.join('\n'));
  process.env.TZ = 'America/New_York';
  assert.ok(advice([a], Date.parse('2026-12-30T01:00:00Z'))[0].startsWith('今天（12 月 30 日，按 UTC 日期）是周三。'));
  process.env.TZ = 'UTC';
}
const none = marketIndex(historyOf(50, (i) => i * 0.01), NOW);
const nt = indexText({ index: none, faction: 'alliance', now: NOW });
assert.ok(nt.includes('联盟') && nt.includes('常用物品：星期几差别不大（最便宜和最贵的一天只差 0.0%）') && nt.includes('现在看不出哪个星期几更便宜') && nt.includes('就是近 30 天的最高点') && !nt.includes('倒卖'), nt);
const young = indexText({ index: marketIndex(historyOf(20, () => 0), NOW), faction: 'horde', now: NOW });
assert.ok(young.includes('能用的天数还不够') && young.includes('近 20 天') && !/NaN|undefined/.test(young), young);

// ---- the addon's packet ----
const P = indexPacket(I, '欧服 PvP 部落', NOW), L = P.split('\n');
assert.equal(L.splice(1, 1)[0], 'H;欧服 PvP 部落');
assert.equal(L[0], `I1;${Math.floor(I.asOf)};${I.days[0]}`);
assert.ok(L[1].startsWith('G;常用物品;40;1000,') && L[1].split(';')[3].split(',').length === SHOW_DAYS && L[2].startsWith('G;消耗品;128;1000,'), P);
assert.ok(/^W;常用物品;1;(-?\d+,){6}-?\d+$/.test(L[3]) && L[4].startsWith('W;消耗品;1;') && L.slice(5).every((l) => l.startsWith('T;')) && L.length >= 9, P);
assert.ok(Buffer.byteLength(P) < 4000, 'one mail slot');
{ // the window shows two groups: no advice from a third one
  const only = { ...I, groups: I.groups.map((g, i) => (i < 2 ? { ...g, week: { ...g.week, steady: false } } : g)) };
  const t = indexPacket(only, '', NOW);
  assert.ok(t.includes('T;现在看不出哪个星期几更便宜') && !t.includes('药剂和药水'), t);
  assert.ok(indexText({ index: only, faction: 'horde', now: NOW }).includes('药剂和药水、合剂不急用的'));
}
{ // a day is missing in the middle: an empty place, not a shift
  const h = { ...H, days: H.days.filter((_, i) => i !== 40), items: Object.fromEntries(Object.entries(H.items).map(([id, c]) => [id, c.filter((_, i) => i !== 40)])) };
  const v = indexPacket(marketIndex(h, NOW), '', NOW).split('\n')[2].split(';')[3].split(',');
  assert.ok(v.length === SHOW_DAYS + 1 && v[v.length - 10] === '' && v.filter((x) => !x).length === 1, String(v));
}
const EU = { region: 'eu', ruleset: 'pvp', faction: 'Horde', label: '欧服 PvP' }, asked = [];
const umbral = { house: async (...a) => { asked.push(a); return { index: I }; } };
assert.equal(await indexReply(EU, { umbral, now: NOW }), P);
assert.deepEqual(asked[0][0], { region: 'eu', ruleset: 'pvp', faction: 'horde' });
{ // the same packet in English: the numbers alike, the words not; the house stays for the addon to say
  const E = await indexReply(EU, { umbral, now: NOW, lang: 'en' }), e = E.split('\n'), zh = P.split('\n');
  assert.equal(e.length, zh.length);
  assert.ok(e[1] === zh[1] && !/[\u3000-\u9fff\uff00-\uffef]/.test(e.filter((_, i) => i !== 1).join('')) && Buffer.byteLength(E) < 4000 && !/NaN|undefined/.test(E), E);
  assert.ok(e[2].startsWith('G;Common items;40;') && e[2].split(';').slice(2).join() === zh[2].split(';').slice(2).join(), E);
  assert.ok(e.every((l) => !l.startsWith('T;') || l.split(';').length === 2) && e.includes('T;Today (29 Dec) is Tuesday. For common items and consumables you do not need yet, wait for Saturday (2 Jan). To sell, post around Wednesday.'), E);
  assert.equal(await indexReply(EU, { umbral, now: NOW, lang: 'constructor' }), P, 'an unknown language: Chinese');
  assert.match(await indexReply({ ...EU, region: 'cn' }, { umbral, now: NOW, lang: 'en' }), /^E1;The market curves work for EU and US servers only/);
  const as = (g, week) => ({ ...g, week: { ...g.week, ...week } }), [x, y] = I.groups, day = (s) => Date.parse(s);
  assert.equal(advice([x], day('2027-01-02T12:00:00Z'), 'en')[0], 'Today (2 Jan) is Saturday, usually the cheapest day for common items: a good day to stock up. To sell, wait for Wednesday.');
  assert.deepEqual(advice([x, as(y, { cheap: 6 })], NOW, 'en').slice(1, 2), ['Consumables: cheapest on Sunday (3 Jan), dearest on Wednesday.']);
  assert.ok(advice([as(x, { steady: false }), y], NOW, 'en').includes('Common items: no such pattern, go by the price.'));
  assert.equal(advice([as(x, { steady: false })], NOW, 'en')[0], 'No weekday is clearly cheaper now: go by the price, there is no day worth waiting for.');
}
assert.ok((await indexReply({ ...EU, region: 'cn' }, { umbral, now: NOW })).startsWith('E1;'));
assert.ok((await indexReply(EU, { umbral: { house: async () => ({ index: null }) }, now: NOW })).startsWith('E1;'));
assert.equal(await indexReply(EU, { umbral: { house: async () => ({ index: null }), lastIndex: () => I }, now: NOW }), P, 'an empty history: the last one');
assert.ok((await indexReply(EU, { umbral: { house: async () => { throw new Error('HTTP 500'); } }, log: () => { throw new Error('log'); }, now: NOW })).startsWith('E1;Umbral Market 现在读不到'));

{ // Umbral goes down after a good read: the curve of the last day is still shown, prices are not
  const { makeUmbral, setsUrl, itemsUrl, historyUrl } = await import('../dsh-web/umbral.js');
  let up = true, reads = 0;
  const book = { [setsUrl('eu')]: { sets: [{ set: 'A', ruleset: 'pvp', empty: false, houses: { alliance: 110, horde: 113 }, listings: { alliance: 1, horde: 1 } }] },
    [itemsUrl('eu', 'A', 'horde')]: { ts: NOW / 1000 - 600, fields: ['id', 'bkey', 'sold_per_day'], rows: [[allIds[0], '', 100]] }, [historyUrl('eu', 113)]: H };
  const um = makeUmbral(async (url) => { reads++; return up ? Response.json(book[url]) : new Response('', { status: 500 }); }, { waitMs: 1 });
  const first = await indexReply(EU, { umbral: um, now: NOW });
  assert.ok(first.startsWith('I1;') && reads === 3, first);
  up = false;
  assert.equal(await indexReply(EU, { umbral: um, now: NOW + 65 * 60000 }), first, 'an hour later, the site down');
  assert.ok((await indexReply({ ...EU, faction: 'Alliance' }, { umbral: um, now: NOW + 65 * 60000 })).startsWith('E1;'), 'never another house');
  assert.ok((await indexReply(EU, { umbral: um, now: NOW + 25 * 3600000 })).startsWith('E1;'), 'not for ever');
}

// ---- the tool: view = index, and the weekdays in view = times ----
{
  const no = async () => { throw new Error('no request expected'); };
  const flip = (um, api = no, times = null) => tools(no, async () => new Map(), api, times, () => null, um).find((x) => x.name === 'wow_flip_market');
  let t = await flip(umbral).execute({ view: 'index', faction: 'alliance' }, {});
  assert.ok(t.startsWith(`${INDEX_HEAD}`) && t.includes('联盟拍卖行') && t.endsWith(CREDIT), t);
  const gone = { house: async () => { throw new Error('HTTP 500'); } };
  t = await flip({ ...gone, lastIndex: () => I }).execute({ view: 'index' }, {});
  assert.ok(t.startsWith(INDEX_HEAD), 'the last one of the past day');
  await assert.rejects(flip(gone).execute({ view: 'index' }, {}), /每日价格，现在读不到/);
  await assert.rejects(flip(umbral).execute({ view: 'index' }, { signal: AbortSignal.abort(new Error('gone')) }), /gone/);
  const times = { read: () => null, fresh: () => false, refresh: async () => {} };
  t = await flip(umbral, no, times).execute({ view: 'times' }, {});      // Forever AH is down: the weekdays all the same
  assert.ok(t.startsWith('买卖时段统计 · ') && t.includes('先看星期几') && t.includes('- 常用物品：周六最便宜') && t.endsWith(CREDIT), t);
  await assert.rejects(flip(gone, no, times).execute({ view: 'times' }, {}), /no request expected/);
  const fa = async () => ({ houses: [{ house_key: 21, region: 'eu', ruleset: 'pvp', faction: 'horde' }] });
  t = await flip(gone, fa, times).execute({ view: 'times' }, {}).catch((e) => `E ${e.message}`);
  assert.ok(t.startsWith('E ') || t.endsWith('星期几：每日价格（Umbral Market）现在读不到，过几分钟再问。'), t);
}

// ---- the link under an answer ----
assert.equal(withCurve('大盘在低位。\n', [T]), '大盘在低位。\n{{curve:1}}');
assert.equal(withCurve('周六便宜。', ['买卖时段统计\n' + weekLines(I).join('\n')]), '周六便宜。\n{{curve:1}}');
assert.equal(withCurve('a {{curve:1}}', [T]), 'a\n{{curve:1}}', 'never twice');
assert.equal(withCurve('价格 5金。', ['买卖行情 · x']), '价格 5金。');
assert.equal(withCurve('', [T]), '');
console.log('market index: all passed');

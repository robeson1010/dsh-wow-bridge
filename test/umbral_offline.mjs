// Offline test of Umbral Market as a price source (dsh-web/umbral.js) and of the market tools with each source down in
// turn. Run: node test/umbral_offline.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { register } from 'node:module';
process.env.DSHB_DATA_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'dshumb-'));
fs.writeFileSync(path.join(process.env.DSHB_DATA_DIR, 'config.json'), JSON.stringify({ server: 'eu-pvp', faction: 'Horde' }));
register('data:text/javascript,' + encodeURIComponent("export async function resolve(s, c, n) { return s === '@deepseek-ai/dsh-tools' ? { url: 'data:text/javascript,export const defineTool = (t) => t;', shortCircuit: true } : n(s, c); }"));
const {
  CREDIT, dailyStats, digest, houseScale, lineOf, foreverAhLines, flipMarket, itemPageOf, craftPageOf, watchIds, watchText, watchReply,
  makeUmbral, within, setsUrl, itemsUrl, historyUrl, recipesUrl,
} = await import('../dsh-web/umbral.js');
const { housesUrl, watchUrl, auctionsUrl, netOf, ROI_NEAR, flipMarketText, rank } = await import('../dsh-web/foreverah.js');
const { itemMarketText, craftProfitText, shownReagentIds, soldText } = await import('../dsh-web/wowauctions.js');
const { withCredit } = await import('../dsh-web/lib/answer.mjs');
const { WATCH_IDS } = await import('../dsh-web/watchlist.js');
const { CONSUMABLES, CONSUMABLE_IDS, WATCH_SKIP } = await import('../dsh-web/consumables.js');
const { splitText } = await import('../dsh-web/lib/fontmail.mjs');
const { tools } = await import('../dsh-web/wowf-market-tools.js');

const NOW = Date.UTC(2026, 11, 29, 17), DAY = 86400, today = Date.UTC(2026, 11, 29) / 1000;
const N = 40, days = Array.from({ length: N }, (_, i) => today - (N - 1 - i) * DAY);
const hist = (f, q = () => 10) => days.map((d, i) => { const ago = N - 1 - i, v = f(ago); return v ? [1, v, 1, q(ago)] : null; });   // f(days ago)
const F = ['id', 'bkey', 'name', 'minp', 'mkt', 'qty', 'n', 'sold_per_day', 'sale_rate', 'avg_sale'];
const row = (id, name, minp, mkt, sold, bkey = '') => [id, bkey, name, minp, mkt, 50, 5, sold, 0.8, 990];

// ---- one house, boiled down ----
const items = { ts: NOW / 1000 - 1800, fields: F, rows: [
  row(1, 'steady', 900, 1000, 100), row(1, 'steady of the Bear', 5, 6, 100, 'b7'), row(2, 'fell today', 600, 600, 100), row(3, 'spike today', 900, 5000, 100),
  row(4, 'hardly sells', 900, 1000, 5), row(5, 'new', 900, 1000, 100), row(6, 'gaps', 900, 1000, 41), row(7, 'ring of the Owl', 500, 520, 3, 'a'), row(7, 'ring of the Ape', 300, 310, 3, 'b'),
  row(8, 'no sales known', 900, 1000, null)] };
const history = { days, fields: ['minp', 'mkt', 'med', 'qty'], items: {
  1: hist(() => 1000, (n) => (n === 7 ? 20 : 10)), 2: hist((n) => (n === 0 ? 600 : 1000)), 3: hist((n) => (n === 0 ? 5000 : 1000)), 4: hist(() => 1000),
  5: hist((n) => n < 5 && 1000), 6: hist((n) => n % 2 === 1 && 1000), 8: hist(() => 1000) } };
const house = digest(items, history, NOW);
const it = (id) => house.items.get(id);
assert.equal(house.asOf, items.ts);
assert.deepEqual([1, 2, 3, 4, 5, 6, 7, 8, 9].map((id) => (lineOf(it(id)) ? 1 : 0)), [1, 1, 1, 0, 0, 1, 0, 0, 0], 'too few or unknown sales, too short a history, variants only and unknown items have no line');
assert.deepEqual(lineOf(it(1)), { id: 1, ref: 1000, ceiling: Math.floor(netOf(1000) / (1 + ROI_NEAR)), cap: 50 });
assert.equal(it(2).ref, 600, 'a price that fell today counts at once');
assert.equal(it(3).ref, 1000, 'a spike does not raise the line');
assert.deepEqual([it(1).minp, it(1).name], [900, 'steady'], 'a variant row does not replace the plain item');
assert.deepEqual([it(7).minp, it(7).mkt, it(7).variants, it(7).qty, it(7).ref], [300, 310, 2, 100, undefined], 'only variants: the cheapest one, no history');
assert.equal(it(8).sold, undefined);
assert.equal(it(1).qty7, 150, 'what is listed now against that day');
assert.equal(Math.round(it(2).chg1), -40);
assert.equal(lineOf(digest(items, history, NOW, 1.6).items.get(1)).cap, 80, 'a larger house than average takes more');
assert.ok(lineOf(digest(items, history, NOW, 5).items.get(4)), 'the least sales are those of this house');
assert.deepEqual(dailyStats(undefined, days, history.fields, NOW), {});
assert.equal(digest({}, {}, NOW).items.size, 0, 'an empty answer throws nothing');

const sets = { sets: [
  { set: 'A', ruleset: 'pvp', empty: false, houses: { alliance: 110, horde: 113, neutral: 116 }, listings: { alliance: 300, horde: 300, neutral: 9 } },
  { set: 'C', ruleset: null, empty: true, houses: { alliance: 112, horde: 115 }, listings: { alliance: 0, horde: 0 } },
  { set: 'D', ruleset: 'rp', empty: false, houses: { alliance: 119, horde: 120 }, listings: { alliance: 100, horde: 100 } }] };
assert.equal(houseScale(sets, 113), 1.5);
assert.equal(houseScale(sets, 999), 1);

// ---- wow_flip_market's numbers from it ----
const market = flipMarket(house, [1, 2, 3, 4, 5, 6, 7, 8, 9]);
assert.deepEqual(market.rows.map((r) => r.item.item_id), [1, 2, 3, 4, 5, 6, 8]);
const ranked = rank(market);
assert.deepEqual(ranked.judged.map((a) => a.id), [1, 2, 3, 6], 'the same items as the watch');
for (const a of ranked.judged) assert.equal(a.ceiling, lineOf(it(a.id)).ceiling, 'the same most-to-pay as the watch');
assert.equal(ranked.wait.length, 0, 'a falling item needs no rule of its own: its reference fell with it');
const flip = flipMarketText({ market, listed: 9, faction: 'horde', now: NOW });
assert.ok(flip.startsWith('买卖行情 · 欧服 PvP 部落拍卖行（Umbral Market umbralmarket.com/forever，数据来自暴雪 Battle.net API，30 分钟前的快照）'), flip);
assert.ok(flip.includes('近 14 天均价、昨天、今天') && flip.includes('TSM 统计的真实成交') && !flip.includes('撤单') && flip.endsWith(`\n${CREDIT}`), flip);

// ---- item text ----
assert.deepEqual([0, undefined, 0.01, 0.5, 2.94, 271].map(soldText), ['没有成交记录', '没有成交记录', '几乎没有成交', '约 2 天卖 1 个', '每天约 2.9 个', '每天约 271 个']);
const item1 = itemMarketText(itemPageOf(house, 1), { faction: 'horde', url: 'U', now: NOW, real: it(1), line: lineOf(it(1)), credit: CREDIT });
assert.ok(item1.startsWith('steady（item:1） · 欧服 PvP 部落拍卖行（Umbral Market），30 分钟前扫描') && item1.includes('最低一口价 9银；市场价 10银；在售 50 个（5 条挂单）'), item1);
assert.ok(item1.includes('真实成交（TSM 统计，Umbral Market）：每天约 100 个（按这个拍卖行的规模估算）；全区各拍卖行平均：挂出去约 80% 能卖掉，成交价 9银90铜（不是这个拍卖行的价）') && item1.includes('想倒卖的话最高收价 6银93铜') && item1.includes('现在还高 30%') && item1.endsWith(`U\n${CREDIT}`), item1);
const cheap = itemMarketText({ ...itemPageOf(house, 1), v2: { row: { ...itemPageOf(house, 1).v2.row, min_buyout: 600 } } }, { faction: 'horde', url: 'U', now: NOW, line: lineOf(it(1)) });
assert.ok(cheap.includes('可以考虑低吸') && cheap.includes('到收价了：最高收价 6银93铜') && cheap.includes('一次最多收 50 个'), cheap);
const low = itemMarketText({ ...itemPageOf(house, 1), v2: { row: { ...itemPageOf(house, 1).v2.row, min_buyout: 750 } } }, { faction: 'horde', url: 'U', now: NOW, line: lineOf(it(1)) });
assert.ok(low.includes('比 30 天中位数低 25%') && low.includes('别当成捡漏') && !low.includes('低吸') && !low.includes('就在这一带'), low);
{ // too few sales for a line: cheap against its median is still no bargain; without Umbral's numbers the old words stay
  const p = itemPageOf(house, 1), cheap = { ...p, v2: { row: { ...p.v2.row, min_buyout: 750 } } };
  const slow = itemMarketText(cheap, { faction: 'horde', url: 'U', now: NOW, real: { sold: 2, rate: 0.2 } });
  assert.ok(slow.includes('它卖得慢或价格记录太短，算不出收价，别当成捡漏') && !slow.includes('低吸'), slow);
  assert.ok(itemMarketText(cheap, { faction: 'horde', url: 'U', now: NOW }).includes('可以考虑低吸'));
}
{ // wowauctions' cost counts some reagents at the vendor's price or at what crafting them costs: said so
  const pp = { professionName: '裁缝', initial: { recipes: [{ spell_id: 1, name: 'X', profit: 100, cost: 900, value: 1000, output: { item_id: 9, name: 'X' },
    reagents: [{ item_id: 2604, name: 'Dye', count: 1, unit_price: 50, price_source: 'vendor' }, { item_id: 7, name: 'Bolt', count: 1, unit_price: 600, price_source: 'craft', craft: { buy_price: 700 } }, { item_id: 8, name: 'Cloth', count: 1, unit_price: 250, price_source: 'ah' }] }] } };
  const t = craftProfitText(pp, { faction: 'horde', vendors: new Map([[2604, { sold: true, common: true, unit: 50 }]]) });
  assert.ok(t.includes('Dye（item:2604）×1（按商人价 50铜 算') && t.includes('（自己做约 6银，拍卖 7银）') && t.includes('（拍卖 2银50铜）') && t.includes('全在拍卖行买会贵一些'), t);
}
{ // a sure vendor profit is not called no bargain in the same breath
  const p = itemPageOf(house, 1);
  const t = itemMarketText({ ...p, item: { item_info: { ...p.item.item_info, SellPrice: 760 } }, v2: { row: { ...p.v2.row, min_buyout: 750 } } }, { faction: 'horde', url: 'U', now: NOW, line: lineOf(it(1)) });
  assert.ok(t.includes('捡漏·卖店') && !t.includes('别当成捡漏') && !t.includes('低吸') && t.includes('现在还高'), t);
}
assert.ok(itemMarketText(itemPageOf(house, 7), { faction: 'horde', url: 'U', now: NOW, real: it(7) }).includes('它带随机词缀，在售的有 2 种'));

// ---- crafting ----
// 30 = 2 × 31 + 32; 31 would be cheaper to craft (from 3 × 33) than to buy; 34 needs 35, which nobody sells; 36 has a cooldown
const craftItems = { ts: items.ts, fields: F, rows: [row(30, 'Robe', 2000, 2000, 4), row(31, 'Bolt', 400, 400, 50), row(32, 'Thread', 100, 100, 50), row(33, 'Cloth', 100, 100, 900), row(34, 'Hat', 9000, 9000, 9),
  row(36, 'Mooncloth', 90000, 90000, 9), row(37, 'Gloves', 90000, 90000, 0), row(38, 'Sash', 9900, 9900, 9)] };
const craftHistory = { ...history, items: { 30: hist((n) => (n > 0 && n <= 10 ? 2000 : n === 0 ? 2000 : 500)), 31: hist(() => 400), 32: hist(() => 100), 33: hist(() => 100), 36: hist(() => 90000), 37: hist(() => 90000), 38: hist((n) => (n ? 400 : 9900)) } };
const R = (product, reagents, spell, qty = 1, profession = 'tailoring') => ({ product, reagents, spell, qty, profession, name: `r${product}` });
const recipes = { professions: { tailoring: 'Tailoring' }, recipes: [R(30, [[31, 2], [32, 1]], 100), R(31, [[33, 3]], 101), R(34, [[35, 1]], 102), R(36, [[33, 2]], 18560), R(37, [[33, 1]], 103), R(38, [[33, 2]], 105),
  R(null, [[33, 1]], 104), R(30, [[33, 1]], 200, 1, 'alchemy')] };
const cHouse = digest(craftItems, craftHistory, NOW);
const cPage = craftPageOf(cHouse, recipes, 'tailoring');
const robe = cPage.initial.recipes.find((r) => r.output.item_id === 30);
assert.deepEqual([robe.cost, robe.reagents[0].unit_price], [900, 400], 'the bolt at its auction price: the text and the shopping list say so');
assert.equal(robe.value, Math.min(2000, cHouse.items.get(30).avg14), 'now or the 14-day average, the lower one');
assert.deepEqual([robe.trend.profitable_days, robe.trend.days_with_data, robe.trend.label], [10, 14, 'volatile']);
assert.ok(!cPage.initial.recipes.some((r) => r.output.item_id === 34), 'a reagent nobody sells: no cost, not listed');
assert.equal(cPage.initial.recipes.find((r) => r.output.item_id === 38).profit < 0, false);
assert.ok(cPage.initial.recipes.find((r) => r.output.item_id === 38).value < 900, 'one dear auction today is not the price');
const sold = (id) => cHouse.items.get(id)?.sold;
const cText = craftProfitText(cPage, { faction: 'horde', url: '', sold, credit: CREDIT });
const listed = [...cText.matchAll(/^- .+?（item:(\d+)）/gm)].map((m) => +m[1]);
assert.deepEqual(listed, [30, 38, 31, 37], `by profit and real sales, unsold last, no cooldown recipe: ${cText}`);
assert.ok(cText.includes('销量：没有成交记录') && cText.includes('趋势：波动大，10/14 天赚钱') && cText.endsWith(`\n${CREDIT}`) && !cText.includes('undefined') && !cText.includes('\n\n'), cText);
assert.deepEqual(shownReagentIds(cPage, sold), [31, 32, 33]);
assert.throws(() => craftPageOf(cHouse, recipes, 'cooking'), /没有这个专业的配方/);

// ---- the watch ----
const ALL = [...new Set([...WATCH_IDS.filter((id) => id !== 14047), ...CONSUMABLE_IDS])];
assert.deepEqual(WATCH_SKIP, [14047], 'Runecloth costs less than 10 silver');
assert.ok(watchIds([14047]).includes(14047) && ![3464, 18042, 6450].some((id) => ALL.includes(id)), 'unless the player asks for it; no arrows, no cheap bandages');
assert.ok(CONSUMABLE_IDS.length >= 100 && new Set(CONSUMABLE_IDS).size === CONSUMABLE_IDS.length && CONSUMABLES.every(([id, n]) => Number.isInteger(id) && id > 0 && typeof n === 'string' && n));
assert.ok([13512, 13511, 13510, 20750, 20747, 13452].every((id) => CONSUMABLE_IDS.includes(id)), 'flasks, oils, stones, elixirs are on it');
assert.deepEqual(watchIds(['x', -1, 2.5, WATCH_IDS[0], 999999]), [...ALL, 999999], 'only item ids, no doubles');
assert.equal(watchIds(Array.from({ length: 500 }, (_, i) => 500000 + i)).length, ALL.length + 20);
assert.equal(watchIds('nonsense').length, ALL.length);
const faRow = (id, over = {}) => ({ item: { item_id: id, name: `i${id}` }, current: { min_unit: 900, quantity: 5 }, stats: { market_value: 1000, historical_value: 1200, sold_per_day: 400, days_seen: 20, trend_pct: 0, ...over } });
assert.deepEqual(foreverAhLines({ rows: [faRow(1), faRow(2, { trend_pct: -20 }), faRow(3, { sold_per_day: 3 })] }), [{ id: 1, ref: 1000, ceiling: Math.floor(netOf(1000) / 1.3), cap: 40, more: [undefined, 1000, 1200] }], 'the fallback leaves falling items out, and its sales');
{ // however many of the longest lines: three mailbox slots, the last ones go without the panel's extra numbers
  const long = { id: 274030, ref: 7598540, ceiling: 5275000, cap: 10000, more: [24076.4, 7598540.2, 7598540, -11.25, 88.4, 7598540, 17598540] };
  const text = watchText('U', 1798563600, Array.from({ length: 220 }, () => long)), rows = text.split('\n');
  assert.ok(Buffer.byteLength(text) <= 12000 && rows.length === 221 && splitText('0123456789abcdef', text).length <= 3, `${text.length}`);
  assert.equal(rows[1], '274030,7598540,5275000,10000,24076,7598540,7598540,-11,88,7598540,17598540');
  assert.equal(rows[220], '274030,7598540,5275000,10000');
  assert.equal(watchText('F', 5.5, [{ id: 1, ref: 2, ceiling: 1, cap: 3, more: [undefined, 7, 8] }]), 'W1;F;5;\n1,2,1,3,,7,8');
}

const server = { region: 'eu', ruleset: 'pvp', faction: 'Horde', label: '欧服 PvP' }, id0 = WATCH_IDS[0];
const itemsOf = (ts) => ({ ...items, ts, rows: [row(id0, 'x', 900, 1000, 100), row(1, 'steady', 900, 1000, 100)] });
const book = (ts = items.ts) => ({ [setsUrl('eu')]: sets, [itemsUrl('eu', 'A', 'horde')]: itemsOf(ts), [historyUrl('eu', 113)]: { ...history, items: { [id0]: hist(() => 1000), 1: hist(() => 1000) } }, [recipesUrl()]: recipes });
const umbralOf = (b, calls = []) => makeUmbral(async (url) => { calls.push(url); return url in b ? Response.json(b[url]) : new Response('', { status: 500 }); }, { waitMs: 1 });
const faBook = { [housesUrl()]: [{ region: 'eu', house_id: 113, house_type: 'real', house_key: 21 }], [watchUrl(21, WATCH_IDS)]: { as_of: '2026-12-29T16:00:00Z', rows: [faRow(id0)] }, [watchUrl(21, ALL.slice(0, 100))]: { as_of: '2026-12-29T16:00:00Z', rows: [faRow(id0)] }, [watchUrl(21, ALL.slice(100, 200))]: { as_of: '2026-12-29T16:00:00Z', rows: [faRow(ALL[150])] } };
assert.ok(ALL.length > 100 && ALL.length <= 200, 'two requests to Forever AH');
const faOf = (b, calls = []) => async (url) => { calls.push(url); if (!(url in b)) throw new Error(`no ${url}`); return b[url]; };
const logs = [], faCalls = [], log = (l) => logs.push(l);
assert.equal(await watchReply(server, [], { umbral: umbralOf(book()), foreverAh: faOf({}, faCalls), log, now: NOW }), `W1;U;${items.ts};欧服 PvP 部落\n${id0},1000,693,75,150,1000,1000,0,80,1000,1000`);
assert.equal(faCalls.length, 0);
assert.equal(await watchReply(server, [], { umbral: umbralOf({}), foreverAh: faOf(faBook), log, now: NOW }), `W1;F;${Date.UTC(2026, 11, 29, 16) / 1000};欧服 PvP 部落\n${id0},1000,693,40,,1000,1200\n${ALL[150]},1000,693,40,,1000,1200`, 'a hundred items a request');
assert.ok(logs[0].includes('改用 Forever AH'));
assert.ok((await watchReply(server, [], { umbral: umbralOf(book(NOW / 1000 - 9 * 3600)), foreverAh: faOf(faBook), now: NOW })).startsWith('W1;F;'), 'an old snapshot is no reference');
assert.match(await watchReply(server, [], { umbral: umbralOf({}), foreverAh: faOf({}), now: NOW }), /^E1;两个参考价来源现在都读不到/);
assert.match(await watchReply({ region: 'cn', ruleset: 'pvp', faction: 'Horde' }, [], { umbral: umbralOf(book()), foreverAh: faOf(faBook), now: NOW }), /^E2;盯盘只支持欧服和美服/);
assert.match(await watchReply({ region: 'cn', ruleset: 'pvp', faction: 'Horde' }, [], { umbral: umbralOf(book()), foreverAh: faOf(faBook), now: NOW, lang: 'en' }), /^E2;The watch works for EU and US servers only/);
assert.match(await watchReply(server, [], { umbral: umbralOf({}), foreverAh: faOf({}), now: NOW, lang: 'en' }), /^E1;Neither source of reference prices can be read now, try again in a few minutes\.[\x20-\x7e]*$/);
{ // a site that hangs holds the player's next question up for twelve seconds, not for its own time-outs
  const real = globalThis.setTimeout, asked = [];
  globalThis.setTimeout = (f, ms, ...a) => { asked.push(ms); return real(f, Math.min(ms, 20), ...a); };
  try {
    const hangs = { house: () => new Promise(() => {}) };
    assert.ok((await watchReply(server, [], { umbral: hangs, foreverAh: faOf(faBook), now: NOW })).startsWith('W1;F;') && asked.includes(12000), String(asked));
  } finally { globalThis.setTimeout = real; }
  let limit;
  await watchReply(server, [], { umbral: umbralOf({}), foreverAh: async (url, signal) => { limit = signal; throw new Error('x'); }, now: NOW });
  assert.ok(limit instanceof AbortSignal, 'Forever AH gets a limit too');
}

// ---- reading: one read of a house an hour however many ask, one retry, a failure is remembered for two minutes ----
const H = { region: 'eu', ruleset: 'pvp', faction: 'horde' };
let calls = [];
let um = umbralOf(book(), calls);
await Promise.all([um.house(H, NOW), um.house(H, NOW), um.house(H, NOW)]);
await um.house(H, NOW + 40 * 60000);
assert.equal(calls.length, 3, `houses, items, history once: ${calls}`);
await um.house(H, NOW + 59 * 60000);
assert.equal(calls.length, 3);
await um.house(H, NOW + 61 * 60000);
assert.equal(calls.length, 5, 'the list of houses is kept longer');
calls = []; um = umbralOf({}, calls);
await assert.rejects(um.house(H, NOW), /HTTP 500/);
assert.equal(calls.length, 2, 'one retry');
await assert.rejects(um.house(H, NOW + 60000), /HTTP 500/);
assert.equal(calls.length, 2, 'fails at once for two minutes');
await assert.rejects(um.house(H, NOW + 121000), /HTTP 500/);
assert.equal(calls.length, 4);
{ // told to slow down: no second try, quiet for as long as it says (ten minutes to an hour)
  let n = 0;
  const busy = makeUmbral(async () => { n++; return new Response('', { status: 429, headers: { 'retry-after': '1800' } }); }, { waitMs: 1 });
  await assert.rejects(busy.house(H, NOW), /HTTP 429/);
  await assert.rejects(busy.house(H, NOW + 29 * 60000), /HTTP 429/);
  assert.equal(n, 1);
  await assert.rejects(busy.house(H, NOW + 31 * 60000), /HTTP 429/);
  assert.equal(n, 2);
}
await assert.rejects(umbralOf(book()).house({ ...H, ruleset: 'pve' }, NOW), /找不到/);
let agent;
await makeUmbral(async (u, o) => { agent = o.headers['user-agent']; return Response.json({}); }).recipes();
assert.ok(agent.includes('dsh-wow-bridge'));
await assert.rejects(within(new Promise(() => {}), 5), /没回/);
const ac = new AbortController();
const waiting = within(new Promise(() => {}), 5000, ac.signal);
ac.abort(new Error('question gone'));
await assert.rejects(waiting, /question gone/);
await assert.rejects(within(Promise.resolve(1), 50, ac.signal), /question gone/);
assert.equal(await within(Promise.resolve(7), 50), 7);

// ---- the three tools, each source down in turn ----
const nowBook = () => {      // the tools use the real clock
  const t = Date.now(), d0 = Math.floor(t / 86400000) * DAY, shift = (h) => ({ ...h, days: days.map((d) => d - today + d0) });
  const b = book(t / 1000 - 600);
  b[itemsUrl('eu', 'A', 'horde')] = { ...craftItems, ts: t / 1000 - 600, rows: [...craftItems.rows, row(id0, 'Arcanite Bar', 500, 1000, 100)] };
  b[historyUrl('eu', 113)] = shift({ ...craftHistory, items: { ...craftHistory.items, [id0]: hist(() => 1000) } });
  return b;
};
const down = async () => { throw new Error('wowauctions down'); };
const waPage = { item: { item_info: { entry: id0, name: 'Arcanite Bar', SellPrice: 5000 } }, v2: { row: { min_buyout: 777, market_value: 1000, quantity: 5, auctions: 2, stats: {}, sales_7d: { sold_per_day: 1918 } } } };
const waCraft = { professionName: 'Tailoring', initial: { recipes: [{ spell_id: 1, name: 'x', profit: 5, cost: 1, value: 6, output: { item_id: 30, name: 'WA Robe', sales: { sold_per_day: 9, label: 'low' } }, reagents: [] }] } };
const set = (load, umbral, api = faOf({}), live = () => null) => Object.fromEntries(tools(load, async () => new Map(), api, null, live, umbral).map((t) => [t.name, t]));
const all = set(async (u) => (u.includes('/professions/') ? waCraft : waPage), umbralOf(nowBook()));
let t = await all.wow_item_market.execute({ itemId: id0 }, {});
assert.ok(t.includes('（wowauctions.net）') && t.includes('最低一口价 7银77铜') && t.includes('每天约 150 个') && !t.includes('1918') && t.endsWith(CREDIT), t);
t = await set(down, umbralOf(nowBook())).wow_item_market.execute({ itemId: id0 }, {});
assert.ok(t.includes('（Umbral Market）') && t.includes('最低一口价 5银') && t.includes(`https://umbralmarket.com/forever/item/${id0}\n${CREDIT}`), t);
t = await set(async () => ({ item: waPage.item, v2: {} }), umbralOf(nowBook())).wow_item_market.execute({ itemId: id0 }, {});
assert.ok(t.includes('（Umbral Market）') && t.includes('卖店价 50银'), `not in wowauctions' last scan, but listed: ${t}`);
t = await set(async () => waPage, umbralOf({})).wow_item_market.execute({ itemId: id0 }, {});
assert.ok(t.includes('1918') && !t.includes('Umbral'), t);
await assert.rejects(set(down, umbralOf({})).wow_item_market.execute({ itemId: id0 }, {}), /wowauctions down/);
await assert.rejects(set(down, umbralOf(nowBook())).wow_item_market.execute({ itemId: 424242 }, {}), /wowauctions down/);
await assert.rejects(all.wow_item_market.execute({ itemId: id0 }, { signal: AbortSignal.abort(new Error('gone')) }), /gone/);

t = await all.wow_craft_profit.execute({ profession: '裁缝' }, {});
assert.ok(t.includes('（Umbral Market') && t.includes('Robe（item:30）') && !t.includes('WA Robe') && t.endsWith(CREDIT), t);
t = await set(async () => waCraft, umbralOf({})).wow_craft_profit.execute({ profession: '裁缝' }, {});
assert.ok(t.includes('wowauctions.net') && t.includes('WA Robe') && t.includes('日销约 9') && !t.includes('Umbral'), t);
const noRecipes = nowBook(); delete noRecipes[recipesUrl()];
t = await set(async () => waCraft, umbralOf(noRecipes)).wow_craft_profit.execute({ profession: '裁缝' }, {});
assert.ok(t.includes('WA Robe') && t.includes('真实成交') && t.endsWith(CREDIT), `prices but no recipes: wowauctions with the real sales: ${t}`);
await assert.rejects(set(down, umbralOf({})).wow_craft_profit.execute({ profession: '裁缝' }, {}), /wowauctions down/);

const apiCalls = [], ladder = { rows: [{ unit_buyout: 500, quantity: 5, count: 1 }, { unit_buyout: 990, quantity: 9, count: 1 }] };
t = await set(down, umbralOf(nowBook()), faOf({ ...faBook, [auctionsUrl(21, id0)]: ladder }, apiCalls)).wow_flip_market.execute({}, {});
assert.ok(t.includes('Umbral Market') && t.includes('一口价 5银/个 的共 5 个') && t.includes('挂单明细：Forever AH'), t);
assert.deepEqual(apiCalls, [housesUrl(), auctionsUrl(21, id0)], 'the prices are not read twice');
t = await set(down, umbralOf(nowBook()), faOf({})).wow_flip_market.execute({}, {});
assert.ok(t.includes('Umbral Market') && t.includes('没读到挂单明细') && !t.includes('挂单明细：Forever AH'), `Forever AH down: ${t}`);
t = await set(down, umbralOf({}), faOf(faBook)).wow_flip_market.execute({}, {});
assert.ok(t.includes('Forever AH forever-ah.com') && !t.includes('Umbral'), t);
await assert.rejects(set(down, umbralOf({}), faOf({})).wow_flip_market.execute({}, {}), /no https/);
apiCalls.length = 0;
t = await set(down, umbralOf(nowBook()), faOf({}, apiCalls), () => ({ at: Date.now(), items: [[id0, 480, 7]] })).wow_flip_market.execute({}, {});
assert.ok(t.includes('游戏现价 4银80铜') && t.includes('参考价（市场价、历史价、日销量）：Umbral Market') && apiCalls.length === 0, `the game's prices need nothing from Forever AH: ${t}`);

// ---- the credit survives the model ----
assert.equal(withCredit('价格 5金。', ['x\n' + CREDIT]), `价格 5金。\n${CREDIT}`);
assert.equal(withCredit(`价格\n${CREDIT}`, [CREDIT]), `价格\n${CREDIT}`);
assert.equal(withCredit('（来源：Umbral Market）https://umbralmarket.com/forever/item/1', [CREDIT]), `（来源：Umbral Market）https://umbralmarket.com/forever/item/1\n${CREDIT}`, 'the words themselves');
assert.equal(withCredit('价格 5金。', ['https://forever-ah.com/']), '价格 5金。');
assert.equal(withCredit('', [CREDIT]), '');
const LOTS = '挂单明细：Forever AH https://forever-ah.com/';
assert.equal(withCredit(`价格\n${CREDIT}`, [`${CREDIT}\n${LOTS}`]), `价格\n${CREDIT}\n${LOTS}`, 'both sources');
assert.equal(withCredit('价格（来源：Forever AH）', [`${CREDIT}\n${LOTS}`]), `价格（来源：Forever AH）\n${CREDIT}`);

const { sharedApi } = await import('../dsh-web/foreverah.js');
assert.equal(sharedApi(), sharedApi(), 'one queue to Forever AH');
for (const f of ['index.js', 'wowf-market-tools.js']) assert.ok(!/\bmakeApi\b/.test(fs.readFileSync(new URL(`../dsh-web/${f}`, import.meta.url), 'utf8')), f);

const pkg = JSON.parse(fs.readFileSync(new URL('../dsh-web/package.json', import.meta.url), 'utf8'));
assert.ok(pkg.files.includes('umbral.js'), 'umbral.js is packed');
console.log('OK  umbral.js: one house boiled down, lines, flips, crafts, reading; the three tools with each source down');

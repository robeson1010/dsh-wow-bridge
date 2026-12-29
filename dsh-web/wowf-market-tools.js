// Market tools for agent preset "wowf" (child row of preset-wowf, so the tools live in the preset scope: only wowf
// agents see them). Online prices only (EU / US Forever; realm and default faction from the settings page,
// lib/settings.mjs): wowauctions.net (./wowauctions.js) and Umbral Market (./umbral.js: the whole house once an hour,
// TSM's real sales, every recipe). Each tool still answers when one of them is down. On a China server the tools refuse: prices come from
// 无限图鉴's auction_house there (wowf-tool-policy.js hides these tools then).
//   wow_item_market(itemId, faction?)        one item: price, 30-day median/range, change, sales, verdicts
//   wow_craft_profit(profession, faction?)   up to 10 profitable recipes without crafting cooldowns
//   wow_flip_market(faction?)                the best buys and the best sells right now among the fixed list of common
//                                            items (./watchlist.js; Umbral Market, else Forever AH, see ./foreverah.js): the player
//                                            checks the prices in game and buys or sells. view=times: the hours of
//                                            the day (and weekdays) when the list is cheapest and dearest
//                                            (./markettimes.js; stored in <dataDir>/market-times.json); view=index: the
//                                            market index and its weekdays (./marketindex.js). After either of the two
//                                            index.js adds the link that opens the curve in the game
// Whether a vendor sells an item (or a shown reagent) is looked up in 无限图鉴's vendor lists (./vendors.js): the
// wowauctions pages cannot tell. A failed lookup never fails the tool; the text then says it is unknown.
// execute() errors are caught by the tool registry and returned to the model as isError.
import { defineTool } from '@deepseek-ai/dsh-tools';
import { professionSlug, itemUrl, professionUrl, itemMarketText, craftProfitText, shownReagentIds, makeFetcher } from './wowauctions.js';
import { CREDIT, itemPage, lineOf, flipMarket, itemPageOf, craftPageOf, sharedUmbral, within } from './umbral.js';
import { makeVendorLookup } from './vendors.js';
import { sharedApi, houseKey, housesUrl, watchUrl, auctionsUrl, ladderIds, flipMarketText } from './foreverah.js';
import { WATCH_IDS, WATCHLIST_DATE } from './watchlist.js';
import { makeTimes, timesText } from './markettimes.js';
import { indexText, weekLines } from './marketindex.js';
import { marketTarget as target, defaultDataDir, readSettings } from './lib/settings.mjs';
import { readLive } from './lib/liveprices.mjs';

export const name = 'wowf-market-tools';
export const inject = ['tools'];

const LADDERS_MS = 25000;

// load: wowauctions pages; vendorsOf: 无限图鉴 vendor lists; api: Forever AH JSON (./foreverah.js);
// times: the stored buy/sell-hours statistics and their background runs (./markettimes.js makeTimes);
// liveOf(faction): the game's AH prices the player just read with the addon's "DSH 买卖" button, or null;
// umbral: Umbral Market (./umbral.js makeUmbral), or null
export function tools(load, vendorsOf = async () => new Map(), api = async () => { throw new Error('Forever AH 没有接上。'); }, times = null, liveOf = () => null, umbral = null) {
  // the player's house from Umbral Market, waited for at most `ms`; null when it cannot be read (never throws)
  const houseOf = async ({ region, ruleset, faction }, ms, signal) => {
    if (!umbral) return null;
    try { return await within(umbral.house({ region, ruleset, faction }), ms, signal); } catch { return null; }
  };
  // its market index; when the house cannot be read now, the last one of the past day
  const indexOf = async (where, ms, signal) => (await houseOf(where, ms, signal))?.index ?? umbral?.lastIndex?.(where) ?? null;
  const page = (url, signal) => load(url, signal).then((pp) => ({ pp }), (error) => ({ error }));
  const text = { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: String(value) }] };
  return [
    defineTool({
      name: 'wow_item_market',
      description: '查一件物品在玩家拍卖行（欧服或美服，按设置里的规则集和阵营）的在线行情：最低一口价、市场价、在售数量、30 天中位数和区间、1/7 天涨跌、日销量、卖店价（卖给商人得到的钱），'
        + '商人卖不卖（无限图鉴的商人货单），'
        + '并判断是否低于商店价（捡漏）、偏低（低吸）、偏高（高抛）、有人压价或扫货，倒卖最高多少钱收。价格来自 wowauctions.net，真实成交来自 Umbral Market，大约每小时更新一次。物品 ID 先从玩家链接或 mcp__wuxianwow__search 拿。',
      parameters: {
        itemId: { type: 'number', required: true, description: '物品 ID（数字）' },
        faction: { type: 'string', description: '阵营：horde（部落）或 alliance（联盟）；不传按设置' },
      },
      output: text,
      async execute(args, exec) {
        const id = Math.trunc(Number(args.itemId));
        if (!(id > 0 && id < 10_000_000)) throw new Error('itemId 必须是正整数物品 ID。');
        const where = target(args.faction), { realm, server, faction } = where, signal = exec?.signal;
        const url = itemUrl(id, faction, realm);
        const [wa, vendors, house] = await Promise.all([page(url, signal), vendorsOf([id], signal), houseOf(where, 8000, signal)]);
        signal?.throwIfAborted();
        const real = house?.items.get(id);
        const opts = { faction, server, vendor: vendors.has(id) ? vendors.get(id) : null, real, line: lineOf(real), credit: real ? CREDIT : undefined };
        if (real?.minp && (wa.error || typeof wa.pp?.v2?.row?.min_buyout !== 'number')) {
          const own = itemPageOf(house, id);
          own.item.item_info = { ...own.item.item_info, ...(wa.pp?.item?.item_info ?? {}) };   // the vendor price, when that much was read
          return itemMarketText(own, { ...opts, url: itemPage(id) });
        }
        if (wa.error) throw wa.error;
        return itemMarketText(wa.pp, { ...opts, url });
      },
    }),
    defineTool({
      name: 'wow_craft_profit',
      description: '查一个专业在玩家拍卖行（欧服或美服，按设置里的规则集和阵营）现在哪些配方做了卖赚钱：排除有制作冷却的配方，按利润和真实成交排名，返回前 10，少于 10 个就全部返回。附成本、卖价、利润、真实成交量、利润趋势和材料（标了“商人有卖”的材料可向商人买）。'
        + '列出每项产物时用 {{item:物品ID|工具里的英文原名}} 输出可点击物品链接。'
        + '专业：炼金、锻造、烹饪、附魔、工程、急救、制皮、采矿（熔炼）、裁缝（中英文都行）。数据来自 Umbral Market，读不到时用 wowauctions.net。',
      parameters: {
        profession: { type: 'string', required: true, description: '专业名，例如 裁缝 / tailoring' },
        faction: { type: 'string', description: '阵营：horde（部落）或 alliance（联盟）；不传按设置' },
      },
      output: text,
      async execute(args, exec) {
        const slug = professionSlug(args.profession);
        if (!slug) throw new Error(`不认识的专业「${args.profession}」，可用：炼金、锻造、烹饪、附魔、工程、急救、制皮、采矿、裁缝。`);
        const where = target(args.faction), { realm, server, faction } = where, signal = exec?.signal;
        const house = await houseOf(where, 10000, signal);
        let pp, url = '';
        if (house) {
          try { pp = craftPageOf(house, await within(umbral.recipes(), 10000, signal), slug); } catch { /* wowauctions below */ }
        }
        signal?.throwIfAborted();
        if (!pp) {
          url = professionUrl(slug, faction, realm);
          pp = await load(url, signal);
        }
        const sold = house ? (id) => house.items.get(id)?.sold : undefined;
        const vendors = await vendorsOf(shownReagentIds(pp, sold), signal);
        return craftProfitText(pp, { faction, url, server, vendors, sold, credit: house ? CREDIT : undefined });
      },
    }),
    defineTool({
      name: 'wow_flip_market',
      description: '买卖行情：玩家只说“行情”，或者问现在最值得买什么、卖什么、买什么转手能赚、低买高卖、买卖利益，而没有指定物品或专业时用。'
        + '在固定的大交易量常见物品清单（布、皮、矿、锭、草药、附魔材料、药水、包等）里，按玩家拍卖行（欧服或美服，按设置里的规则集和阵营）现在的价格，'
        + '列出最值得买的（一口价、数量、入手上限、预期卖价、预计净利）和最值得卖的（比市场价高多少、挂多少）。'
        + '玩家在拍卖行点了“DSH 买卖”按钮时，插件已经把游戏里刚读到的现价交给这个工具，它会自动拿现价对比，不用传价格。'
        + '玩家问什么时候（几点、星期几）买卖最划算时 view 传 times：一周里哪天便宜、哪天贵，一天里几点有没有差别，以及时段差最明显的物品。'
        + '玩家问大盘、行情曲线、整体涨了还是跌了、现在是高点还是低点时 view 传 index：常用物品、消耗品、药剂和药水、合剂的指数，星期规律和建议。'
        + '数据来自 Umbral Market 和 Forever AH（暴雪 Battle.net API，约每小时一份快照）。',
      parameters: {
        faction: { type: 'string', description: '阵营：horde（部落）或 alliance（联盟）；不传按设置' },
        view: { type: 'string', description: 'now（默认）：现在最值得买和卖的；times：什么时候买卖最划算；index：大盘指数和星期规律' },
      },
      output: text,
      async execute(args, exec) {
        const where = target(args.faction), { server, faction, region, ruleset } = where;
        const signal = exec?.signal;
        const keyOf = async (o) => houseKey(await api(housesUrl(), signal, Date.now(), o), region, ruleset, faction);
        const view = String(args.view ?? '').trim().toLowerCase();
        if (view === 'index') {
          const index = await indexOf(where, 12000, signal);
          signal?.throwIfAborted();
          if (!index) throw new Error('大盘指数要用 Umbral Market 的每日价格，现在读不到，过几分钟再问。');
          return indexText({ index, faction, server, credit: CREDIT });
        }
        if (view === 'times') {
          if (!times) throw new Error('时段统计没有接上。');
          const index = await indexOf(where, 8000, signal);
          signal?.throwIfAborted();
          const week = index ? [...weekLines(index), CREDIT] : undefined;
          let key;
          try { key = await keyOf(); } catch (e) {          // Forever AH is down: the weekdays need only Umbral Market
            signal?.throwIfAborted();
            if (!week) throw e;
            return ['买卖时段统计 · 一天里几点的统计要用 Forever AH，现在读不到，先看星期几。', ...week].join('\n');
          }
          const stats = times.read(key);
          if (times.fresh(stats)) return timesText({ stats, faction, server, week });
          times.refresh(key).catch(() => {});   // one run at a time, in the background: a question never waits for it
          if (stats) return timesText({ stats, faction, server, week, note: '这份统计有点旧了，正在后台重新算（约两分钟），过一会儿再问就是新的。' });
          return ['买卖时段统计 · 一天里几点的统计还没有算过：已经开始在后台读这份清单近 30 天的逐小时价格（Forever AH，每秒一个请求，约两分钟）。请玩家两分钟后再问一次几点；现在想知道该买卖什么，可以先问“行情”。', ...(week ?? ['星期几：每日价格（Umbral Market）现在读不到，过几分钟再问。'])].join('\n');
        }
        // the prices from Umbral Market (well under a second), else from Forever AH
        const house = await houseOf(where, 12000, signal);
        signal?.throwIfAborted();
        let market = house && flipMarket(house, WATCH_IDS), key;
        if (!market?.rows.length) {
          key = await keyOf();
          market = await api(watchUrl(key, WATCH_IDS), signal);
        }
        let live = null;
        try { live = liveOf(faction); } catch { live = null; }
        // the cheap end of the best buys, to count the units (only Forever AH has the single auctions); a failed read is
        // told apart from "not read" (null). Optional detail: one quick retry each and LADDERS_MS for all of them, the
        // answer must not wait on it. Not with the game's prices: the snapshot's auctions are older than them.
        const ladders = new Map(), end = Date.now() + LADDERS_MS;
        for (const id of live ? [] : ladderIds(market)) {
          ladders.set(id, null);
          const quick = { tries: 2, budgetMs: Math.min(15000, end - Date.now()) };
          if (quick.budgetMs < 2000) continue;
          try {
            key ??= await keyOf(quick);
            ladders.set(id, await api(auctionsUrl(key, id), signal, Date.now(), { tries: 2, budgetMs: Math.max(2000, Math.min(15000, end - Date.now())) }));
          } catch { signal?.throwIfAborted(); }
        }
        return flipMarketText({ market, ladders, listed: WATCH_IDS.length, listDate: WATCHLIST_DATE, faction, server, live });
      },
    }),
  ];
}

export function apply(ctx) {
  const load = makeFetcher();
  const lookup = makeVendorLookup();
  const vendorsOf = async (ids, signal) => { try { return await lookup(ids, signal); } catch { return new Map(); } };
  // background runs of the hours statistics stop with this plugin row
  const life = new AbortController();
  try { ctx.effect(() => () => { try { life.abort(); } catch { /* ignore */ } }, 'wowf-market-tools: stop background runs'); } catch { /* no effect support: runs end on their own */ }
  const api = sharedApi();
  const times = makeTimes(api, { dataDir: defaultDataDir, ids: WATCH_IDS, signal: life.signal, log: (m) => { try { console.log(`[wow-dsh-bridge] ${m}`); } catch { /* ignore */ } } });
  const liveOf = (faction) => readLive(defaultDataDir(), { server: readSettings().server, faction });
  for (const t of tools(load, vendorsOf, api, times, liveOf, sharedUmbral())) {
    try { ctx.tools.register(t); } catch (e) { console.error(`[wow-dsh-bridge] register ${t?.name}: ${e?.message}`); }
  }
}

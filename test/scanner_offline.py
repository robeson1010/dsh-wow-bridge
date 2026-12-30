"""Offline test of the AH watch (addon/DSHChat/Scanner.lua): the real bridge in echo mode gives the price lines, the
auction house is a mock. Run:  py -3.12 test/scanner_offline.py
"""
import base64
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_offline as base  # noqa: E402

base.PIPE = 'DSHBridgeTestScan'     # may run next to e2e_offline.py
ROOT = base.ROOT

MOCK = '''
  local MT = getmetatable(CreateFrame("Frame"))
  function MT:CreateTexture() return CreateFrame("Texture") end
  function MT:CreateFontString() return CreateFrame("FontString") end
  function MT:IsEventRegistered(e) return self.events and self.events[e] == true or false end
  function MT:UnregisterEvent(e) if self.events then self.events[e] = nil end end
  function MT:UnregisterAllEvents() self.events = {} end
  -- timers that honour their delay (the shared mock runs every timer on the next tick: the watch reschedules itself)
  DELAYED = {}
  C_Timer.After = function(d, fn) DELAYED[#DELAYED + 1] = { at = GetTime() + d, fn = fn } end
  function RUN_DUE()
    local due, rest = {}, {}
    for _, t in ipairs(DELAYED) do table.insert(t.at <= GetTime() and due or rest, t) end
    DELAYED = rest
    for _, t in ipairs(due) do t.fn() end
  end
  SOUNDS = 0
  function PlaySound() SOUNDS = SOUNDS + 1 end
  function hooksecurefunc(t, k, post) local orig = t[k] t[k] = function(...) local r = { orig(...) } post(...) return unpack(r) end end
  ROUNDS, CHECKED, SELECTED, READY, FORBIDDEN, BUYS, MONEY = {}, {}, {}, true, {}, {}, 1e9
  function GetMoney() return MONEY end
  date = function(f) return f end
  function CLICK(b) CLICKING = true b.scripts.OnClick(b) CLICKING = false end
  -- an item with a button is read again every few seconds: listings the watch has read already are answered here and
  -- counted in REREAD; CHECKED holds the first reading of each set of listings, which the test answers itself
  TIERS, ANSWERED, REREAD = {}, {}, 0
  C_AuctionHouse = setmetatable({
    MakeItemKey = function(id) return { itemID = id, itemLevel = 0, itemSuffix = 0, battlePetSpeciesID = 0 } end,
    GetItemKeyInfo = function() return { isCommodity = true } end,
    HasFullBrowseResults = function() return FULL ~= false end,
    RequestMoreBrowseResults = function() MORE = (MORE or 0) + 1 end,
    GetBrowseResults = function() return BROWSE or {} end,
    IsThrottledMessageSystemReady = function() return READY end,
    SearchForItemKeys = function(keys, sorts) assert(type(sorts) == "table") ROUNDS[#ROUNDS + 1] = #keys end,
    SendSearchQuery = function(key, sorts, own) assert(type(sorts) == "table" and own == false)
      local id = key.itemID
      if TIERS[id] and ANSWERED[id] == TIERS[id] and not MANUAL then
        C_Timer.After(0, function()
          if ANSWERED[id] ~= TIERS[id] then CHECKED[#CHECKED + 1] = id return end     -- changed meanwhile: the test's
          REREAD = REREAD + 1
          FIRE("COMMODITY_SEARCH_RESULTS_UPDATED", id)
        end)
        return
      end
      CHECKED[#CHECKED + 1] = id
    end,
    SendBrowseQuery = function() end, SearchForFavorites = function() end, SendSellSearchQuery = function() end,
    GetNumCommoditySearchResults = function(id) return #(TIERS[id] or {}) end,
    GetCommoditySearchResultInfo = function(id, i) local t = TIERS[id][i] return { unitPrice = t[1], quantity = t[2], numOwnerItems = t[3] or 0 } end,
    -- buying: noted in BUYS; the server's answers are fired by the test
    StartCommoditiesPurchase = function(id, n) assert(CLICKING, "needs a click") BUYS[#BUYS + 1] = ("start %d %d"):format(id, n) end,
    ConfirmCommoditiesPurchase = function(id, n)
      if NEEDS_CLICK and not CLICKING then return FIRE("ADDON_ACTION_FORBIDDEN", "DSHChat", "ConfirmCommoditiesPurchase()") end
      BUYS[#BUYS + 1] = ("pay %d %d"):format(id, n)
    end,
    IsSellItemValid = function(at, say) assert(say == false) return at.slot ~= 1 end,     -- slot 1: soulbound
    CancelCommoditiesPurchase = function() BUYS[#BUYS + 1] = "cancel" end,
  }, { __index = function(_, k) FORBIDDEN[#FORBIDDEN + 1] = k end })    -- anything else (buying, posting) is noted
  AuctionHouseFrame = CreateFrame("Frame")
  AuctionHouseFrame.shown = true
  function AuctionHouseFrame:SelectBrowseResult(r) SELECTED[#SELECTED + 1] = { r.itemKey.itemID, r.minPrice } end
  BUYTAB = CreateFrame("Frame")
  AuctionHouseFrame.BrowseResultsFrame = BUYTAB
  for _, e in ipairs({ "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED", "AUCTION_HOUSE_BROWSE_RESULTS_ADDED", "AUCTION_HOUSE_BROWSE_FAILURE" }) do BUYTAB:RegisterEvent(e) end
  function GetCurrentKeyBoardFocus() return FOCUS end
  function FIRE(event, ...)
    if event == "COMMODITY_SEARCH_RESULTS_UPDATED" and CHECKED[#CHECKED] == ... then ANSWERED[...] = TIERS[...] end
    for _, f in ipairs(FRAMES) do if f.events and f.events[event] and f.scripts.OnEvent and f ~= BUYTAB then f.scripts.OnEvent(f, event, ...) end end end
  function BUTTON(text) for _, f in ipairs(FRAMES) do if f.kind == "Button" and f.text == text then return f end end end
'''

TIP = b'''TIP = {} GameTooltip.Show = function() end
  GameTooltip.SetOwner = function(_, f) OWNER, TIP = f, {} end
  GameTooltip.Hide = function() OWNER = nil TIP = {} end
  GameTooltip.IsOwned = function(_, f) return OWNER == f end
  function GameTooltip_SetTitle(_, t) TIP[#TIP + 1] = t end
  GameTooltip.AddLine = function(_, t) TIP[#TIP + 1] = t end'''


def judge_cases():
    """random listings judged by foreverah.js lotFromLadder: Scanner.Judge must agree"""
    js = '''
      const { lotFromLadder, netOf, ROI_NEAR, cheapUnits, lotCap } = await import(process.argv[1]);
      let s = 7; const rnd = (n) => (s = (s * 48271) % 2147483647) % n;
      const out = [];
      for (let c = 0; c < 400; c++) {
        const ref = 200 + rnd(300000), sold = 2 + rnd(400);
        const a = { buyRef: ref, sold, ceiling: Math.floor(netOf(ref) / (1 + ROI_NEAR)) };
        const rows = []; let p = Math.floor(ref * (0.35 + rnd(40) / 100));
        for (let i = 0, n = 1 + rnd(9); i < n; i++) { rows.push({ unit_buyout: p, quantity: 1 + rnd(60), count: 1 }); if (rnd(4)) p += 1 + rnd(Math.ceil(ref * 0.15)); }
        const lot = lotFromLadder({ rows }, a);
        out.push({ line: { ref, ceiling: a.ceiling, cap: lotCap(a) }, tiers: rows.map((r) => [r.unit_buyout, r.quantity]),
          lot: lot && { units: lot.units, cost: lot.cost, profit: lot.profit, high: lot.high, sell: lot.sell }, cheap: cheapUnits({ rows }, a) });
      }
      console.log(JSON.stringify(out));'''
    url = 'file:///' + os.path.join(ROOT, 'dsh-web', 'foreverah.js').replace('\\', '/')
    r = subprocess.run(['node', '--input-type=module', '-e', js, url], capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def main():
    h = base.Harness()
    ok = True
    try:
        g, c = h.g, h.client
        h.lua.execute(MOCK.encode('utf-8'))
        h.lua.execute(TIP)
        S = h.ns.Scanner
        consumables = h.ns.Watchlist.consumables
        skip = h.ns.Watchlist.skip
        assert list(skip.keys()) == [14047], 'Runecloth costs less than 10 silver'
        h.ns.Watchlist.consumables, h.ns.Watchlist.skip = None, None     # the first groups: only the common items, one search a round; group 10 has all
        chat = lambda needle: [l for l in c.chat if needle in l]
        texts = lambda: [f.text.decode() for f in g.FRAMES.values() if isinstance(f.text, bytes)]
        sent = []                       # what went up, decoded
        real_flush = h.flush_voice

        def flush():
            for t in c.spoken:
                sent.append(json.loads(base64.b64decode(t.split(':', 3)[3]).decode('utf-8')))
            real_flush()
        h.flush_voice = flush

        def tick(seconds):
            for _ in range(max(1, round(seconds / 0.25))):
                c.clock += 0.25
                g.RUN_DUE()
                h.driver.scripts[b'OnUpdate'](h.driver, 0.25)
                flush()
        h.tick = tick
        muted = lambda: not g.BUYTAB.events[b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED']

        def results(*rows, only=False):
            # the other items of the list far above any line; only=True: the batch search leaves them out
            if not only:
                given = {r[0] for r in rows}
                rows += tuple((i, 10**9, 1) for i in h.ns.Watchlist.ids.values() if i not in given)
            g.BROWSE = h.lua.eval('{' + ','.join('{ itemKey = { itemID = %d }, minPrice = %d, totalQuantity = %d }' % r for r in rows) + '}')
            g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')

        def until(cond, seconds, what):
            for _ in range(int(seconds / 0.25)):
                if cond():
                    return
                h.tick(0.25)
            raise AssertionError(f'{what}; chat: {c.chat[-4:]}')

        def answered(what):                  # the bridge is a real process: it needs real time, not only the game's clock
            for _ in range(200):
                if muted():
                    return
                h.tick(0.1)
                time.sleep(0.05)
            raise AssertionError(f'{what}; chat: {c.chat[-4:]}')

        # 1. the button next to DSH 买卖; a click starts it, the lines come from the bridge without an AI question
        watcher = next(f for f in g.FRAMES.values() if f.events and f.events[b'AUCTION_HOUSE_SHOW'] and not f.events[b'PLAYER_LOGIN'])
        watcher.scripts[b'OnEvent'](watcher, b'ADDON_LOADED', b'Blizzard_AuctionHouseUI')
        h.tick(0.1)
        btn = g.BUTTON('DSH 盯盘'.encode())
        assert btn is not None and g.BUTTON('DSH 买卖'.encode()) is not None
        h.tick(3)
        assert len(g.ROUNDS) == 0 and not S.Running(), 'never starts on its own'
        btn.scripts[b'OnClick'](btn)
        assert S.Running() and btn.text.decode() == '停止盯盘'
        answered('the first lines')
        watch_ids = list(h.ns.Watchlist.ids.values())
        assert [r['type'] for r in sent] == ['watch'] and not sent[0].get('ids'), sent
        assert len(g.ROUNDS) == 1 and g.ROUNDS[1] == len(watch_ids) and muted(), 'one batch search, the Buy tab does not hear it'
        print('OK  button starts the watch; lines asked once, first round is one batch search')

        # 2. a find: tiers read (own listings left out), announced once with a sound, then again only when cheaper
        g.TIERS[12360] = h.lua.eval('{ { 150000, 10, 2 }, { 155000, 15 }, { 155000, 5 }, { 230000, 5 }, { 240000, 90 } }')
        results((12360, 150000, 125), (8170, 900, 5000), (99999, 1, 1))
        h.tick(1)
        assert not muted() and list(g.CHECKED.values()) == [12360], (muted(), list(g.CHECKED.values()))
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', 8170)
        assert not chat('可以收'), 'another item\'s results are not ours'
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', 12360)
        line = chat('可以收')
        assert len(line) == 1 and '× 28' in line[0] and '不超过 15金50银' in line[0] and '约 430金' in line[0] and '约赚 151金20银' in line[0], line
        assert g.SOUNDS == 1
        row = next(f for f in g.FRAMES.values() if f.item and f.item.id == 12360)
        assert '赚 151金|r' in row.note.text.decode() and row.ceiling.text.decode() == '16金31银', row.note.text.decode()
        assert row.buy.text.decode() == '买 28 个' and row.buy.shown and len(g.BUYS) == 0
        assert [getattr(row, k).text.decode() for k in ('price', 'usual', 'sold')] == ['15金', '24金', '152'] and '-11%' in row.trend.text.decode()
        second = next(f for f in g.FRAMES.values() if f.item and f.item.id == 8170)
        assert '还高 4%' in second.note.text.decode() and not second.buy.shown, second.note.text.decode()
        assert second.usual.text.decode() == '' and second.sold.text.decode() == '', 'numbers DSH did not send stay empty'
        until(lambda: len(g.ROUNDS) == 2, 40, 'the second round comes by itself')
        results((12360, 150000, 125), (8170, 900, 5000))
        h.tick(2)
        assert len(g.CHECKED) == 1, 'an unchanged find is not read again at once'
        until(lambda: len(g.ROUNDS) == 3, 40, 'third round')
        g.TIERS[12360] = h.lua.eval('{ { 140000, 8 }, { 155000, 20 }, { 230000, 5 } }')
        results((12360, 140000, 120))
        until(lambda: len(g.CHECKED) == 2, 3, 'changed: read again')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', 12360)
        assert len(chat('可以收')) == 2 and g.SOUNDS == 2, 'cheaper: said again'
        assert len(sent) == 1, 'rounds send nothing to DSH'
        print('OK  finds: tiers counted without the own listings, announced once, again when cheaper; no request per round')

        # 3. a click on the row opens Blizzard's page (the player's search: ours pauses)
        row.scripts[b'OnClick'](row)
        assert [list(x.values()) for x in g.SELECTED.values()] == [[12360, 140000]]
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 40, 'next round')
        g.C_AuctionHouse.SendBrowseQuery()
        assert not muted(), 'the player searches during our round: the Buy tab hears again at once'
        g.BROWSE = h.lua.eval('{ { itemKey = { itemID = 8170 }, minPrice = 1, totalQuantity = 1 } }')
        g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')
        h.tick(30)
        assert len(g.ROUNDS) == n + 1 and len(g.CHECKED) == 2, 'their results are not taken for ours, and we wait'
        g.FOCUS = h.lua.table()
        h.tick(40)
        assert len(g.ROUNDS) == n + 1, 'typing or buying: paused'
        g.FOCUS = None
        g.AuctionHouseFrame.CommoditiesBuyFrame = h.lua.eval('{ IsShown = function() return true end }')
        h.tick(5)
        assert len(g.ROUNDS) == n + 1, 'a buy page is open: paused'
        g.AuctionHouseFrame.CommoditiesBuyFrame = None
        g.READY = False
        h.tick(5)
        assert len(g.ROUNDS) == n + 1, 'the client is not ready for a search'
        g.READY = True
        h.tick(1)
        assert len(g.ROUNDS) == n + 2
        print('OK  gives way: the player\'s search, buying or typing, the client\'s throttle; a row opens the buy page')

        # 4. no answers: three tries, then it stops; the AH closes: it stops
        until(lambda: not S.Running(), 60, 'three searches without an answer')
        assert chat('连续 3 次没读到价格') and muted() and btn.text.decode() == 'DSH 盯盘', 'the last search may still be answered: the Buy tab must not take that for its own'
        h.tick(12.5)
        assert not muted()
        c.chat.clear()
        btn.scripts[b'OnClick'](btn)
        h.tick(0.1)
        assert S.Running() and not muted() and any('正在向 DSH 要参考价' in t for t in texts()), 'started again: nothing is judged by the old lines'
        answered('the new lines')
        assert len(sent) == 2, 'the server may have been changed meanwhile: asked anew'
        g.FIRE(b'AUCTION_HOUSE_CLOSED')
        assert not S.Running() and chat('拍卖行关了'), c.chat[-2:]
        h.tick(12.5)
        assert not muted()
        n = len(g.ROUNDS)
        h.tick(60)
        assert len(g.ROUNDS) == n, 'nothing runs after the stop'
        g.AuctionHouseFrame.shown = False
        btn.scripts[b'OnClick'](btn)
        assert not S.Running() and chat('先打开拍卖行')
        g.AuctionHouseFrame.shown = True
        print('OK  stops: no answers, auction house closed; a restart asks for the lines anew')

        # 5. the player's own items go up with the next request; errors from the plugin stop it with the reason
        cmd = lambda t: g.SlashCmdList[b'DSHC'](t.encode())
        cmd('scan add |cff1eff00|Hitem:13468::::|h[Black Lotus]|h|r')
        cmd('scan add 13468')
        assert list(g.DSHChatDB.ah.extra.values()) == [13468] and chat('已经在盯了')
        btn.scripts[b'OnClick'](btn)
        answered('the lines and the first round')
        assert sent[-1]['type'] == 'watch' and sent[-1]['ids'] == [13468] and g.ROUNDS[len(g.ROUNDS)] == len(set(watch_ids) | {13468}), sent[-1]
        cmd('scan del 13468')
        assert len(g.DSHChatDB.ah.extra) == 0
        cmd('scan sound')
        assert g.DSHChatDB.ah.quiet is True
        cmd('scan')
        assert chat('正在扫'), c.chat[-3:]
        S.OnLines(b'E1;busy')            # a failed refresh keeps the old lines
        h.tick(1)
        assert S.Running() and not any('正在向 DSH 要参考价' in t for t in texts())
        c.chat.clear()
        for house in ('美服 PvP 部落', '美服 PvP 部落', '欧服 PvP 联盟'):
            S.OnLines(('W1;U;%d;%s\n12360,229500,163156,75' % (g.time(), house)).encode())
            assert any(t.startswith(f'参考价：{house} · Data by Umbral Market') for t in texts()), texts()[-3:]
        assert len(chat('的参考价。不是你的服务器')) == 2, 'the player is told whose prices these are, once for each'
        S.OnLines('E2;盯盘只支持欧服和美服'.encode())
        h.tick(1)
        assert not S.Running() and chat('盯盘只支持欧服和美服'), 'a server without prices: the old lines are gone at once'
        c.clock += 4 * 3600
        btn.scripts[b'OnClick'](btn)
        S.OnLines('E1;两个来源都读不到'.encode())
        h.tick(0.1)
        assert not S.Running() and chat('两个来源都读不到'), 'lines too old and no new ones'
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print('OK  own items, sound switch, plugin errors; no buying or posting function was ever touched')

        # 5b. the items' data is loaded before the first round; what the batch search leaves out is searched one by one
        g.LOADED, g.ASKED = False, 0
        h.lua.execute(b'''C_Item = C_Item or {}
          C_Item.IsItemDataCachedByID = function() return LOADED end
          C_Item.RequestLoadItemDataByID = function() ASKED = ASKED + 1 end''')
        g.DSHChatDB.ah.quiet = None
        ids = watch_ids[:]
        def late_answers():              # the echo bridge's own answer to the last request comes first
            for _ in range(40):
                h.tick(0.25)
                __import__('time').sleep(0.02)
        late_answers()
        fixed, real_ask = [None], h.ns.Core.AskLines

        def ask(core, ids=None):         # from here on every start gets the lines this test gives, not the echo bridge's
            if fixed[0] is None:
                return real_ask(core, ids)
            g.C_Timer.After(0, lambda *_: S.OnLines(fixed[0]))
            return True
        h.ns.Core.AskLines = ask

        def raw(*rows):
            text = ('W1;U;%d' % g.time() + ''.join('\n' + r for r in rows)).encode()
            S.OnLines(text)
            return text

        def lines(*rows):
            fixed[0] = raw(*rows)
        a, b, x1, x2, x3 = 12360, *[i for i in ids if i != 12360][:4]
        lines(*[f'{i},229500,163156,75' for i in sorted({a, b, x1, x2, x3})])
        n, k = len(g.ROUNDS), len(g.CHECKED)
        c.chat.clear()
        btn.scripts[b'OnClick'](btn)
        assert g.ASKED >= len(ids)
        h.tick(4)
        assert len(g.ROUNDS) == n and any('正在加载物品资料' in t for t in texts()), 'waits for the data'
        g.LOADED = True
        h.tick(1)
        assert len(g.ROUNDS) == n + 1, 'loaded: goes on'
        results((b, 900000, 7), only=True)
        assert any(f'读到 1/{len(ids)} 种' in t for t in texts()), texts()
        left_out = sorted([a, x1, x2, x3])
        g.TIERS[a] = h.lua.eval('{ { 140000, 8 }, { 155000, 20 }, { 230000, 5 } }')
        for i in left_out:              # the ones without an answer: 8 seconds each, not counted as failures
            until(lambda: len(g.CHECKED) > k and g.CHECKED[len(g.CHECKED)] == i, 12, f'{i} is searched by itself')
            if i == a:
                g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert len(g.CHECKED) == k + 4 and S.Running() and len(chat('可以收')) == 1, (len(g.CHECKED) - k, c.chat[-3:])
        row = next(f for f in g.FRAMES.values() if f.item and f.item.id == a)
        assert row.price.text.decode() == '14金' and row.buy.text.decode() == '买 28 个', row.note.text.decode()
        until(lambda: len(g.ROUNDS) == n + 2, 45, 'the next round')
        results((b, 900000, 7), only=True)
        h.tick(9)
        assert g.CHECKED[k + 4 + left_out.index(a)] != a if len(g.CHECKED) > k + 4 + left_out.index(a) else True
        assert any(f'读到 2/{len(ids)} 种' in t for t in texts()) and len(chat('可以收')) == 1, 'kept on the list, not announced twice'
        count = lambda i: list(g.CHECKED.values()).count(i)
        before, t1, last = count(a), g.GetTime(), count(x1)
        while count(x1) == last:          # the others: searched one by one again, two minutes apart
            assert g.GetTime() - t1 < 240, 'searched again'
            m = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == m + 1 or count(x1) > last, 60, 'rounds go on')
            if len(g.ROUNDS) > m:
                results((b, 900000, 7), only=True)
        assert g.GetTime() - t1 > 60 and count(a) == before and g.REREAD > 5, (g.GetTime() - t1, g.REREAD)
        h.tick(9)
        g.TIERS[a] = h.lua.eval('{ { 200000, 8 } }')
        until(lambda: count(a) == before + 1, 30, 'the find is read again soon, between the ones without an answer (8 s each): now too dear')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        row = next(f for f in g.FRAMES.values() if f.item and f.item.id == a)
        assert '还高' in row.note.text.decode() and row.price.text.decode() == '20金', row.note.text.decode()
        foot = [t for t in texts() if 'Umbral' in t]
        assert foot and foot[0].split('\n')[1] == 'https://umbralmarket.com/forever' and foot[0].startswith('参考价：Data by Umbral Market（1 小时内的）'), foot
        S.Stop()
        g.LOADED = False                # data that never comes: five seconds, then the round starts anyway
        n = len(g.ROUNDS)
        btn.scripts[b'OnClick'](btn)
        h.tick(7)
        assert len(g.ROUNDS) == n + 1, 'does not wait for ever'
        S.Stop()
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print('OK  loads the item data first; items the batch leaves out are searched one by one, two minutes apart')

        # 5c. the [买] button: nothing without a click; one click buys at the expected total, anything dearer asks again
        FULL = '%d,%d,%d,75,152,240000,250000,-11,88,220802,387403'
        find = '{ { 30000, 10, 2 }, { 31000, 20 }, { 46000, 5 } }'       # 28 units for 860000
        buys = lambda: [b.decode() for b in g.BUYS.values()]
        row_of = lambda i: next((f for f in g.FRAMES.values() if f.item and f.item.id == i and f.shown), None)
        click = lambda r: g.CLICK(r.buy)
        texts = lambda: [f.text.decode() for f in g.FRAMES.values() if isinstance(f.text, bytes) and f.shown is not False]
        g.LOADED = True

        def start(tiers=find, price=30000, line=FULL % (a, 47000, 32629), units=28):
            """a fresh watch with one find of item a, its row shown long enough to click"""
            S.Stop()
            c.clock += 13 * 3600            # what was bought before no longer counts
            g.DSHChatDB.ah.twoClicks, g.NEEDS_CLICK, g.MONEY = None, False, 1e9
            lines(line)
            g.TIERS[a] = h.lua.eval(tiers)
            g.BUYS = h.lua.table()
            btn.scripts[b'OnClick'](btn)
            n = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == n + 1, 10, 'a round')
            results((a, price, 125))
            k = len(g.CHECKED)
            until(lambda: len(g.CHECKED) == k + 1, 5, 'its tiers')
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
            if units is None:
                return row_of(a)
            assert row_of(a).buy.text.decode() == f'买 {units} 个', row_of(a).buy.text
            h.tick(1)
            c.chat.clear()
            return row_of(a)

        row = start()
        h.tick(20)
        assert buys() == [], 'the watch never buys by itself'
        click(row)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '…' and not row.buy.enabled
        click(row)
        n = len(g.ROUNDS)
        h.tick(5)
        assert buys() == [f'start {a} 28'] and len(g.ROUNDS) == n, 'a second click changes nothing; no search meanwhile'
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(0.25)
        assert buys() == [f'start {a} 28', f'pay {a} 28'], buys()
        k = len(g.CHECKED)
        g.TIERS[a] = h.lua.eval('{ { 46000, 5 } }')
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        assert chat('买到了') and '× 28，花了 86金' in chat('买到了')[0] and '约赚 30金23银' in chat('买到了')[0], c.chat[-3:]
        assert '已买 28 个' in row_of(a).note.text.decode()
        until(lambda: len(g.CHECKED) == k + 1, 5, 'read again at once')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert not row_of(a).buy.shown and row_of(a).price.text.decode() == '4金60银', 'the cheap ones are gone'
        # half a day's sales is the most to take, over several purchases
        g.TIERS[a] = h.lua.eval('{ { 30000, 47 }, { 31000, 20 }, { 46000, 5 } }')
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
        results((a, 30000, 124))
        until(lambda: len(g.CHECKED) == k + 2, 5, 'its tiers')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert not row_of(a).buy.shown and '已买 28 个' in row_of(a).note.text.decode(), row_of(a).note.text.decode()

        row = start()                       # dearer than the button said, still under the most to pay: a second click
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        h.tick(0.25)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认' and '89金60银' in row.note.text.decode() and any('现在共 89金60银' in t for t in texts())
        click(row)
        assert len(buys()) == 1, 'the second half of a double click does not confirm'
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32200, 901600)
        h.tick(1)
        assert '共 90金16银' in row.note.text.decode() and any('现在共 90金16银' in t for t in texts()), 'a new quote is shown'
        click(row)
        assert buys()[-1] == f'pay {a} 28'
        k = len(g.CHECKED)
        g.FIRE(b'COMMODITY_PURCHASE_FAILED')
        assert chat('没买成') and not chat('买到了') and 'cancel' not in buys() and not chat('抢走') and not chat('先买走')
        until(lambda: chat('用暴雪的购买页买'), 5, 'read again')
        assert not g.DSHChatDB.ah.twoClicks, 'paid by a click, the lot is still there'

        # paid by the addon and failed: the listings tell whether somebody was faster or the client refused
        for left, needle, two in ((find, '那批货还在', True), ('{ { 31000, 9 }, { 46000, 5 } }', '被别人先买走', None), ('{ { 31500, 40 }, { 46000, 5 } }', '被别人先买走', None)):
            row = start()
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
            h.tick(0.25)
            assert buys()[-1] == f'pay {a} 28'
            k = len(g.CHECKED)
            g.TIERS[a] = h.lua.eval(left)
            g.FIRE(b'COMMODITY_PURCHASE_FAILED')
            until(lambda: len(g.CHECKED) == k + 1, 5, 'read again')
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
            assert chat(needle) and g.DSHChatDB.ah.twoClicks == two, (needle, c.chat[-3:], g.DSHChatDB.ah.twoClicks)
            assert len(chat('那批')) == 2, 'said once'
        log = [x.decode() for x in g.DSHChatDB.ah.log.values()]
        assert len(log) <= 20 and log[-2].endswith(': failed') and log[-1].endswith(': gone') and f'item:{a} x28 shown 860000 read 1 s before, total 860000 one click' in log[-1], log[-2:]

        row = start()                       # over the most to pay: dropped
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 40000, 1120000)
        assert buys() == [f'start {a} 28', 'cancel'] and chat('超过最高收价')
        row = start()                       # two quotes at once: the dearer one counts
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        h.tick(1)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认'
        h.tick(21)
        assert buys()[1:] == ['cancel'] and chat('报价过期'), 'nobody confirms: the quote is given back'
        for how in ('bought', 'refused', 'failed'):      # an error while paying names no item: the purchase's own answer decides
            c.chat.clear()
            row = start()
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
            h.tick(0.25)
            assert buys()[-1] == f'pay {a} 28'
            g.FIRE(b'AUCTION_HOUSE_SHOW_ERROR', 3)
            h.tick(1)
            assert not chat('没买成')
            if how != 'refused':
                g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED' if how == 'bought' else b'COMMODITY_PURCHASE_FAILED')
            else:
                h.tick(13)                  # nothing but the error: it may be bought all the same, so no second offer for now
                assert chat('没收到购买结果（拍卖行报了错误 3）：先看邮箱') and not row_of(a).buy.shown, c.chat[-2:]
                assert g.DSHChatDB.ah.log[len(g.DSHChatDB.ah.log)].endswith(b'no answer, error 3')
            assert bool(chat('买到了')) == (how == 'bought') and bool(chat('没买成')) == (how == 'failed'), c.chat[-2:]
            g.DSHChatDB.ah.twoClicks = None
        for event, needle in ((b'COMMODITY_PRICE_UNAVAILABLE', '买不到这么多'), (b'AUCTION_HOUSE_SHOW_ERROR', '没接受'), (None, '没有报价')):
            row = start()
            click(row)
            g.FIRE(event, 3) if event else h.tick(13)
            assert buys() == [f'start {a} 28', 'cancel'] and chat(needle), (event, buys(), c.chat[-2:])
        row = start()                       # paid, no answer: not cancelled, not tried again
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(14)
        assert buys() == [f'start {a} 28', f'pay {a} 28'] and chat('先看邮箱') and '先看邮箱' in row_of(a).note.text.decode()
        assert not row_of(a).buy.shown, 'paid without an answer: not offered again for a minute'
        click(row_of(a))
        assert len(buys()) == 2

        row = start()
        g.NEEDS_CLICK = True                # the client wants a click for paying too: one more click, remembered
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(1)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认' and chat('再点一次') and g.DSHChatDB.ah.twoClicks is True
        click(row)
        assert buys()[-1] == f'pay {a} 28'
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        assert chat('买到了')

        row = start()                       # no money, busy, a row that has just changed: no start at all
        g.MONEY = 800000
        click(row)
        assert buys() == [] and chat('金币不够')
        g.MONEY = 1e9
        g.FOCUS = h.lua.table()
        click(row)
        g.FOCUS = None
        assert buys() == [] and chat('先关掉')
        row.since = c.clock
        click(row)
        assert buys() == [] and chat('看清楚再点')
        row.since = c.clock - 5
        click(row)
        g.FIRE(b'AUCTION_HOUSE_CLOSED')
        assert buys() == [f'start {a} 28', 'cancel'] and not S.Running(), 'closing the auction house gives the quote back'
        # over 100 gold: a second click even at the expected total; exactly 100 gold is still one click
        row = start('{ { 150000, 8 }, { 155000, 20 }, { 230000, 5 } }', 150000, FULL % (a, 235000, 163149))
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 153571, 4300000)
        h.tick(1)
        assert buys() == [f'start {a} 28'] and row.buy.text.decode() == '确认' and '共 430金' in row.note.text.decode()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 153600, 4300800)
        h.tick(1)
        assert '共 431金' in row.note.text.decode() and any('现在共 430金8银' in t for t in texts()), 'whole gold beside the button, rounded up; the full total below'
        click(row)
        assert buys()[-1] == f'pay {a} 28'
        for total, paid in ((1000000, 1), (1000001, 0)):
            row = start('{ { 35000, 8 }, { 36001, 20 }, { 60000, 5 } }', 35000, FULL % (a, 60000, 41653))
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 35715, total)
            h.tick(1)
            assert len(buys()) == 1 + paid, (total, buys())
        tips = lambda: '\n'.join(t.decode() for t in g.TIP.values())
        for tiers, price, needle in (('{ { 150000, 8 }, { 155000, 20 }, { 230000, 5 } }', 150000, '一笔超过 100金：点一下问服务器总价'), (find, 30000, '点一下就买')):
            row = start(tiers, price, FULL % (a, 235000, 163149) if price > 100000 else FULL % (a, 47000, 32629))
            h.lua.eval('function(r) r.buy.GetParent = function() return r end end')(row)
            row.buy.scripts[b'OnEnter'](row.buy)
            assert needle in tips(), tips()
        S.Stop()

        # what the review of 2026-12-29 found: each case went wrong before
        row = start()                       # the offer in the row changes under the mouse: that click does not count
        def reread(tiers, qty):
            g.TIERS[a] = h.lua.eval(tiers)
            n, k = len(g.ROUNDS), len(g.CHECKED)
            # a find with a button is read again within seconds, others when the next round sees a change
            until(lambda: len(g.ROUNDS) == n + 1 or len(g.CHECKED) == k + 1, 60, 'next round')
            if len(g.CHECKED) == k:
                results((a, 30000, qty))
                until(lambda: len(g.CHECKED) == k + 1, 5, 'its tiers')
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        reread('{ { 30000, 10, 2 }, { 31000, 22 }, { 46000, 5 } }', 126)
        assert row.item.id == a and row.shown and row.buy.text.decode() == '买 30 个', row.buy.text.decode()
        click(row)
        assert buys() == [] and chat('这一行刚变了'), buys()
        h.tick(1)
        click(row)
        assert buys() == [f'start {a} 30']

        row = start()                       # paid, no answer: the 28 count, so of 75 only 47 are left
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(14)
        reread('{ { 30000, 47 }, { 31000, 20 }, { 46000, 5 } }', 126)
        assert not row_of(a).buy.shown, 'the half-day limit holds'

        row = start()                       # the mouse rests on the button while the same 28 get dearer: the tooltip follows
        h.lua.eval('function(r) r.buy.GetParent = function() return r end end')(row)
        row.buy.scripts[b'OnEnter'](row.buy)
        assert '买 28 个，共约 86金' in tips(), tips()
        reread('{ { 32000, 28 }, { 47000, 5 } }', 127)
        assert row.buy.text.decode() == '买 28 个' and '买 28 个，共约 89金60银' in tips() and '86金' not in tips(), tips()
        h.tick(1)
        click(row)
        assert tips() == '', 'nothing to say while the server is asked'
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32100, 898800)
        row.buy.scripts[b'OnEnter'](row.buy)
        assert '确认买 28 个，共 89金88银' in tips(), tips()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32200, 901600)
        assert '确认买 28 个，共 90金16银' in tips(), tips()

        for quote in (20000, 90000000):     # somebody else's purchase while ours waits for its second click
            row = start()
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
            h.lua.execute(b'CLICKING = true C_AuctionHouse.StartCommoditiesPurchase(999, 1) CLICKING = false')
            g.FIRE(b'COMMODITY_PRICE_UPDATED', quote, quote)
            h.tick(25)
            assert buys() == [f'start {a} 28', 'start 999 1'] and chat('另一笔购买') and '共' not in row_of(a).note.text.decode(), 'their quote is neither cancelled nor taken for ours'
        row = start()                       # ... or for its first quote: nothing is paid
        click(row)
        h.lua.execute(b'CLICKING = true C_AuctionHouse.StartCommoditiesPurchase(999, 1) CLICKING = false')
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 20000, 20000)
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        h.tick(1)
        assert buys() == [f'start {a} 28', 'start 999 1'] and not chat('买到了')

        # a total names no item: while an older answer may still come (the player has just asked for one on
        # Blizzard's page), nothing is bought, or it would be taken for the new lot's; a total far below the button's
        # needs a second click
        row = start()
        h.lua.execute(b'CLICKING = true C_AuctionHouse.StartCommoditiesPurchase(999, 1) CLICKING = false BUYS = {}')
        click(row)
        assert buys() == [] and chat('上一次问价的回答还没到'), buys()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 20000, 20000)
        h.tick(1)
        click(row_of(a))
        assert [x for x in buys() if x != 'cancel'] == [f'start {a} 28']
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 20000, 560000)
        h.tick(1)
        assert not any(x.startswith('pay') for x in buys()) and row_of(a).buy.text.decode() == '确认'
        g.FIRE(b'COMMODITY_PRICE_UNAVAILABLE')

        # an expired quote: the row is drawn again at once, also with every name loaded and a search holding ours back
        h.lua.execute(b'REAL_INFO = C_Item.GetItemInfo C_Item.GetItemInfo = function(id) return "N" .. id, "[N" .. id .. "]" end')
        row = start()
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        g.C_AuctionHouse.SendBrowseQuery()
        h.tick(21)
        assert chat('报价过期') and row_of(a).buy.text.decode() != '确认' and '共' not in row_of(a).note.text.decode(), row_of(a).note.text.decode()
        h.lua.execute(b'C_Item.GetItemInfo = REAL_INFO')

        row = start()                       # [买] cut a batch search off, then the player searches: the Buy tab hears it
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
        click(row)
        assert muted() and buys() == [f'start {a} 28']
        g.C_AuctionHouse.SendBrowseQuery()
        assert not muted()

        for stop in (lambda: g.FIRE(b'AUCTION_HOUSE_CLOSED'), lambda: btn.scripts[b'OnClick'](btn)):
            row = start()                   # stopped with the payment under way: said, and counted as bought
            click(row)
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
            h.tick(0.25)
            stop()
            assert buys()[-1] == f'pay {a} 28' and not S.Running() and chat('付款已经发出'), c.chat[-2:]
        btn.scripts[b'OnClick'](btn)
        h.tick(3)
        results((a, 30000, 125))
        h.tick(1)
        g.TIERS[a] = h.lua.eval('{ { 30000, 47 }, { 31000, 20 }, { 46000, 5 } }')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        h.tick(61)
        assert not row_of(a).buy.shown, 'the half-day limit holds after a restart'

        start()                             # bought 28 of 75, then a wall of 900: the wall is the reason
        click(row_of(a))
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(0.25)
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        h.tick(1)
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        reread('{ { 30000, 900 }, { 46000, 5 } }', 905)
        c.clock += 61                       # "已买 28 个" stands for a minute
        reread('{ { 30000, 901 }, { 46000, 5 } }', 906)
        assert '低价货 901 个，太多' in row_of(a).note.text.decode(), row_of(a).note.text.decode()
        S.Stop()

        # 2026-12-29 in game: the watch gave way to a search for 45 seconds, and the button of a lot long gone stayed
        failing = lambda: g.BUYTAB.events[b'AUCTION_HOUSE_BROWSE_FAILURE'] is True      # does the Buy tab hear failures?
        row = start()
        n, k, r = len(g.ROUNDS), len(g.CHECKED), g.REREAD
        g.C_AuctionHouse.SendBrowseQuery()
        h.tick(2)
        assert g.REREAD == r, 'nothing at all right after the player\'s search'
        h.tick(6)
        assert g.REREAD > r and len(g.ROUNDS) == n and any('刚搜索过' in t for t in texts()), 'no round, but the find is read again'
        g.TIERS[a] = h.lua.eval('{ { 46000, 5 } }')
        until(lambda: len(g.CHECKED) == k + 1, 8, 'and again')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert len(g.ROUNDS) == n and not row_of(a).buy.shown and '还高' in row_of(a).note.text.decode(), 'gone: no button'
        row = start()                       # it was bought in those seconds all the same: said how old the price was, and kept
        c.clock += 4
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 41000, 1148000)
        assert buys() == [f'start {a} 28', 'cancel'] and chat('便宜的已经被买走或撤下了（面板上的价格是 5 秒前读的）'), c.chat[-2:]
        log = [x.decode() for x in g.DSHChatDB.ah.log.values()]
        assert len(log) <= 20 and 'read 5 s before' in log[-1] and log[-1].endswith('not paid, 0.0 s: over the most to pay: 1148000'), log[-1]
        row = start()                       # after a minute every 15 seconds is enough
        for j in range(10):
            if j == 5:
                r, t = g.REREAD, g.GetTime()
            m = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == m + 1, 40, 'rounds go on beside it')
            results((a, 30000, 125))
        assert 2 <= g.REREAD - r <= (g.GetTime() - t) / 15 + 1, (g.REREAD - r, g.GetTime() - t)

        # a search of ours that was cut off fails late: the Buy tab must not show that as its own error
        row = start()
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
        g.READY = False                     # (no new search of ours meanwhile)
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 41000, 1148000)
        h.tick(1)
        assert muted() and not failing(), 'its answer is still to come'
        g.FIRE(b'AUCTION_HOUSE_BROWSE_FAILURE')
        assert not failing(), 'not inside the event'
        h.tick(0.25)
        assert failing() and not muted() and g.DSHChatDB.ah.errors[len(g.DSHChatDB.ah.errors)].endswith(b'a search given up failed')
        g.READY = True
        for how in ('search', 'stop'):      # the player searches, or stops the watch: their results are heard, our failure is not
            row = start()
            n = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
            if how == 'search':
                g.C_AuctionHouse.SendBrowseQuery()
            else:
                btn.scripts[b'OnClick'](btn)
            assert muted() == (how == 'stop') and not failing(), how
            h.tick(5)
            assert muted() == (how == 'stop') and not failing(), how
            h.tick(8)
            assert failing() and not muted(), 'twelve seconds, then as before'
        for how in ('stop, then a search', 'one item'):
            row = start()
            n = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
            if how == 'one item':           # the player opens an item: that brings the Buy tab nothing, our answer still comes
                g.C_AuctionHouse.SendSearchQuery(h.lua.table(itemID=999), h.lua.table(), False)
                h.tick(1)
                assert muted()
                g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')
                h.tick(0.25)
                assert not muted() and failing()
            else:
                btn.scripts[b'OnClick'](btn)
                g.WENT = 0                  # [DSH 买卖] right after the stop: our answer is waited for, not taken for its own
                S.Before(h.lua.eval('function() WENT = WENT + 1 end'))
                h.tick(1)
                assert muted() and g.WENT == 0
                g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')
                h.tick(0.5)
                assert not muted() and failing() and g.WENT == 1 and not S.Running()
                btn.scripts[b'OnClick'](btn)
                raw(FULL % (a, 47000, 32629))
                n = len(g.ROUNDS)
                until(lambda: len(g.ROUNDS) == n + 1, 60, 'started again')
                btn.scripts[b'OnClick'](btn)
                h.tick(1)
                assert muted()
                g.C_AuctionHouse.SendBrowseQuery()
                assert not muted() and not failing(), 'the player\'s own search is heard at once'
                h.tick(12)
        row = start()                       # the third failure in a row: the tab does not hear the event that stops the watch
        for j in range(3):
            n = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
            g.FIRE(b'AUCTION_HOUSE_BROWSE_FAILURE')
            assert not failing(), j
        assert not S.Running()
        h.tick(0.25)
        assert failing() and not muted()
        row = start()                       # no answer to a round at all, then a late one
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 60, 'next round')
        h.tick(9)
        assert muted()
        g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')
        h.tick(0.25)
        assert not muted() and failing()
        # [DSH 买卖] starts its own search only when ours has been answered, or after eight seconds
        g.WENT = 0
        went = h.lua.eval('function() WENT = WENT + 1 end')
        until(lambda: muted(), 60, 'next round')
        S.Before(went)
        h.tick(2)
        assert g.WENT == 0
        results((a, 30000, 125))
        h.tick(1)
        assert g.WENT == 1
        S.Before(went)
        assert g.WENT == 2, 'nothing on its way: at once'
        S.Stop()
        S.Before(went)
        assert g.WENT == 3

        # readings without an answer: one is forgiven, two take the button away, and the rounds go on all the time
        def rounds(m, qty=lambda j: 125):
            for j in range(m):
                n = len(g.ROUNDS)
                until(lambda: len(g.ROUNDS) == n + 1, 40, 'rounds go on beside it')
                results((a, 30000, qty(j)))
        row = start()
        g.MANUAL, k = True, len(g.CHECKED)
        until(lambda: len(g.CHECKED) == k + 1, 8, 'read again')
        h.tick(9)
        assert row_of(a).buy.shown and '赚' in row_of(a).note.text.decode(), 'one lost answer'
        until(lambda: len(g.CHECKED) == k + 2 or len(g.ROUNDS) > 90000, 40, 'and again')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert row_of(a).buy.shown and not chat('可以收')[1:], 'answered this time: as before'
        until(lambda: len(g.CHECKED) == k + 3, 40, 'read again')
        h.tick(9)
        assert row_of(a).buy.shown
        until(lambda: not row_of(a).buy.shown, 40, 'two in a row')
        t = g.GetTime()
        rounds(8, lambda j: 125 + j)
        assert S.Running() and g.GetTime() - t < 240, 'an item that never answers neither stops the watch nor holds it up'
        g.MANUAL = None
        S.Stop()
        print('OK  a find with a button is read again all the time, also while the watch gives way; late failures stay away from the Buy tab')

        # the sell page: a row puts the item from the bags into Blizzard's sell page, never the buy page; posting is the player's
        h.lua.execute(b'''NUM_TOTAL_EQUIPPED_BAG_SLOTS, BAGS, POSTED = 5, {}, {}
          C_Container = { GetContainerNumSlots = function(bag) return bag < 5 and 16 or 0 end,
            GetContainerItemID = function(bag, slot) return BAGS[bag * 100 + slot] end }
          ItemLocation = { CreateFromBagAndSlot = function(_, bag, slot) return { bag = bag, slot = slot } end }
          AuctionHouseFrame.CommoditiesSellFrame = { GetItem = function(self) return self.item end, IsShown = function(self) return self.item ~= nil end }
          function AuctionHouseFrame:SetPostItem(at) POSTED[#POSTED + 1] = at.bag * 100 + at.slot if not REFUSE then self.CommoditiesSellFrame.item = at C_AuctionHouse.SendSellSearchQuery({ itemID = 12360 }) end end''')
        row = start()
        h.lua.execute(b'C_Item.GetItemCount = function(id) return HELD and HELD[id] or 0 end')
        panel = next(f for f in g.FRAMES.values() if f.tabs)
        g.HELD = h.lua.table()
        g.HELD[a] = 40
        g.BAGS[1], g.BAGS[203] = a, a       # the first one is soulbound
        panel.tabs.sell.scripts[b'OnClick'](panel.tabs.sell)
        row, n = row_of(a), len(g.SELECTED)
        assert row.buy.shown and row.buy.enabled is not False and row.buy.text.decode() == '卖 40 个', (row.buy.shown, row.buy.enabled, row.buy.text, row.note.text.decode())
        g.TIP = h.lua.table()
        row.scripts[b'OnEnter'](row)
        assert '放进暴雪的出售页' in tips() and '购买页' not in tips(), tips()
        c.chat.clear()
        posted = len(g.POSTED)
        for act in (lambda: row.scripts[b'OnClick'](row), lambda: click(row)):
            g.AuctionHouseFrame.CommoditiesSellFrame.item = None
            m = len(g.POSTED)
            act()
            assert len(g.POSTED) == m + 1 and g.POSTED[m + 1] == 203 and len(g.SELECTED) == n, 'the sell page, not the buy page'
            assert not chat('放进出售页了')[m - posted:], 'the price comes from the search of the sell page itself'
            g.TIERS[a] = h.lua.eval('{ { 40000, 8 }, { 41000, 20 } }')
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', 999)
            assert not chat('放进出售页了')[m - posted:]
            g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
            h.tick(4)
        said = chat('放进出售页了')
        assert len(said) == 2 and all('现在最低 4金，' in x and '到手 3金79银' in x for x in said), said
        assert '4金' in row_of(a).price.text.decode()
        h.tick(300)                         # one item after the other: no rounds meanwhile, so an old price says how old it is
        g.AuctionHouseFrame.CommoditiesSellFrame.item = None
        g.TIP = h.lua.table()
        row.scripts[b'OnEnter'](row)
        assert '现价 4金，在售 28 个（5 分钟前读的）' in tips(), tips()
        click(row)
        h.tick(3.5)
        assert '6 分钟前读到的最低价是 4金' in chat('放进出售页了')[-1], c.chat[-1]
        g.AuctionHouseFrame.CommoditiesSellFrame.item = None
        click(row)
        g.TIERS[a] = h.lua.eval('{ { 39000, 40, 40 }, { 41000, 20 } }')
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert '现在最低的 3金90银 就是你自己挂的，照这个价挂就行，卖掉到手 3金70银' in chat('放进出售页了')[-1], c.chat[-1]
        g.AuctionHouseFrame.CommoditiesSellFrame.item = None
        click(row)
        g.TIERS[a] = h.lua.table()
        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', a)
        assert '现在没有别人在卖' in chat('放进出售页了')[-1] and '数量和价格你自己定' in chat('放进出售页了')[-1], c.chat[-1]
        h.tick(46)                          # (first because of the search of the sell page)
        assert any('你正在上架' in t for t in texts()) and buys() == [], 'the watch waits meanwhile'
        g.AuctionHouseFrame.CommoditiesSellFrame.item, g.REFUSE = None, True
        click(row)
        assert chat('没放进出售页')
        g.REFUSE, g.BAGS = None, h.lua.table()
        m = len(g.POSTED)
        row.scripts[b'OnClick'](row)
        assert chat('背包里没有能上架的') and len(g.POSTED) == m and len(g.SELECTED) == n
        S.Stop()
        g.AuctionHouseFrame.CommoditiesSellFrame, g.HELD = None, h.lua.table()
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print('OK  sell page: a row or its button puts the item into Blizzard\'s sell page, nothing is posted')

        # the whole lot has to bring more than one gold: otherwise listed, but no button, no line, no sound
        panel = next(f for f in g.FRAMES.values() if f.tabs)
        for price, gain in ((31900, '96银14铜'), (31514, '1金')):
            sounds = g.SOUNDS
            c.chat.clear()
            row = start('{ { %d, 1 }, { 46000, 5 } }' % price, price, units=None)
            h.tick(2)
            assert not row.buy.shown and f'整批只赚 {gain}' in row.note.text.decode(), row.note.text.decode()
            g.TIP = h.lua.table()
            row.scripts[b'OnEnter'](row)
            tip = '\n'.join(t.decode() for t in g.TIP.values())
            assert f'全买下来约赚 {gain}，不超过 1金，所以不提示' in tip, tip
            assert not chat('可以收') and g.SOUNDS == sounds and panel.tabs.buy.text.decode() == '收', c.chat[-3:]
            click(row)
            assert buys() == []
        c.chat.clear()
        row = start('{ { 31513, 1 }, { 46000, 5 } }', 31513, units=1)
        assert '赚 1金' in row.note.text.decode() and panel.tabs.buy.text.decode() == '收（1 笔）', panel.tabs.buy.text.decode()
        click(row)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 31600, 31600)
        h.tick(0.25)
        assert buys() == [f'start {a} 1', 'cancel'] and chat('整批赚不到 1金 了'), 'dearer than shown: no longer worth it, nothing paid'
        print('OK  a lot that brings one gold or less has no button and is not announced')
        S.Stop()

        # an item added while the lines are on their way is asked for right after; a line of 0 copper is no line
        c.clock += 4 * 3600
        fixed[0] = None
        btn.scripts[b'OnClick'](btn)
        h.tick(1)
        n = len([r for r in sent if r['type'] == 'watch'])
        cmd('scan add 13468')
        raw(FULL % (a, 235000, 163149), '2512,2,0,900,1800')
        until(lambda: len([r for r in sent if r['type'] == 'watch']) == n + 1, 5, 'asked again')
        assert sent[-1]['ids'] == [13468]
        raw(FULL % (a, 235000, 163149), '2512,2,0,900,1800')
        g.DSHChatDB.ah.extra[2] = 2512
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) > n and muted(), 60, 'a round')
        results((a, 300000, 9), (2512, 1, 5000))
        g.DSHChatDB.ah.extra[2] = None
        assert row_of(a) and not row_of(2512)
        cmd('scan del 13468')
        late_answers()
        print('OK  buying: only on a click, at the shown total at once, dearer or large lots with a second click, never over the line')

        # 5d. the sell page, the wheel, the tooltips; Auction Sniper scanning keeps ours waiting
        S.Stop()
        g.HELD = h.lua.table()
        h.lua.execute(b'C_Item.GetItemCount = function(id) return HELD[id] or 0 end')
        lines(*[FULL % (i, 235000, 163149) for i in ids])
        btn.scripts[b'OnClick'](btn)
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 10, 'a round')
        g.HELD[ids[5]] = 12
        results(*[(i, 200000 + 5000 * j, 9) for j, i in enumerate(ids)])
        shown = lambda: [f for f in g.FRAMES.values() if f.item and f.shown and f.buy]
        panel = next(f for f in g.FRAMES.values() if f.tabs)
        assert len(shown()) == 12 and [r.item.id for r in shown()] == ids[:12] and '共 40 种' in panel.range.text.decode(), panel.range.text.decode()
        for _ in range(30):
            panel.scripts[b'OnMouseWheel'](panel, -1)
        assert [r.item.id for r in shown()] == ids[28:], 'the wheel stops at the last one'
        for _ in range(30):
            panel.scripts[b'OnMouseWheel'](panel, 1)
        assert [r.item.id for r in shown()] == ids[:12]
        high = sum(1 for j in range(40) if (200000 + 5000 * j) / 250000 >= 1.15)
        assert panel.tabs.sell.text.decode() == f'卖（{high} 种高）' and panel.tabs.buy.text.decode() == '收'
        panel.tabs.sell.scripts[b'OnClick'](panel.tabs.sell)
        top = shown()
        assert top[0].item.id == ids[5] and '低 10%' in top[0].note.text.decode(), top[0].note.text.decode()
        assert top[1].item.id == ids[39] and '高 58%' in top[1].note.text.decode() and top[1].usual.text.decode() == '25金' and top[1].ceiling.text.decode() == '37金52银', (top[1].note.text.decode(), top[1].ceiling.text.decode())
        assert [r.buy.shown for r in top] == [True] + [False] * 11 and top[0].buy.text.decode() == '卖 12 个', 'nothing to buy on the sell page'
        g.TIP = h.lua.table()
        top[0].scripts[b'OnEnter'](top[0])
        tip = '\n'.join(t.decode() for t in g.TIP.values())
        assert '平时 24金（14 天均价），30 天里 22金8银 到 38金74银' in tip and '每天约卖出 152 个；全区平均挂出去约 88% 能卖掉' in tip and '按 22金32银 卖出，扣手续费净赚 30%' in tip and '想卖就挂 22金49银，卖掉到手 21金37银 一个' in tip, tip
        g.ForeverAuctionSniper = h.lua.eval('{ Scanner = { running = true } }')
        n = len(g.ROUNDS)
        h.tick(60)
        assert len(g.ROUNDS) == n and any('Auction Sniper 正在扫描' in t for t in texts())
        g.ForeverAuctionSniper = None
        h.tick(2)
        assert len(g.ROUNDS) == n + 1
        S.Stop()
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print('OK  sell page, wheel, tooltips; waits while Auction Sniper scans')

        # 5e. the consumables too: a round is several batch searches, each judged as it comes; the button that filters
        h.ns.Watchlist.consumables, h.ns.Watchlist.skip = consumables, skip
        everything = list(dict.fromkeys([i for i in ids if i != 14047] + list(consumables.values())))
        assert 14047 in ids and len(everything) == len(ids) - 1 + sum(1 for i in consumables.values() if i not in ids)
        g.HELD, g.TIERS = h.lua.table(), h.lua.table()
        lines(*[FULL % (i, 235000, 163149) for i in everything])
        g.LOADED = True
        c.chat.clear()
        n = len(g.ROUNDS)
        btn.scripts[b'OnClick'](btn)
        until(lambda: len(g.ROUNDS) == n + 1, 10, 'a round')
        parts = -(-len(everything) // 40)
        sizes, seen, k = [], [], len(g.CHECKED)
        flask = 13512
        assert flask in everything and flask not in ids and parts >= 4

        def answer(rows):
            g.BROWSE = h.lua.eval('{' + ','.join('{ itemKey = { itemID = %d }, minPrice = %d, totalQuantity = 9 }' % r for r in rows) + '}')
            g.FIRE(b'AUCTION_HOUSE_BROWSE_RESULTS_UPDATED')
        cut, at = [], 0
        for j in range(parts):                   # as Scanner.lua cuts them
            cut.append([i for q, i in enumerate(everything) if q * parts // len(everything) == j])
        g.TIERS[flask] = h.lua.eval('{ { 100000, 9 }, { 230000, 5 } }')
        for j, part in enumerate(cut):
            assert g.ROUNDS[n + 1 + j] == len(part) <= 40, (j, g.ROUNDS[n + 1 + j], len(part))
            if j == 1:
                answer([(i, 200000) for i in cut[0]])      # the first batch's results once more: not taken for this one
                assert muted() and len(g.ROUNDS) == n + 2
                g.C_AuctionHouse.SendBrowseQuery()         # the player searches: the same batch comes again afterwards
                assert not muted()
                until(lambda: len(g.ROUNDS) == n + 3, 60, 'the batch again')
                assert g.ROUNDS[n + 3] == len(part)
                n += 1
            answer([(i, 100000 if i == flask else 200000) for i in part])
            if flask in part:
                until(lambda: len(g.CHECKED) == k + 1 and g.CHECKED[k + 1] == flask, 5, 'the find is read before the next batch')
                g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', flask)
                assert len(chat('可以收')) == 1, c.chat[-3:]
            if j < parts - 1:
                until(lambda: len(g.ROUNDS) == n + 2 + j, 5, 'the next batch follows at once')
        h.tick(1)
        assert any(f'第 1 轮 · 读到 {len(everything)}/{len(everything)} 种' in t for t in texts()), texts()
        assert len(g.CHECKED) == k + 1 and shown()[0].item.id == flask
        total = lambda: panel.range.text.decode()
        uses = set(consumables.values())
        assert f'共 {len(everything)} 种' in total() and panel.only.text.decode() == '看全部'
        panel.only.scripts[b'OnClick'](panel.only)
        assert panel.only.text.decode() == '只看消耗品' and f'共 {len(uses)} 种' in total() and all(r.item.id in uses for r in shown())
        panel.only.scripts[b'OnClick'](panel.only)
        # the flask is a find: it was announced, so its [买] stays, whatever is picked
        assert panel.only.text.decode() == '只看其他' and f'共 {len(everything) - len(uses) + 1} 种' in total()
        assert [r.item.id for r in shown() if r.item.id in uses] == [flask] and shown()[0].item.id == flask and shown()[0].buy.shown
        panel.tabs.sell.scripts[b'OnClick'](panel.tabs.sell)
        assert not any(r.item.id in uses for r in shown()) and panel.tabs.buy.text.decode() == '收（1 笔）'
        panel.tabs.buy.scripts[b'OnClick'](panel.tabs.buy)
        panel.only.scripts[b'OnClick'](panel.only)
        assert panel.only.text.decode() == '看全部' and f'共 {len(everything)} 种' in total()
        m = len(g.ROUNDS)
        h.tick(9)
        assert len(g.ROUNDS) == m, 'then the usual pause'
        until(lambda: len(g.ROUNDS) == m + 1, 20, 'the next round')
        until(lambda: not S.Running(), 90, 'no answers at all: it stops')
        h.tick(12.5)
        assert chat('连续 3 次没读到价格') and not muted()
        print(f'OK  consumables: {len(everything)} items in {parts} searches a round, late and interrupted ones; the filter button')

        # 5f. the sound: one for several finds at once, none when switched off
        h.ns.Watchlist.consumables, h.ns.Watchlist.skip = None, None
        g.TIERS = h.lua.table()
        g.SOUNDS = 0
        start()
        assert g.SOUNDS == 1, g.SOUNDS
        S.SetSound(False)
        start()
        assert g.SOUNDS == 1 and S.SoundOn() is False
        S.SetSound(True)
        S.SetSound(True)
        assert g.SOUNDS == 2 and S.SoundOn() is True and g.DSHChatDB.ah.quiet is None, 'heard once when switched on'

        # 5g. the buy key: none until the player sets one in the menu; bound only while the watch runs, never in combat
        h.lua.execute(b'''BOUND, KEYSET = {}, nil
          function SetOverrideBindingClick(owner, priority, key, name) assert(not INCOMBAT and priority == true and _G[name] == owner) BOUND[key] = owner end
          function ClearOverrideBindings(owner) assert(not INCOMBAT) for k, o in pairs(BOUND) do if o == owner then BOUND[k] = nil end end end
          function GetBindingText(key) return key == "SHIFT-F" and "s-F" or key end
          function IsKeyPressIgnoredForBinding(key) return key == "LSHIFT" or key == "UNKNOWN" end
          function CreateKeyChordStringUsingMetaKeyState(key) return (SHIFT and "SHIFT-" or "") .. key end
          function GetBindingAction(key) return key == "SHIFT-F" and "TOGGLEBAG" or "" end
          function GetBindingName(action) return action == "TOGGLEBAG" and "Open the bag" or action end
          function PRESS(key, up) local b = BOUND[key] if not b then return false end
            CLICKING = true b.scripts.OnClick(b, "LeftButton", true) CLICKING = false
            if up ~= false then b.scripts.OnClick(b, "LeftButton", false) end return true end''')
        bound = lambda: [k.decode() for k in g.BOUND.keys()]
        press = lambda up=True: g.PRESS(b'SHIFT-F', up)
        Q = h.ns.QuickMenu
        row = start()
        assert bound() == [] and g.DSHChatBuyKey is None, 'no key by default, nothing is even made'
        Q.AskKey()
        window = next(f for f in g.FRAMES.values() if f.scripts[b'OnKeyDown'])
        assert '按下要用来购买的键' in window.text.text.decode() and window.shown is not False
        down = lambda k: window.scripts[b'OnKeyDown'](window, k)
        down(b'LSHIFT')
        for b in (b'LeftButton', b'RightButton'):
            window.scripts[b'OnMouseDown'](window, b)
        assert window.shown is not False and g.DSHChatDB.ah.buyKey is None, 'Shift alone or a plain click is no key'
        down(b'ESCAPE')
        assert window.shown is False and g.DSHChatDB.ah.buyKey is None
        Q.AskKey()
        window.scripts[b'OnMouseDown'](window, b'Button4')
        assert g.DSHChatDB.ah.buyKey == b'BUTTON4' and bound() == ['BUTTON4'] and not chat('平时是')
        Q.AskKey()
        g.SHIFT = True
        down(b'F')
        assert g.DSHChatDB.ah.buyKey == b'SHIFT-F' and bound() == ['SHIFT-F'] and window.shown is False, bound()
        assert chat('购买快捷键设成 s-F') and chat('s-F 平时是“Open the bag”'), c.chat[-3:]
        h.tick(1)
        assert any('按 s-F 买 ' in t for t in texts()), 'the status line names the key and the item'
        # a press is a click on the first [买]: the same rules
        assert buys() == []
        press(False)
        assert buys() == [f'start {a} 28']
        press()
        assert len(buys()) == 1, 'held down: nothing more'
        h.tick(1.5)
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 30714, 860000)
        h.tick(0.25)
        assert buys() == [f'start {a} 28', f'pay {a} 28']
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        # a dearer total waits for a second press, not for the second half of a double one
        row = start()
        press()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        h.tick(0.25)
        press()
        assert buys() == [f'start {a} 28'] and any('再点 [确认]（或按 s-F） 才买' in t for t in texts()), texts()
        h.tick(1)
        press()
        assert buys() == [f'start {a} 28', f'pay {a} 28']
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        # a row that has just changed is not bought
        row = start()
        row.since = c.clock
        press()
        assert buys() == [] and chat('这一行刚变了')
        # the key's meaning changes under the finger: a press for a [确认] that has just run out does not buy the next item
        b = ids[3]
        for end in (lambda: g.FIRE(b'COMMODITY_PRICE_UNAVAILABLE'), lambda: until(lambda: chat('报价过期了'), 25, 'the quote runs out')):
            start()
            lines(FULL % (a, 47000, 32629), FULL % (b, 1410000, 978867))
            g.TIERS[b] = h.lua.eval('{ { 600000, 20 }, { 1400000, 5 } }')
            n = len(g.ROUNDS)
            until(lambda: len(g.ROUNDS) == n + 1, 60, 'a round')
            results((a, 30000, 125), (b, 600000, 25))
            for _ in range(40):
                if all(row_of(i) and row_of(i).buy.shown for i in (a, b)):
                    break
                for i in (a, b):
                    if i in g.CHECKED.values():
                        g.FIRE(b'COMMODITY_SEARCH_RESULTS_UPDATED', i)
                h.tick(0.25)
            h.tick(1)
            first, other = panel.first.item.id, b if panel.first.item.id == a else a
            click(row_of(other))
            assert buys() == [f'start {other} {20 if other == b else 28}'], buys()
            g.FIRE(b'COMMODITY_PRICE_UPDATED', 1, 12000000 if other == b else 896000)
            h.tick(1)
            assert row_of(other).buy.text.decode() == '确认'
            end()
            press()
            assert not [x for x in buys() if x.endswith(f' {first} {28 if first == a else 20}')] and chat('这一行刚变了'), buys()
            h.tick(1)
            press()
            assert buys()[-1].startswith(f'start {first} ')
            g.FIRE(b'COMMODITY_PRICE_UNAVAILABLE')
        # over 100 gold: two presses
        row = start(tiers='{ { 600000, 20 }, { 1400000, 5 } }', price=600000, line=FULL % (a, 1410000, 978867), units=20)
        press()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 600000, 12000000)
        h.tick(1)
        assert buys() == [f'start {a} 20'] and row.buy.text.decode() == '确认'
        press()
        assert buys() == [f'start {a} 20', f'pay {a} 20']
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        # on another page: it turns the page, the next press buys
        row = start()
        panel.tabs.sell.scripts[b'OnClick'](panel.tabs.sell)
        press()
        assert buys() == [] and chat('看清楚再按一次') and row_of(a).buy.text.decode() == '买 28 个'
        h.tick(1)
        press()
        assert buys() == [f'start {a} 28']
        g.FIRE(b'COMMODITY_PRICE_UNAVAILABLE')
        # nothing to buy: a word, the page stays
        S.Stop()
        assert bound() == [] and press() is False, 'the key has its own job again'
        lines(FULL % (a, 47000, 32629))
        n = len(g.ROUNDS)
        btn.scripts[b'OnClick'](btn)
        until(lambda: len(g.ROUNDS) == n + 1, 10, 'a round')
        results((a, 46000, 5))
        panel.tabs.sell.scripts[b'OnClick'](panel.tabs.sell)
        g.BUYS = h.lua.table()
        press()
        assert buys() == [] and chat('现在没有可以买的低价货') and not panel.tabs.sell.enabled, 'still on the sell page'
        panel.tabs.buy.scripts[b'OnClick'](panel.tabs.buy)
        # combat: let go before the client locks the bindings, taken up again afterwards
        def fight(on):                   # the client locks the bindings right after the first event, frees them before the second
            g.INCOMBAT = None
            g.FIRE(b'PLAYER_REGEN_DISABLED' if on else b'PLAYER_REGEN_ENABLED')
            g.INCOMBAT = True if on else None
        Q.AskKey()
        fight(True)
        assert bound() == [] and window.shown is False, 'the window lets go of the keyboard too'
        Q.AskKey()
        assert window.shown is False and chat('战斗中不能设快捷键')
        S.SetKey(b'F9')
        assert bound() == []
        fight(False)
        assert bound() == ['F9']
        fight(True)
        S.Stop()
        fight(False)
        assert bound() == [], 'stopped in combat: not bound again'
        g.FIRE(b'AUCTION_HOUSE_CLOSED')
        # started in the middle of a fight: bound when it is over, and not promised before
        g.INCOMBAT = True
        S.Start()
        h.tick(1)
        assert bound() == [] and not any('按 F9' in t for t in texts())
        fight(False)
        assert bound() == ['F9']
        S.Stop()
        S.SetKey(None)
        start()
        assert bound() == [] and g.DSHChatDB.ah.buyKey is None and not any('按 F9' in t for t in texts())
        print('OK  sound switch; buy key: none by default, only while the watch runs, one press = one click on the first [买]')

        # 5h. in English: the panel, its tooltips, the chat lines; switched on the panel, back again
        cjk = re.compile('[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]')
        h.ns.Core.SetLanguage(True)
        for word in ('Consumables', 'Other items', 'All items'):
            panel.only.scripts[b'OnClick'](panel.only)
            assert panel.only.text.decode() == word
        assert g.DSHChatDB.lang == b'en' and btn.text == b'Stop watch' and g.BUTTON(b'DSH Deals') is not None
        said = []
        def collect():
            said.extend(c.chat)
            c.chat.clear()
            parts = [panel, panel.tabs] + [r for r in panel.rows.values() if r.shown]
            said.extend(v.text.decode() for p in parts for k, v in p.items() if k != b'lang' and h.lua.eval('type')(v) == b'table' and isinstance(v.text, bytes))
        S.SetKey(b'F9')
        S.OnLines(('W1;U;%d;欧服 PvP 部落\n' % g.time() + FULL % (a, 47000, 32629)).encode())
        assert not any('F9' in t for t in texts()), 'judged anew: no offer to name meanwhile'
        n = len(g.ROUNDS)
        until(lambda: len(g.ROUNDS) == n + 1, 60, 'the next round')
        results((a, 30000, 125))
        until(lambda: row_of(a).buy.text == b'Buy 28', 5, 'read again')
        h.tick(1)
        collect()
        assert 'Buy (1)' in said and 'Buy 28' in said and any('F9 buys item:' in t for t in said) and any(t.startswith('Ref. prices: EU PvP Horde · Data by Umbral') for t in said), said
        for handler in (panel.rows[1], panel.rows[1].buy, btn):
            g.TIP = h.lua.table()
            handler.scripts[b'OnEnter'](handler)
            said.extend(t.decode() for t in g.TIP.values())
        assert any('Usually 24g (14-day average), 22g 8s to 38g 74s over 30 days' in t for t in said), said[-12:]
        press9 = lambda: g.PRESS(b'F9')
        press9()
        h.tick(0.25)
        collect()
        g.FIRE(b'COMMODITY_PRICE_UPDATED', 32000, 896000)
        h.tick(1)
        collect()
        assert any('now costs 89g 60s: click [Confirm] or press F9 to buy' in t for t in said), said[-20:]
        press9()
        g.FIRE(b'COMMODITY_PURCHASE_SUCCEEDED')
        h.tick(0.25)
        collect()
        assert any('Bought: ' in t and '× 28 for 89g 60s' in t for t in said), said[-20:]
        panel.tabs.sell.scripts[b'OnClick'](panel.tabs.sell)
        cmd('scan')
        cmd('scan sound')
        cmd('scan sound')
        cmd('scan add')
        cmd('scan add 13468')
        cmd('scan del 13468')
        collect()
        assert not [t for t in said if 'bring about' in t] and any('the profit is about' in t for t in said), 'what is earned is called profit'
        assert not [t for t in said if cjk.search(t)], [t for t in said if cjk.search(t)]
        sent.clear()
        h.ns.Core.AskLines = real_ask
        h.ns.Core.AskLines(h.ns.Core)
        h.tick(0.25)
        assert sent[-1]['lang'] == 'en', sent
        Q.AskKey()
        assert window.text.text.decode().startswith('Press the key to buy with')
        down(b'ESCAPE')
        S.SetKey(None)
        h.ns.Core.SetLanguage(False)
        assert g.DSHChatDB.lang is None and btn.text.decode() == '停止盯盘' and panel.item.text.decode() == '物品' and panel.tabs.sell.text.decode().startswith('卖')
        h.ns.Core.AskLines(h.ns.Core)
        h.tick(0.25)
        assert 'lang' not in sent[-1], sent[-1]
        S.Stop()
        h.tick(12.5)
        assert len(g.FORBIDDEN) == 0, [x.decode() for x in g.FORBIDDEN.values()]
        print(f'OK  English: {len(said)} texts of the panel, the tooltips and the chat, no Chinese among them; back to Chinese')

        # 6. the same verdict as DSH's own rule, on 400 random ladders
        cases, lots = judge_cases(), 0
        for x in cases:
            tiers = {}
            for p, q in x['tiers']:
                tiers[p] = tiers.get(p, 0) + q
            t = h.lua.eval('{' + ','.join('{ %d, %d }' % (p, tiers[p]) for p in sorted(tiers)) + '}')
            r = S.Judge(h.lua.eval('{ ref = %(ref)d, ceiling = %(ceiling)d, cap = %(cap)d }' % x['line']), t)
            if x['lot']:
                lots += 1
                assert r.kind == b'lot' and {k: r[k.encode()] for k in x['lot']} == x['lot'], (x, dict(r.items()))
            else:
                assert r.kind == (b'wall' if x['cheap'] > x['line']['cap'] else b'stray') and r.units == x['cheap'], (x, dict(r.items()))
        assert 50 < lots < 350, lots
        assert [S.Coins(v).decode() for v in (45, 4500, 4567, 120000, 123456, 25000000)] == ['45铜', '45银', '45银67铜', '12金', '12金34银', '2500金']
        print(f'OK  Scanner.Judge = foreverah.js lotFromLadder on {len(cases)} random ladders ({lots} lots)')
    except AssertionError as e:
        ok = False
        import traceback
        traceback.print_exc()
        print('FAIL', e)
    finally:
        out = h.close()
        if not ok:
            print('--- bridge log ---')
            print(out)
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
